"""Cuore del sistema: classifica gli annunci, decide se avvisare, formatta i messaggi."""
from __future__ import annotations

import dataclasses
import datetime as dt
import html
import logging
import threading
from collections import defaultdict

from .medals import MEDALS, classify_medals, is_medal_title, needs_description
from .matcher import (POSSIBLE, STRONG, Match, classify, title_has_name)
from .models import Listing

log = logging.getLogger(__name__)

# Cambi APPROSSIMATIVI, usati solo per il filtro prezzo massimo e per l'indicazione "≈ €".
FX_TO_EUR = {"EUR": 1.0, "USD": 0.92, "GBP": 1.17, "CHF": 1.05, "PLN": 0.23, "CZK": 0.04, "SEK": 0.087,
             "DKK": 0.134, "HUF": 0.0025, "RON": 0.2, "JPY": 0.0061, "AUD": 0.6, "CAD": 0.66}

PHASE_TAG = {"live": "🆕 NUOVO", "initial": "📦 Già online", "deep": "🔎 Trovato in scansione"}
VERDICT_TXT = {"confirmed": "✅ conferma", "rejected": "❌ smentisce", "unsure": "❔ non sicuro"}


def to_eur(price, currency):
    if price is None:
        return None
    rate = FX_TO_EUR.get((currency or "EUR").upper())
    return price * rate if rate else None


def esc(s) -> str:
    return html.escape(str(s or ""), quote=False)


def _fmt_date(iso: str) -> str:
    try:
        d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return d.astimezone().strftime("%d/%m %H:%M")
    except Exception:
        return iso


def platform_label(l: Listing) -> str:
    if l.source == "ebay":
        return f"eBay {str(l.extra.get('marketplace', '')).replace('EBAY_', '')}".strip()
    if l.source == "vinted":
        return l.site.replace("www.", "").capitalize()
    return "Subito.it"


def _num(x: float, decimals: int = 2) -> str:
    """Formato italiano: 1.234,56"""
    return f"{x:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def format_price(l: Listing) -> str:
    if l.price is None:
        return "prezzo non indicato"
    cur = (l.currency or "EUR").upper()
    s = f"€{_num(l.price)}" if cur == "EUR" else f"{_num(l.price)} {cur}"
    eur = to_eur(l.price, cur)
    if cur != "EUR" and eur:
        s += f" (≈ €{_num(eur, 0)})"
    return s


def format_alert(l: Listing, m: Match, verdict: dict | None, phase: str) -> str:
    head = "🔥" if m.tier == STRONG else "🟡"
    if verdict and verdict.get("verdict") == "confirmed":
        head = "✅🔥"
    tier_txt = "match forte" if m.tier == STRONG else "POSSIBILE, da verificare"
    lines = [f"{head} <b>{esc(m.label)}</b>", f"{PHASE_TAG.get(phase, '')} · {tier_txt}", "",
             f"<b>{esc(l.title[:200])}</b>"]

    price = f"💶 <b>{esc(format_price(l))}</b>"
    opts = l.extra.get("buying_options") or []
    if "AUCTION" in opts:
        price += f" · ASTA ({l.extra.get('bids') or 0} offerte"
        price += f", fine {_fmt_date(l.extra['end_date'])})" if l.extra.get("end_date") else ")"
    if "BEST_OFFER" in opts:
        price += " · accetta offerte"
    if l.extra.get("total_with_fees"):
        price += f" · €{_num(l.extra['total_with_fees'])} con protezione acquisti"
    lines.append(price)

    where = f"🛒 {esc(platform_label(l))}"
    if l.location:
        where += f" · 📍 {esc(l.location)}"
    if l.seller:
        where += f" · 👤 {esc(l.seller)}"
    lines.append(where)
    if m.graded:
        lines.append(f"🏅 Gradata: {esc(m.graded)}")
    if m.reasons:
        lines.append(f"🔎 {esc('; '.join(m.reasons))}")
    for w in m.warnings:
        lines.append(f"⚠️ {esc(w)}")
    if verdict:
        if verdict.get("local"):
            tag = "✅" if verdict.get("verdict") == "confirmed" else "⚠️"
            lines.append(f"📷 Foto: {tag} {esc(verdict.get('note', ''))}")
        else:
            lines.append(f"🤖 Foto (AI): {VERDICT_TXT.get(verdict.get('verdict'), '?')} "
                         f"({verdict.get('confidence', 0):.0%}) {esc(verdict.get('note', ''))}")
    else:
        lines.append("📷 Foto NON verificata: controlla a mano")
    return "\n".join(lines)


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.data = defaultdict(lambda: {"cycles": 0, "errors": 0, "listings": 0, "alerts": 0, "last_error": ""})

    def add(self, source: str, **kw):
        with self.lock:
            for k, v in kw.items():
                if k == "last_error":
                    self.data[source][k] = v
                else:
                    self.data[source][k] += v

    def snapshot(self) -> dict:
        with self.lock:
            return {k: dict(v) for k, v in self.data.items()}


class Engine:
    def __init__(self, cfg: dict, store, telegram, vision=None):
        self.general = cfg["general"]
        self.cards = cfg["cards"]
        self.store = store
        self.telegram = telegram
        self.vision = vision
        self.stats = Stats()
        self.sent_this_run = 0
        self.unreadable = 0

    # ------------------------------------------------------------------ decisione
    def _matches(self, l: Listing, extra_text: str | None) -> list[Match]:
        desc = l.description + (f"\n{extra_text}" if extra_text else "")
        res = classify(l.title, desc, italian_context=(l.country == "IT")) if title_has_name(l.title) else []
        res += classify_medals(l.title, desc)
        return [m for m in res if self.cards.get(m.card, {}).get("enabled", True)]

    def _should_notify(self, m: Match, verdict: dict | None) -> bool:
        v = (verdict or {}).get("verdict")
        if v == "nophoto":
            self.unreadable += 1
            return False
        if m.tier == STRONG:
            # scartato solo se la foto smentisce con sicurezza alta
            return not (v == "rejected" and (verdict.get("confidence") or 0) >= 0.8)
        if v == "confirmed":
            return True
        if v == "rejected":
            return False
        return bool(self.cards.get(m.card, {}).get("notify_possible", False))

    # ------------------------------------------------------------------ elaborazione
    def process(self, source, listings: list[Listing], phase: str) -> int:
        sent = 0
        for l in listings:
            try:
                sent += self._process_one(source, l, phase)
            except Exception:
                log.exception("errore elaborando %s", l.key)
        self.stats.add(source.name, listings=len(listings), alerts=sent)
        return sent

    def _process_one(self, source, l: Listing, phase: str) -> int:
        if not title_has_name(l.title) and not is_medal_title(l.title):  # il soggetto deve essere nel titolo
            return 0
        self.store.upsert_item(l)
        extra = self.store.get_extra_text(l.source, l.item_id)
        opened = False
        if extra is None and self.general.get("fetch_details", True) and needs_description(l.title, l.description):
            try:
                extra = source.enrich(l) or ""
            except Exception as e:
                log.debug("enrich %s: %s", l.key, e)
                extra = ""
            opened = True
            self.store.set_extra_text(l.source, l.item_id, extra)
        matches = self._matches(l, extra)
        if not matches:
            return 0
        # casi dubbi: leggi una volta la descrizione completa (Vinted/eBay danno solo il titolo)
        needs_page = self.vision is not None or any(m.tier == POSSIBLE for m in matches)
        # prima del controllo foto va aperto l'annuncio: la ricerca può dare solo la copertina
        unchecked = self.vision is not None and any(
            not self.store.get_alert(l.source, l.item_id, m.card)
            and not self.store.vision_get(l.source, l.item_id, m.card + getattr(self.vision, "cache_tag", ""))
            for m in matches)
        if not opened and (unchecked or (extra is None and needs_page)) and self.general.get("fetch_details", True):
            try:
                extra = source.enrich(l) or ""
            except Exception as e:
                log.debug("enrich %s: %s", l.key, e)
                extra = extra or ""
            self.store.set_extra_text(l.source, l.item_id, extra)
            if extra:
                matches = self._matches(l, extra)
        return sum(self._handle(l, m, phase) for m in matches)

    def _handle(self, l: Listing, m: Match, phase: str) -> int:
        alert = self.store.get_alert(l.source, l.item_id, m.card)
        if alert:
            self._price_drop(l, m, alert)
            return 0
        max_eur = float(self.general.get("max_price_eur") or 0)
        eur = to_eur(l.price, l.currency)
        if max_eur and eur and eur > max_eur:
            return 0
        cap = int(self.general.get("max_alerts_per_run") or 0)
        if cap and self.sent_this_run >= cap:
            return 0  # non registrato: arriverà a un giro successivo
        verdict = None
        if self.vision and (m.card not in MEDALS or getattr(self.vision, "local", False)):
            try:
                verdict = self.vision.check(l, m.card)
            except Exception as e:
                log.warning("vision %s: %s", l.key, e)
        if not self._should_notify(m, verdict):
            return 0
        silent = phase == "initial" and not self.general.get("notify_existing_on_first_run", True)
        if not silent:
            self.telegram.send(format_alert(l, m, verdict, phase),
                               photo_url=l.image_urls[0] if l.image_urls else None,
                               button=("Apri annuncio", l.url) if l.url else None)
            if verdict and verdict.get("crop"):
                self.telegram.send_image(verdict["crop"], f"🔍 Ingrandimento · {esc(l.title[:150])}")
            log.info("AVVISO %s %s %s: %s", m.card, m.tier, l.key, l.title)
        self.store.record_alert(l, m.card, m.tier, silent)
        self.sent_this_run += 0 if silent else 1
        return 0 if silent else 1

    def _price_drop(self, l: Listing, m: Match, alert) -> None:
        pct = float(self.general.get("price_drop_alert_pct") or 0)
        old = alert["price"]
        if not pct or l.price is None or old is None or (alert["currency"] or "") != (l.currency or ""):
            return
        if "AUCTION" in (l.extra.get("buying_options") or []):
            return
        if l.price <= old * (1 - pct / 100):
            before = format_price(dataclasses.replace(l, price=old))
            text = (f"📉 <b>RIBASSO</b> · {esc(m.label)}\n<b>{esc(l.title[:200])}</b>\n"
                    f"💶 <b>{esc(format_price(l))}</b> (prima {esc(before)})\n🛒 {esc(platform_label(l))}")
            self.telegram.send(text, photo_url=l.image_urls[0] if l.image_urls else None,
                               button=("Apri annuncio", l.url) if l.url else None)
            self.store.update_alert_price(l.source, l.item_id, m.card, l.price)
