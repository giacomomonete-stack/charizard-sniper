"""Subito.it: prima l'API interna (hades.subito.it), se fallisce la pagina web (__NEXT_DATA__).

Subito usa protezioni anti-bot (Akamai/DataDome) che bloccano gli IP dei datacenter:
da una connessione di casa italiana funziona molto meglio.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time

from ..http import browser_session, proxies_for
from ..models import Listing
from .base import BlockedError, Source, SourceError, to_float

log = logging.getLogger(__name__)

HADES_URL = "https://hades.subito.it/v1/search/items"
WEB_URL = "https://www.subito.it/annunci-italia/vendita/usato/"
PAGE_SIZE = 30
IMG_RULE = "?rule=fullscreen-1x-auto"


class SubitoSource(Source):
    name = "subito"
    label = "Subito"

    def __init__(self, cfg: dict, session_factory=browser_session):
        super().__init__(cfg)
        self.mode = cfg.get("mode", "auto")  # auto | api | html
        self.proxy = cfg.get("proxy") or None
        self.pause = float(cfg.get("pause_between_requests", 1.5))
        self.session_factory = session_factory
        self._s = None
        self._working_mode: str | None = None

    def describe(self) -> str:
        return f"Subito (tutta Italia) ogni {self.poll_seconds}s"

    def _session(self):
        if self._s is None:
            self._s = self.session_factory()
            try:  # visita la home per i cookie, ignora errori
                self._s.get("https://www.subito.it/", timeout=20, proxies=proxies_for(self.proxy))
            except Exception:
                pass
        return self._s

    # ------------------------------------------------------------------ HTTP
    def _search_api(self, q: str, page: int) -> list[dict]:
        params = {"q": q, "t": "s", "qso": "false", "shp": "false", "urg": "false",
                  "sort": "datedesc", "lim": PAGE_SIZE, "start": (page - 1) * PAGE_SIZE}
        headers = {"Accept": "application/json", "X-Subito-Channel": "44",
                   "Origin": "https://www.subito.it", "Referer": "https://www.subito.it/"}
        r = self._session().get(HADES_URL, params=params, headers=headers, timeout=25,
                                proxies=proxies_for(self.proxy))
        if r.status_code in (403, 429):
            raise BlockedError(f"Subito API: HTTP {r.status_code}")
        if r.status_code != 200:
            raise SourceError(f"Subito API: HTTP {r.status_code}")
        try:
            ads = r.json().get("ads")
        except ValueError:
            raise BlockedError("Subito API: risposta non JSON")
        if ads is None:
            raise SourceError("Subito API: formato cambiato (manca 'ads')")
        return ads

    def _search_html(self, q: str, page: int) -> list[dict]:
        params = {"q": q, "order": "datedesc"}
        if page > 1:
            params["o"] = page
        r = self._session().get(WEB_URL, params=params, timeout=25, proxies=proxies_for(self.proxy),
                                headers={"Accept": "text/html,application/xhtml+xml"})
        if r.status_code in (403, 429):
            raise BlockedError(f"Subito web: HTTP {r.status_code}")
        if r.status_code == 404 and page > 1:
            return []
        if r.status_code != 200:
            raise SourceError(f"Subito web: HTTP {r.status_code}")
        return ads_from_html(r.text)

    def _search(self, q: str, page: int) -> list[Listing]:
        order = ["api", "html"] if self.mode == "auto" else [self.mode]
        if self._working_mode in order:
            order.remove(self._working_mode)
            order.insert(0, self._working_mode)
        last_err: Exception | None = None
        for mode in order:
            try:
                ads = self._search_api(q, page) if mode == "api" else self._search_html(q, page)
                if self._working_mode != mode:
                    log.info("Subito: uso la modalità %s", mode)
                self._working_mode = mode
                return [parse_ad(a) for a in ads]
            except Exception as e:
                last_err = e
                log.debug("Subito %s fallita: %s", mode, e)
        raise last_err or SourceError("Subito: nessuna modalità disponibile")

    # ------------------------------------------------------------------ API pubblica
    def _run(self, queries, pages) -> list[Listing]:
        out: dict[str, Listing] = {}
        for q in queries:
            for page in range(1, pages + 1):
                items = self._search(q, page)
                for l in items:
                    out.setdefault(l.item_id, l)
                time.sleep(self.pause + random.uniform(0, 1))
                if len(items) < PAGE_SIZE - 5:
                    break
        return list(out.values())

    def live(self) -> list[Listing]:
        return self._run(self.live_queries + self.extra_queries, 1)

    def deep(self) -> list[Listing]:
        out = {l.item_id: l for l in self._run(self.deep_queries, self.deep_pages)}
        for l in self._run(self.extra_queries, self.extra_deep_pages):
            out.setdefault(l.item_id, l)
        return list(out.values())


# ---------------------------------------------------------------------- parsing (testabile offline)

def ads_from_html(page: str) -> list[dict]:
    m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        raise BlockedError("Subito web: manca __NEXT_DATA__ (captcha o sito cambiato)")
    data = json.loads(m.group(1))
    seen, ads = set(), []
    for ad in _walk_ads(data):
        if ad["urn"] not in seen:
            seen.add(ad["urn"])
            ads.append(ad)
    return ads


def _walk_ads(obj):
    if isinstance(obj, dict):
        if isinstance(obj.get("urn"), str) and (
                "subject" in obj or ("title" in obj and ("urls" in obj or "url" in obj))):
            yield obj
            return
        for v in obj.values():
            yield from _walk_ads(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_ads(v)


def _feature(ad: dict, uri: str):
    feats = ad.get("features") or []
    if isinstance(feats, dict):
        f = feats.get(uri)
        feats = [dict(f, uri=uri)] if isinstance(f, dict) else []
    for f in feats:
        if isinstance(f, dict) and f.get("uri") == uri:
            vals = f.get("values") or []
            if vals and isinstance(vals[0], dict):
                return vals[0].get("key") or vals[0].get("value")
    return None


def _image_url(img) -> str:
    if isinstance(img, str):
        u = img
    elif isinstance(img, dict):
        u = img.get("cdn_base_url") or img.get("cdnBaseUrl") or img.get("url") or ""
        if not u and isinstance(img.get("scale"), list) and img["scale"]:
            last = img["scale"][-1]
            u = last.get("secureuri") or last.get("uri") or ""
    else:
        u = ""
    if u and "images.sbito.it" in u and "?" not in u:
        u += IMG_RULE
    return u


def parse_ad(ad: dict) -> Listing:
    urn = ad.get("urn") or ""
    m = re.search(r"id:ad:([\w-]+)", urn) or re.search(r"(\d{6,})", urn)
    geo = ad.get("geo") or {}
    town = (geo.get("town") or {}).get("value") or (geo.get("city") or {}).get("value") or ""
    region = (geo.get("region") or {}).get("value") or ""
    urls = ad.get("urls") or {}
    return Listing(
        source="subito",
        item_id=m.group(1) if m else urn,
        title=ad.get("subject") or ad.get("title") or "",
        url=urls.get("default") or urls.get("mobile") or ad.get("url") or "",
        description=ad.get("body") or ad.get("description") or "",
        price=to_float(_feature(ad, "/price")),
        currency="EUR",
        image_urls=[u for u in (_image_url(i) for i in ad.get("images") or []) if u][:20],
        location=", ".join(x for x in (town, region) if x),
        seller=(ad.get("advertiser") or {}).get("name") or "",
        created_at=(ad.get("dates") or {}).get("display") or "",
        site="subito.it",
        country="IT",
        extra={"shippable": _feature(ad, "/item_shippable")},
    )
