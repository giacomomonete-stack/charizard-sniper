"""Medaglie cercate: riconoscimento dal titolo (nessuna verifica delle foto)."""
from __future__ import annotations

import re

from .matcher import CARD_LABELS, STRONG, Match, fold

MEDALS = {
    "med_murat": "Medaglia JOACHIM / GIOACCHINO MURAT",
    "med_pio": "Medaglia PIO IX · diametro 70 mm o più",
    "med_ottagonale": "Medaglia OTTAGONALE di Napoli",
    "med_cri": "Medaglia CROCE ROSSA ITALIANA",
    "med_ferdinando": "Medaglia FERDINANDO DI BORBONE",
}
CARD_LABELS.update(MEDALS)

QUERIES = [
    "medaglia murat", "medaille murat",
    "medaglia pio ix", "medaglia pius ix", "medaglia pivs ix", "medaglia piee ix", "medaglia pii iv",
    "medaglia pio iv",
    "medaglia ottagonale napoli", "chemin de fer naples",
    "medaglia croce rossa",
    "medaglia ferdinando borbone", "medaglia ferdinandus", "medaglia due sicilie",
]

_WORD = re.compile(r"medagli|medaill|\bmedal|\bjeton|\bgetton")
_NO = re.compile(r"riproduz|\breplica|\bcopia\b|\bfalso\b|\bfake\b|ristampa|\blibro\b|\bcatalogo\b|francobollo|cartolina")

_MURAT = re.compile(r"\bmurat\b|\b(?:gioacchino|joachim|ioachim)\s+napol")
_PIO = re.compile(r"\b(?:pio|pius|pivs|piee|pie|pii)\s*\.?\s*ix\b|\b(?:pio|pius|pivs|pii)\s*\.?\s*iv\b")
_OCT = re.compile(r"ottagon|octogon|octagon|achteck")
_NAPLES = re.compile(r"napol|naples|neapel|nocera|castell?amm?are")
_CRI = re.compile(r"croce\s+rossa|italian\s+red\s+cross|croix[\s-]rouge\s+italien")
_METAL = re.compile(r"argent|silver|\boro\b|dorat|\bgold")
_BRONZE = re.compile(r"bronz")
_FERD = re.compile(r"ferdinand|ferd\.")
_BOURBON = re.compile(r"borbon|bourbon|due\s+sicilie|deux[\s-]+siciles|two\s+sicilies|sicilia|napol|naples|"
                      r"\bferdinand\w*\s+(?:ii|iv)\b")

_NUM = r"(\d{1,3}(?:[.,]\d+)?)"
_DIAMETER = [
    re.compile(rf"(?:diametro|diam\.?|diameter|diametre|durchmesser|ø|⌀)\s*[:=]?\s*(?:di\s+|circa\s+|ca\.?\s+)?"
               rf"(?:mm\.?\s*|cm\.?\s*)?{_NUM}\s*(mm|cm)?"),
    re.compile(rf"(?<![\d.,]){_NUM}\s*(mm|cm)\b"),
    re.compile(rf"\b(mm|cm)\.?\s*{_NUM}"),
]


def diameters_mm(text: str) -> list[float]:
    out = []
    low = (text or "").lower()
    for i, rx in enumerate(_DIAMETER):
        for m in rx.finditer(low):
            number, unit = (m.group(2), m.group(1)) if i == 2 else (m.group(1), m.group(2))
            value = float(number.replace(",", "."))
            if unit == "cm" or (not unit and value < 20):
                value *= 10
            if value <= 300:
                out.append(value)
    return out


def _candidates(title: str) -> list[str]:
    t = fold(title)
    if _NO.search(t):
        return []
    medal = bool(_WORD.search(t))
    found = []
    if medal and _MURAT.search(t):
        found.append("med_murat")
    if medal and _PIO.search(t):
        found.append("med_pio")
    if _NAPLES.search(t) and (_OCT.search(t) or (medal and re.search(r"ferrovia|chemin|nocera", t))) \
            and (medal or _OCT.search(t)):
        found.append("med_ottagonale")
    if medal and _CRI.search(t) and not (_BRONZE.search(t) and not _METAL.search(t)):
        found.append("med_cri")
    if medal and _FERD.search(t) and _BOURBON.search(t):
        found.append("med_ferdinando")
    return found


def is_medal_title(title: str) -> bool:
    return bool(_candidates(title))


def needs_description(title: str, description: str = "") -> bool:
    """Pio IX senza diametro nel testo: bisogna leggere la pagina."""
    return "med_pio" in _candidates(title) and not diameters_mm(f"{title}\n{description}")


def classify_medals(title: str, description: str = "") -> list[Match]:
    results = []
    for card in _candidates(title):
        reasons = ["soggetto nel titolo"]
        if card == "med_pio":
            big = [d for d in diameters_mm(f"{title}\n{description}") if d >= 70]
            if not big:
                continue
            reasons.append(f"diametro indicato: {max(big):g} mm")
        results.append(Match(card=card, tier=STRONG, reasons=reasons))
    return results
