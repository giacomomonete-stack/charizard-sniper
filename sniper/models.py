from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Listing:
    """Un annuncio normalizzato, uguale per tutte le piattaforme."""

    source: str                 # "ebay" | "vinted" | "subito"
    item_id: str
    title: str
    url: str
    description: str = ""
    price: Optional[float] = None
    currency: str = "EUR"
    image_urls: list[str] = field(default_factory=list)
    location: str = ""
    seller: str = ""
    created_at: str = ""
    site: str = ""              # es. "EBAY_IT", "www.vinted.fr", "subito.it"
    country: str = ""           # paese dell'annuncio / del sito (ISO, es. "IT")
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.item_id}"
