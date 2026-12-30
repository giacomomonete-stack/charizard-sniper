"""Sessioni HTTP.

Per Vinted e Subito conviene `curl_cffi` (imita l'impronta TLS di Chrome: molti meno blocchi 403).
Se non è installato si usa `requests`, che funziona ma viene bloccato più spesso.
"""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)

CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

BASE_HEADERS = {
    "User-Agent": CHROME_UA,
    "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
}

try:  # opzionale
    from curl_cffi import requests as cffi_requests  # type: ignore
    HAVE_CFFI = True
except Exception:  # pragma: no cover
    cffi_requests = None
    HAVE_CFFI = False

_warned = False


def browser_session():
    """Sessione che si presenta come un browser Chrome."""
    global _warned
    if HAVE_CFFI:
        for target in ("chrome", "chrome131", "chrome124", "chrome120"):
            try:
                s = cffi_requests.Session(impersonate=target)
                s.headers.update({"Accept-Language": BASE_HEADERS["Accept-Language"]})
                return s
            except Exception:
                continue
    if not _warned:
        log.warning("curl_cffi non installato: Vinted/Subito potrebbero bloccare più spesso "
                    "(pip install curl_cffi)")
        _warned = True
    s = requests.Session()
    s.headers.update(BASE_HEADERS)
    return s


def plain_session():
    s = requests.Session()
    s.headers.update(BASE_HEADERS)
    return s


def proxies_for(proxy: str | None):
    return {"http": proxy, "https": proxy} if proxy else None
