from __future__ import annotations

import re

from ..models import Listing


class SourceError(Exception):
    """Errore generico di una piattaforma."""


class BlockedError(SourceError):
    """La piattaforma ci sta bloccando (403/429/captcha)."""


class Source:
    name = "base"
    label = "Base"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.poll_seconds = int(cfg.get("poll_seconds", 90))
        self.deep_pages = int(cfg.get("deep_pages", 3))
        self.live_queries = list(cfg.get("live_queries", ["charizard"]))
        self.deep_queries = list(cfg.get("deep_queries", ["charizard"]))
        self.extra_queries = list(cfg.get("extra_queries", []))   # ricerche oltre a quelle delle carte
        self.extra_deep_pages = int(cfg.get("extra_deep_pages", 2))
        self.partial_errors: list[str] = []   # errori di alcuni domini/mercati mentre gli altri funzionano

    def live(self) -> list[Listing]:
        """Annunci più recenti (chiamato ogni poll_seconds)."""
        raise NotImplementedError

    def deep(self) -> list[Listing]:
        """Scansione profonda degli annunci già esistenti (all'avvio e ogni N ore)."""
        raise NotImplementedError

    def enrich(self, listing: Listing) -> str:
        """Testo aggiuntivo (descrizione completa, caratteristiche) per i casi dubbi."""
        return ""

    def describe(self) -> str:
        return f"{self.label} ogni {self.poll_seconds}s"


def to_float(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = re.sub(r"[^\d,.\-]", "", str(value))
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def strip_html(html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html or "")
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = text.replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    return re.sub(r"\s+", " ", text).strip()
