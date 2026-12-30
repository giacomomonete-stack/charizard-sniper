"""Verifica facoltativa delle foto con Claude (API Anthropic).

Controlla ciò che il testo non può garantire:
  - giapponese: assenza della stella di rarità in basso a destra (No Rarity)
  - italiana:   presenza del timbro "EDIZIONE 1" a sinistra sotto l'illustrazione
L'AI legge solo le foto dell'annuncio: non autentica la carta e può sbagliare con foto piccole.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re

import requests

from .http import BASE_HEADERS
from .matcher import IT_CARD, JP_CARD
from .models import Listing

log = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com/v1/messages"
MAX_EDGE = 1568

JP_PROMPT = """Sei un esperto di carte Pokémon. Guarda le foto di questo annuncio.
Carta cercata: Charizard (リザードン) del set base GIAPPONESE 1996, No.006, LV.76, HP120, versione "NO RARITY" (prima tiratura).
Come si riconosce: nell'angolo IN BASSO A DESTRA della carta, vicino a "No.006", le tirature normali hanno un piccolo simbolo di rarità (stella ★). La versione No Rarity NON ha alcun simbolo lì.
Non è la carta cercata se: è in un'altra lingua, è una ristampa (Pokémon Card Game Classic 2023, 20th Anniversary CP6 con numero tipo 011/087, 25th Anniversary), è un'altra carta Charizard, o è un falso evidente.
Titolo dell'annuncio: <<TITLE>>
Rispondi SOLO con un oggetto JSON, senza altro testo:
{"is_target_card": true|false|null, "rarity_symbol": "absent"|"present"|"not_visible", "graded": "es. PSA 9" o null, "looks_fake": true|false|null, "confidence": numero 0-1, "note": "max 20 parole in italiano", "zone_image": numero della foto (da 1) che mostra meglio la zona, "zone_box": [x0,y0,x1,y1] in millesimi di larghezza e altezza di quella foto, o null}
zone_box = angolo in basso a destra della carta, compreso il testo "No.006"."""

IT_PROMPT = """Sei un esperto di carte Pokémon. Guarda le foto di questo annuncio.
Carta cercata: Charizard del set base ITALIANO (testo in italiano, es. "Pokémon fiamma", "Brucia energia", "Turbofuoco"), numero 4/102, PRIMA EDIZIONE.
Come si riconosce la prima edizione: un timbro nero rotondo con la scritta "EDIZIONE" e il numero 1, sul lato SINISTRO subito sotto il riquadro dell'illustrazione. Le tirature "unlimited" non hanno il timbro.
Non è la carta cercata se: è in un'altra lingua, è Charizard Oscuro o Charizard di Blaine, è Base Set 2, Evoluzioni, Celebrations, o è un falso evidente.
Titolo dell'annuncio: <<TITLE>>
Rispondi SOLO con un oggetto JSON, senza altro testo:
{"is_target_card": true|false|null, "language": "it"|"en"|"de"|"fr"|"es"|"ja"|"other"|"unknown", "first_edition_stamp": "present"|"absent"|"not_visible", "graded": "es. PSA 9" o null, "looks_fake": true|false|null, "confidence": numero 0-1, "note": "max 20 parole in italiano", "zone_image": numero della foto (da 1) che mostra meglio la zona, "zone_box": [x0,y0,x1,y1] in millesimi di larghezza e altezza di quella foto, o null}
zone_box = fascia sinistra della carta subito sotto il riquadro dell'illustrazione, dove sta (o starebbe) il timbro."""


def _media_type(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _shrink(data: bytes) -> tuple[bytes, str] | None:
    """Ridimensiona a max 1568 px (meno costo) se Pillow è installato."""
    mt = _media_type(data)
    if not mt:
        return None
    try:
        from PIL import Image  # type: ignore
        im = Image.open(io.BytesIO(data))
        if max(im.size) > MAX_EDGE or mt != "image/jpeg":
            im = im.convert("RGB")
            im.thumbnail((MAX_EDGE, MAX_EDGE))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=88)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        pass
    return data, mt


ZOOM_PROMPTS = {
    JP_CARD: """Questo è un ingrandimento dall'annuncio di una carta Pokémon giapponese. Dovrebbe mostrare l'angolo IN BASSO A DESTRA della carta, con "No.006".
C'è un simbolo di rarità (una piccola stella ★) in quell'angolo?
Rispondi "absent" SOLO se l'angolo della carta è inquadrato per intero, a fuoco e senza riflessi, e la stella non c'è. Nel dubbio rispondi "not_visible".
Solo JSON: {"zone_correct": true|false, "mark": "present"|"absent"|"not_visible", "confidence": numero 0-1}""",
    IT_CARD: """Questo è un ingrandimento dall'annuncio di una carta Pokémon italiana. Dovrebbe mostrare la zona a SINISTRA subito sotto l'illustrazione.
C'è il timbro nero rotondo della prima edizione ("EDIZIONE" con il numero 1)?
Rispondi "absent" SOLO se la zona è inquadrata per intero, a fuoco e senza riflessi, e il timbro non c'è. Nel dubbio rispondi "not_visible".
Solo JSON: {"zone_correct": true|false, "mark": "present"|"absent"|"not_visible", "confidence": numero 0-1}""",
}
MARK_KEY = {JP_CARD: "rarity_symbol", IT_CARD: "first_edition_stamp"}


def crop_zone(data: bytes, box) -> tuple[bytes, str] | None:
    """Ritaglia la zona (millesimi) dalla foto originale, con margine, e la ingrandisce."""
    try:
        from PIL import Image  # type: ignore
        x0, y0, x1, y1 = (min(max(float(v), 0), 1000) / 1000 for v in box)
        if x1 <= x0 or y1 <= y0:
            return None
        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        mx, my = (x1 - x0) * 0.25, (y1 - y0) * 0.25
        im = im.crop((int(max(x0 - mx, 0) * w), int(max(y0 - my, 0) * h),
                      int(min(x1 + mx, 1) * w), int(min(y1 + my, 1) * h)))
        if min(im.size) < 2:
            return None
        k = 900 / max(im.size)
        if k > 1:
            im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
        im.thumbnail((MAX_EDGE, MAX_EDGE))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=92)
        return buf.getvalue(), "image/jpeg"
    except Exception as e:
        log.debug("ritaglio: %s", e)
        return None


def _image_block(data: bytes, mt: str) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": mt, "data": base64.b64encode(data).decode()}}


def _variants(url: str) -> list[str]:
    """Subito rifiuta alcuni formati: prova anche gli altri."""
    if "images.sbito.it" not in url:
        return [url]
    base = url.split("?")[0]
    return [url, f"{base}?rule=gallery-desktop-1x-auto", f"{base}?rule=images_1024x768", base]


def fetch_image(url: str, session=None) -> bytes | None:
    for u in _variants(url):
        data = _fetch_one(u, session)
        if data:
            return data
    return None


def _fetch_one(url: str, session=None) -> bytes | None:
    try:
        s = session or requests
        r = s.get(url, timeout=25, headers=BASE_HEADERS)
        if r.status_code == 200 and _media_type(r.content):
            return r.content
    except Exception as e:
        log.debug("download foto %s: %s", url, e)
    return None


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except ValueError:
        return {}


def verdict_from(card: str, j: dict) -> dict:
    """Trasforma la risposta dell'AI in: confirmed / rejected / unsure."""
    try:
        conf = float(j.get("confidence") or 0)
    except (TypeError, ValueError):
        conf = 0.0
    note = str(j.get("note") or "")[:160]
    v = "unsure"
    if j.get("looks_fake") is True and conf >= 0.7:
        v, note = "rejected", f"possibile falso. {note}"
    elif j.get("is_target_card") is False and conf >= 0.7:
        v = "rejected"
    elif card == JP_CARD:
        rs = j.get("rarity_symbol")
        if rs == "present" and conf >= 0.6:
            v = "rejected"
        elif rs == "absent" and conf >= 0.6:
            v = "confirmed"
    elif card == IT_CARD:
        lang, stamp = j.get("language"), j.get("first_edition_stamp")
        if lang not in (None, "it", "unknown") and conf >= 0.7:
            v = "rejected"
        elif stamp == "absent" and conf >= 0.6:
            v = "rejected"
        elif stamp == "present" and conf >= 0.6:
            v = "confirmed"
    return {"verdict": v, "confidence": conf, "note": note, "graded": j.get("graded"), "raw": j}


class VisionChecker:
    def __init__(self, cfg: dict, store, session=None):
        self.api_key = (cfg.get("anthropic_api_key") or "").strip()
        if not self.api_key:
            raise ValueError("vision: anthropic_api_key mancante")
        self.model = cfg.get("model", "claude-sonnet-5-6")
        self.mode = cfg.get("mode", "all")
        self.max_per_day = int(cfg.get("max_checks_per_day", 150))
        self.max_images = int(cfg.get("max_images", 4))
        self.store = store
        self.session = session or requests.Session()

    def check(self, listing: Listing, card: str) -> dict | None:
        cached = self.store.vision_get(listing.source, listing.item_id, card)
        if cached:
            return cached
        if self.store.vision_count_today() >= self.max_per_day:
            log.info("vision: limite giornaliero raggiunto (%s)", self.max_per_day)
            return None
        blocks, originals = [], []
        for url in listing.image_urls[: self.max_images]:
            raw = fetch_image(url)
            shrunk = _shrink(raw) if raw else None
            if shrunk:
                blocks.append(_image_block(*shrunk))
                originals.append(raw)
        if not blocks:
            return None
        prompt = (JP_PROMPT if card == JP_CARD else IT_PROMPT).replace("<<TITLE>>", listing.title[:200])
        first = self._ask(blocks, prompt)
        if first is None:
            return None
        # secondo passaggio: il segno si giudica solo sull'ingrandimento
        key = MARK_KEY[card]
        first[key] = "not_visible"
        crop = None
        try:
            i = int(first.get("zone_image") or 0) - 1
            if 0 <= i < len(originals) and len(first.get("zone_box") or []) == 4:
                crop = crop_zone(originals[i], first["zone_box"])
        except (TypeError, ValueError):
            pass
        zoom = self._ask([_image_block(*crop)], ZOOM_PROMPTS[card]) if crop else None
        if zoom and zoom.get("zone_correct") is True and zoom.get("mark") in ("present", "absent"):
            first[key] = zoom["mark"]
            first["confidence"] = min(float(first.get("confidence") or 0), float(zoom.get("confidence") or 0))
        result = verdict_from(card, first)
        self.store.vision_put(listing.source, listing.item_id, card, result)
        return result

    def _ask(self, blocks: list, prompt: str) -> dict | None:
        body = {"model": self.model, "max_tokens": 1000,
                "messages": [{"role": "user", "content": blocks + [{"type": "text", "text": prompt}]}]}
        try:
            r = self.session.post(API_URL, json=body, timeout=90, headers={
                "x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                "content-type": "application/json"})
        except requests.RequestException as e:
            log.warning("vision: %s", e)
            return None
        if r.status_code != 200:
            log.warning("vision HTTP %s: %s", r.status_code, r.text[:200])
            return None
        text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
        return parse_json(text) or None
