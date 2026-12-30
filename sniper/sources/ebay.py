"""eBay tramite Browse API ufficiale (gratuita, 5.000 chiamate/giorno).

Serve un account sviluppatore: https://developer.ebay.com -> Application Keys -> Production
(App ID = client_id, Cert ID = client_secret).
"""
from __future__ import annotations

import base64
import datetime as dt
import logging
import math
import re
import threading
import time
from urllib.parse import quote

from ..http import plain_session
from ..models import Listing
from .base import BlockedError, Source, SourceError, strip_html, to_float

log = logging.getLogger(__name__)

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
ITEM_URL = "https://api.ebay.com/buy/browse/v1/item/"
SCOPE = "https://api.ebay.com/oauth/api_scope"

# nomi locali di Charizard cercati in aggiunta su alcuni mercati
LOCAL_NAMES = {"EBAY_FR": ["dracaufeu"], "EBAY_BE": ["dracaufeu"], "EBAY_DE": ["glurak"],
               "EBAY_AT": ["glurak"], "EBAY_CH": ["glurak"]}


class CallCounter:
    """Conta le chiamate API del giorno (per restare sotto il limite eBay)."""

    def __init__(self):
        self.day = dt.date.today()
        self.count = 0
        self.lock = threading.Lock()

    def add(self, n: int = 1):
        with self.lock:
            today = dt.date.today()
            if today != self.day:
                self.day, self.count = today, 0
            self.count += n


class EbaySource(Source):
    name = "ebay"
    label = "eBay"

    def __init__(self, cfg: dict, session=None):
        super().__init__(cfg)
        self.client_id = (cfg.get("client_id") or "").strip()
        self.client_secret = (cfg.get("client_secret") or "").strip()
        if not self.client_id or not self.client_secret:
            raise ValueError("eBay: client_id e client_secret mancanti in config.toml")
        self.marketplaces = list(cfg.get("marketplaces", ["EBAY_IT"]))
        self.category = str(cfg.get("category_ids", "183454") or "")
        self.ship_to = (cfg.get("ship_to", "IT") or "").strip().upper()
        self.daily_budget = int(cfg.get("daily_call_budget", 4500))
        self.session = session or plain_session()
        self.calls = CallCounter()
        self._token: str | None = None
        self._token_exp = 0.0
        self._no_category: set[str] = set()
        self._no_filter = False
        self.poll_seconds = self._auto_interval(float(cfg.get("_deep_scan_hours", 6)))

    # ------------------------------------------------------------------ budget chiamate
    def _queries_live(self, market: str) -> list[str]:
        extra = [n for n in LOCAL_NAMES.get(market, []) if n not in self.live_queries]
        medals = self.extra_queries if market == self.marketplaces[0] else []
        return self.live_queries + extra + medals

    def calls_per_live_cycle(self) -> int:
        return sum(len(self._queries_live(m)) for m in self.marketplaces)

    def calls_per_deep_scan(self) -> int:
        return (len(self.marketplaces) * len(self.deep_queries) * self.deep_pages
                + len(self.extra_queries) * self.extra_deep_pages)

    def _auto_interval(self, deep_hours: float) -> int:
        deep_daily = self.calls_per_deep_scan() * (24 / max(deep_hours, 1))
        available = max(self.daily_budget - deep_daily - 300, 500)  # 300 = riserva per dettagli/token
        min_interval = math.ceil(self.calls_per_live_cycle() * 86400 / available)
        chosen = max(self.poll_seconds, min_interval)
        if chosen > self.poll_seconds:
            log.info("eBay: intervallo alzato a %ss per restare sotto %s chiamate/giorno", chosen, self.daily_budget)
        return chosen

    def describe(self) -> str:
        return f"eBay {', '.join(self.marketplaces)} ogni {self.poll_seconds}s"

    # ------------------------------------------------------------------ HTTP
    def _get_token(self) -> str:
        if self._token and time.time() < self._token_exp - 120:
            return self._token
        auth = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        r = self.session.post(TOKEN_URL, timeout=20,
                              headers={"Authorization": f"Basic {auth}",
                                       "Content-Type": "application/x-www-form-urlencoded"},
                              data={"grant_type": "client_credentials", "scope": SCOPE})
        if r.status_code != 200:
            raise SourceError(f"eBay OAuth HTTP {r.status_code}: {r.text[:200]}")
        j = r.json()
        self._token = j["access_token"]
        self._token_exp = time.time() + int(j.get("expires_in", 7200))
        return self._token

    def _headers(self, market: str) -> dict:
        return {"Authorization": f"Bearer {self._get_token()}",
                "X-EBAY-C-MARKETPLACE-ID": market, "Accept": "application/json"}

    def _search(self, market: str, q: str, offset: int = 0, limit: int = 200) -> tuple[list[Listing], int]:
        for attempt in range(3):
            params = {"q": q, "limit": limit, "offset": offset, "sort": "newlyListed"}
            if self.category and market not in self._no_category and q not in self.extra_queries:
                params["category_ids"] = self.category
            if self.ship_to and not self._no_filter:
                params["filter"] = f"deliveryCountry:{self.ship_to}"
            r = self.session.get(SEARCH_URL, params=params, headers=self._headers(market), timeout=25)
            self.calls.add()
            if r.status_code == 401:
                self._token = None
                continue
            if r.status_code == 429:
                raise BlockedError("eBay: limite di chiamate API raggiunto (HTTP 429)")
            if r.status_code == 400 and "filter" in params:
                log.warning("eBay: filtro %s rifiutato, lo disattivo (%s)", params["filter"], r.text[:150])
                self._no_filter = True
                continue
            if r.status_code != 200:
                raise SourceError(f"eBay {market} HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
            total = int(data.get("total", 0) or 0)
            if total == 0 and "category_ids" in params and offset == 0 and q in self.live_queries:
                log.warning("eBay %s: 0 risultati con categoria %s, riprovo senza", market, self.category)
                self._no_category.add(market)
                continue
            return [self._parse(it, market) for it in data.get("itemSummaries") or []], total
        raise SourceError(f"eBay {market}: richiesta fallita dopo vari tentativi")

    # ------------------------------------------------------------------ parsing
    @staticmethod
    def _big(url: str) -> str:
        return re.sub(r"/s-l\d+\.", "/s-l1600.", url)

    def _parse(self, it: dict, market: str) -> Listing:
        price = it.get("price") or {}
        bid = it.get("currentBidPrice") or {}
        p = price or bid
        imgs = [(it.get("image") or {}).get("imageUrl")]
        imgs += [x.get("imageUrl") for x in it.get("additionalImages") or []]
        imgs = [self._big(u) for u in imgs if u]
        loc = it.get("itemLocation") or {}
        extra = {
            "marketplace": market,
            "buying_options": it.get("buyingOptions") or [],
            "condition": it.get("condition") or "",
            "end_date": it.get("itemEndDate") or "",
            "bids": it.get("bidCount"),
            "current_bid": to_float(bid.get("value")) if bid else None,
        }
        if price.get("convertedFromValue"):
            extra["original_price"] = f"{price['convertedFromValue']} {price.get('convertedFromCurrency', '')}"
        return Listing(
            source="ebay",
            item_id=str(it.get("itemId")),
            title=it.get("title") or "",
            url=it.get("itemWebUrl") or it.get("itemHref") or "",
            description=it.get("shortDescription") or "",
            price=to_float(p.get("value")),
            currency=p.get("currency") or "EUR",
            image_urls=imgs[:4],
            location=", ".join(x for x in (loc.get("city"), loc.get("country")) if x),
            seller=(it.get("seller") or {}).get("username") or "",
            created_at=it.get("itemCreationDate") or "",
            site=market,
            country=(loc.get("country") or "").upper(),
            extra=extra,
        )

    # ------------------------------------------------------------------ API pubblica
    def _run(self, jobs) -> list[Listing]:
        out: dict[str, Listing] = {}
        errors = []
        for market, q, pages in jobs:
            try:
                for page in range(pages):
                    items, total = self._search(market, q, offset=page * 200)
                    for l in items:
                        out.setdefault(l.item_id, l)
                    if (page + 1) * 200 >= total:
                        break
            except BlockedError:
                raise
            except Exception as e:  # un mercato in errore non ferma gli altri
                errors.append(e)
                log.warning("eBay %s %r: %s", market, q, e)
        if errors and not out:
            raise errors[0]
        self.partial_errors = [str(e)[:150] for e in errors]
        return list(out.values())

    def live(self) -> list[Listing]:
        return self._run([(m, q, 1) for m in self.marketplaces for q in self._queries_live(m)])

    def deep(self) -> list[Listing]:
        return self._run([(m, q, self.deep_pages) for m in self.marketplaces for q in self.deep_queries]
                         + [(self.marketplaces[0], q, self.extra_deep_pages) for q in self.extra_queries])

    def enrich(self, listing: Listing) -> str:
        """Descrizione completa + caratteristiche (Lingua, Edizione, Caratteristiche...)."""
        market = listing.extra.get("marketplace") or self.marketplaces[0]
        r = self.session.get(ITEM_URL + quote(listing.item_id, safe=""), headers=self._headers(market), timeout=25)
        self.calls.add()
        if r.status_code != 200:
            return ""
        j = r.json()
        parts = [j.get("shortDescription") or "", strip_html(j.get("description") or "")[:4000]]
        for a in j.get("localizedAspects") or []:
            parts.append(f"{a.get('name')}: {a.get('value')}")
        return "\n".join(p for p in parts if p)
