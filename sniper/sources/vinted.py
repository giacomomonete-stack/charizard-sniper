"""Vinted tramite l'API interna del sito (/api/v2/catalog/items).

Nessuna API pubblica: serve prima visitare la homepage per ottenere il cookie anonimo
`access_token_web`. Ogni dominio (vinted.it, .fr, .de...) ha il suo catalogo e il suo cookie.
Vinted blocca spesso gli IP dei datacenter: meglio far girare lo script da casa
o usare un proxy residenziale (campo `proxy` in config).
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import random
import re
import time
from urllib.parse import quote

from ..http import browser_session, proxies_for
from ..models import Listing
from .base import BlockedError, Source, SourceError, to_float

log = logging.getLogger(__name__)

DOMAIN_COUNTRY = {
    "it": "IT", "fr": "FR", "de": "DE", "es": "ES", "nl": "NL", "be": "BE", "at": "AT", "pl": "PL",
    "pt": "PT", "lu": "LU", "cz": "CZ", "sk": "SK", "lt": "LT", "co.uk": "GB", "com": "US",
    "se": "SE", "fi": "FI", "dk": "DK", "ro": "RO", "hu": "HU", "hr": "HR", "gr": "GR", "ie": "IE",
}
LOCAL_NAMES = {"FR": ["dracaufeu"], "BE": ["dracaufeu"], "LU": ["dracaufeu"],
               "DE": ["glurak"], "AT": ["glurak"]}
PER_PAGE = 96
MAX_PAGES = 10  # Vinted non va oltre pagina 10


class VintedSource(Source):
    name = "vinted"
    label = "Vinted"

    def __init__(self, cfg: dict, session_factory=browser_session):
        super().__init__(cfg)
        self.domains = list(cfg.get("domains", ["www.vinted.it"]))
        self.proxy = cfg.get("proxy") or None
        self.deep_pages = min(self.deep_pages, MAX_PAGES)
        self.session_factory = session_factory
        self.pause = float(cfg.get("pause_between_requests", 1.5))
        self._sessions: dict = {}

    def describe(self) -> str:
        return f"Vinted {', '.join(d.replace('www.', '') for d in self.domains)} ogni {self.poll_seconds}s"

    @staticmethod
    def country_of(domain: str) -> str:
        return DOMAIN_COUNTRY.get(domain.split("vinted.", 1)[-1], "")

    # ------------------------------------------------------------------ HTTP
    def _session(self, domain: str, fresh: bool = False):
        if fresh or domain not in self._sessions:
            s = self.session_factory()
            r = s.get(f"https://{domain}/", timeout=25, proxies=proxies_for(self.proxy))
            if r.status_code in (403, 429):
                raise BlockedError(f"Vinted {domain}: homepage HTTP {r.status_code} (IP bloccato?)")
            try:
                names = list(s.cookies.keys())
            except Exception:
                names = []
            if names and not any("access_token" in n for n in names):
                log.warning("Vinted %s: cookie access_token_web assente, l'API potrebbe rispondere 401", domain)
            self._sessions[domain] = s
        return self._sessions[domain]

    def _search(self, domain: str, q: str, page: int = 1) -> list[Listing]:
        url = f"https://{domain}/api/v2/catalog/items"
        params = {"search_text": q, "order": "newest_first", "per_page": PER_PAGE, "page": page}
        headers = {"Accept": "application/json, text/plain, */*",
                   "Referer": f"https://{domain}/catalog?search_text={quote(q)}&order=newest_first"}
        for attempt in range(2):
            s = self._session(domain, fresh=attempt > 0)
            r = s.get(url, params=params, headers=headers, timeout=25, proxies=proxies_for(self.proxy))
            if r.status_code == 401:
                continue  # token scaduto: nuova sessione
            if r.status_code in (403, 429):
                self._sessions.pop(domain, None)
                raise BlockedError(f"Vinted {domain}: HTTP {r.status_code} (rallentato o bloccato)")
            if r.status_code == 400 and page > 1:
                return []
            if r.status_code != 200:
                raise SourceError(f"Vinted {domain}: HTTP {r.status_code}")
            try:
                data = r.json()
            except ValueError:
                self._sessions.pop(domain, None)
                raise BlockedError(f"Vinted {domain}: risposta non JSON (captcha?)")
            return [self._parse(it, domain) for it in data.get("items") or []]
        raise SourceError(f"Vinted {domain}: 401 anche con sessione nuova")

    # ------------------------------------------------------------------ parsing
    def _parse(self, it: dict, domain: str) -> Listing:
        price = it.get("price")
        currency = it.get("currency") or "EUR"
        if isinstance(price, dict):
            amount = price.get("amount")
            currency = price.get("currency_code") or currency
        else:
            amount = price
        total = it.get("total_item_price")
        total_val = total.get("amount") if isinstance(total, dict) else total
        photo = it.get("photo") or {}
        imgs: list[str] = []
        for ph in [photo] + list(it.get("photos") or []):
            u = (ph or {}).get("full_size_url") or (ph or {}).get("url")
            if u and u not in imgs:
                imgs.append(u)
        ts = (photo.get("high_resolution") or {}).get("timestamp")
        created = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat() if ts else ""
        url = it.get("url") or f"https://{domain}/items/{it.get('id')}"
        if url.startswith("/"):
            url = f"https://{domain}{url}"
        user = it.get("user") or {}
        return Listing(
            source="vinted",
            item_id=str(it.get("id")),
            title=it.get("title") or "",
            url=url,
            description=it.get("description") or "",
            price=to_float(amount),
            currency=currency,
            image_urls=imgs[:4],
            seller=user.get("login") or "",
            created_at=created,
            site=domain,
            country=self.country_of(domain),
            extra={"brand": it.get("brand_title") or "", "condition": it.get("status") or "",
                   "total_with_fees": to_float(total_val)},
        )

    # ------------------------------------------------------------------ API pubblica
    def _queries_live(self, domain: str) -> list[str]:
        extra = [n for n in LOCAL_NAMES.get(self.country_of(domain), []) if n not in self.live_queries]
        return self.live_queries + extra

    def _run(self, jobs) -> list[Listing]:
        out: dict[str, Listing] = {}
        errors = []
        for domain, q, pages in jobs:
            try:
                for page in range(1, pages + 1):
                    items = self._search(domain, q, page)
                    for l in items:
                        out.setdefault(l.item_id, l)
                    time.sleep(self.pause + random.uniform(0, 1))
                    if len(items) < PER_PAGE:
                        break
            except Exception as e:
                errors.append(e)
                log.warning("Vinted %s %r: %s", domain, q, e)
        if errors and not out:
            raise errors[0]
        self.partial_errors = [str(e)[:150] for e in errors]
        return list(out.values())

    def live(self) -> list[Listing]:
        return self._run([(d, q, 1) for d in self.domains for q in self._queries_live(d)])

    def deep(self) -> list[Listing]:
        return self._run([(d, q, self.deep_pages) for d in self.domains for q in self.deep_queries])

    def enrich(self, listing: Listing) -> str:
        """Descrizione dalla pagina dell'annuncio (il catalogo dà solo il titolo)."""
        try:
            s = self._session(listing.site)
            r = s.get(listing.url, timeout=25, proxies=proxies_for(self.proxy))
            if r.status_code != 200:
                return ""
            return extract_vinted_description(r.text)
        except Exception as e:
            log.debug("Vinted enrich %s: %s", listing.url, e)
            return ""


def extract_vinted_description(page: str) -> str:
    parts = []
    m = re.search(r'"description"\s*:\s*"((?:[^"\\]|\\.){5,})"', page)
    if m:
        try:
            parts.append(json.loads(f'"{m.group(1)}"'))
        except ValueError:
            pass
    for m in re.finditer(r'<meta[^>]+(?:name|property)="(?:og:)?description"[^>]*content="([^"]*)"', page):
        parts.append(html.unescape(m.group(1)))
    seen, out = set(), []
    for p in parts:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return "\n".join(out)[:4000]
