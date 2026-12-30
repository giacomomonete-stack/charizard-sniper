"""Modalità esempi: un annuncio vero per ogni carta/medaglia, con l'esito dei controlli.

Non registra nulla: non cambia cosa il bot considera già segnalato.
"""
from __future__ import annotations

import copy
import logging
import tempfile
from pathlib import Path

from .engine import Engine, esc, format_alert
from .matcher import CARD_LABELS, IT_CARD, JP_CARD, title_has_name
from .medals import MEDALS, is_medal_title, needs_description
from .store import Store

log = logging.getLogger(__name__)

MAX_PHOTO_CHECKS = 60  # per categoria
CATEGORIES = (JP_CARD, IT_CARD, *MEDALS)


def run_samples(cfg: dict, sources: list, telegram, checker_factory) -> None:
    store = Store(str(Path(tempfile.mkdtemp()) / "samples.db"))  # vuoto: ricontrolla tutto
    checker = checker_factory(store)
    engine = Engine(copy.deepcopy(cfg), store, telegram, checker)
    stats = {c: {"title": 0, "checked": 0, "rejected": 0, "nophoto": 0} for c in CATEGORIES}
    found: dict = {}
    rejected: dict = {}
    telegram.send("🧪 <b>Esempi in arrivo</b>: un annuncio per categoria, preso ora dai siti. Ci vogliono alcuni minuti.")
    for source in sources:
        try:
            listings = source.deep()
        except Exception as e:
            telegram.send(f"⚠️ {esc(source.label)}: non risponde ({esc(e)})")
            continue
        for l in listings:
            if not title_has_name(l.title) and not is_medal_title(l.title):
                continue
            try:
                extra = None
                matches = engine._matches(l, None)
                if needs_description(l.title, l.description) or any(m.card not in found for m in matches):
                    extra = source.enrich(l) or ""
                    matches = engine._matches(l, extra)
                for m in matches:
                    s = stats[m.card]
                    s["title"] += 1
                    if m.card in found or s["checked"] >= MAX_PHOTO_CHECKS:
                        continue
                    verdict = checker.check(l, m.card)
                    s["checked"] += 1
                    v = verdict.get("verdict")
                    if v == "nophoto":
                        s["nophoto"] += 1
                    elif engine._should_notify(m, verdict):
                        found[m.card] = (l, m, verdict)
                        _send(telegram, "🧪 <b>ESEMPIO · SUPERA I CONTROLLI</b>", l, m, verdict)
                    else:
                        s["rejected"] += 1
                        rejected.setdefault(m.card, (l, m, verdict))
            except Exception:
                log.exception("esempio: errore su un annuncio")
    for card in CATEGORIES:
        if card in found:
            continue
        if card in rejected:
            _send(telegram, "🧪 <b>ESEMPIO · SCARTATO</b> (non ti arriverebbe)", *rejected[card])
        else:
            telegram.send(f"🧪 {esc(CARD_LABELS[card])}: nessun annuncio trovato con il titolo giusto.")
    lines = ["🧪 <b>Riepilogo controlli</b>", "titolo ok / foto controllate / scartate / senza foto"]
    for card in CATEGORIES:
        s = stats[card]
        lines.append(f"• {esc(CARD_LABELS[card])}: {s['title']} / {s['checked']} / {s['rejected']} / {s['nophoto']}")
    telegram.send("\n".join(lines))


def _send(telegram, head, l, m, verdict):
    telegram.send(f"{head}\n{format_alert(l, m, verdict, 'deep')}",
                  photo_url=l.image_urls[0] if l.image_urls else None,
                  button=("Apri annuncio", l.url) if l.url else None)
    if verdict.get("crop"):
        telegram.send_image(verdict["crop"], f"🔍 Ingrandimento · {esc(l.title[:150])}")
