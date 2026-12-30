"""Thread per ogni piattaforma, salute delle fonti, report giornaliero.

Lo stato di salute (errori di fila, avvisi già mandati...) è salvato nel database, così funziona
sia con lo script sempre acceso sia con esecuzioni brevi ripetute (GitHub Actions, --once).
"""
from __future__ import annotations

import datetime as dt
import logging
import random
import threading
import time

from .engine import esc
from .sources.base import BlockedError

log = logging.getLogger(__name__)

DEEP_RETRY_SECONDS = 1800
MAX_BACKOFF = 900
STAT_FIELDS = ("cycles", "errors", "listings", "alerts")


class _Persisted:
    """Attributo salvato in meta: health:<fonte>:<nome>."""

    def __init__(self, cast, default):
        self.cast, self.default = cast, default

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        raw = obj.store.meta_get(f"health:{obj.source.name}:{self.name}")
        if raw is None:
            return self.default
        return self.cast(raw)

    def __set__(self, obj, value):
        obj.store.meta_set(f"health:{obj.source.name}:{self.name}", value)


def _bool(v) -> bool:
    return str(v) in ("1", "True", "true")


class SourceRunner(threading.Thread):
    failures = _Persisted(int, 0)
    deep_failures = _Persisted(int, 0)
    down_notified = _Persisted(_bool, False)
    partial_streak = _Persisted(int, 0)
    partial_notified = _Persisted(_bool, False)
    next_deep_try = _Persisted(float, 0.0)

    def __init__(self, source, engine, store, telegram, general: dict, stop: threading.Event):
        super().__init__(name=f"runner-{source.name}", daemon=True)
        self.source, self.engine, self.store, self.telegram = source, engine, store, telegram
        self.general, self.stop = general, stop
        self.deep_every = float(general.get("deep_scan_hours", 6)) * 3600
        self.alert_after = int(general.get("failure_alert_after", 5))

    # ------------------------------------------------------------------ stato
    @property
    def initialized(self) -> bool:
        return self.store.meta_get(f"initialized:{self.source.name}") == "1"

    def _deep_due(self) -> bool:
        if time.time() < self.next_deep_try:
            return False
        if self.store.meta_get(f"deep_queries:{self.source.name}", "") != self._query_signature():
            return True  # ricerche nuove: ripassa subito gli annunci esistenti
        last = float(self.store.meta_get(f"last_deep:{self.source.name}", 0) or 0)
        return not self.initialized or time.time() - last >= self.deep_every

    def _query_signature(self) -> str:
        return "|".join(getattr(self.source, "extra_queries", []))

    # ------------------------------------------------------------------ cicli
    def run_deep(self) -> None:
        first = not self.initialized
        phase = "initial" if first else "deep"
        log.info("%s: scansione profonda (%s)", self.source.label, phase)
        listings = self.source.deep()
        n = self.engine.process(self.source, listings, phase)
        self.store.meta_set(f"last_deep:{self.source.name}", time.time())
        self.store.meta_set(f"deep_queries:{self.source.name}", self._query_signature())
        self.store.meta_set(f"initialized:{self.source.name}", "1")
        log.info("%s: scansione profonda finita, %d annunci, %d avvisi", self.source.label, len(listings), n)
        if first:
            self.telegram.send(f"📦 <b>{esc(self.source.label)}</b>: scansione iniziale completata. "
                               f"Annunci analizzati: {len(listings)}, segnalati: {n}.")

    def run_live(self) -> int:
        phase = "live" if self.initialized else "initial"
        listings = self.source.live()
        return self.engine.process(self.source, listings, phase)

    def run_once(self) -> None:
        if self._deep_due():
            try:
                self.run_deep()
                self.deep_failures = 0
            except Exception as e:
                self.deep_failures += 1
                self.next_deep_try = time.time() + DEEP_RETRY_SECONDS
                log.warning("%s: scansione profonda fallita (%s), riprovo tra 30 min", self.source.label, e)
                if self.deep_failures == 3:
                    self.telegram.send(f"⚠️ <b>{esc(self.source.label)}</b>: la scansione degli annunci già "
                                       f"esistenti fallisce da 3 tentativi. Ultimo errore: {esc(e)}")
        self.run_live()

    def run_checked(self) -> bool:
        """Un giro completo con aggiornamento della salute. True se è andato bene."""
        try:
            self.run_once()
        except Exception as e:
            log.warning("%s: errore: %s", self.source.label, e)
            self._health(False, e)
            return False
        self._health(True, None)
        return True

    def run(self) -> None:
        while not self.stop.is_set():
            ok = self.run_checked()
            if ok:
                wait = self.source.poll_seconds * random.uniform(0.85, 1.15)
            else:
                wait = min(self.source.poll_seconds * (2 ** min(self.failures, 6)), MAX_BACKOFF)
            self.stop.wait(wait)

    # ------------------------------------------------------------------ salute
    def _health(self, ok: bool, err: Exception | None) -> None:
        name = self.source.name
        if ok:
            self.engine.stats.add(name, cycles=1)
            if self.down_notified:
                self.telegram.send(f"✅ <b>{esc(self.source.label)}</b> di nuovo operativo.")
                self.down_notified = False
            self.failures = 0
            self._partial_health()
            return
        self.failures += 1
        self.engine.stats.add(name, errors=1, last_error=str(err)[:200])
        if self.failures >= self.alert_after and not self.down_notified:
            hint = ""
            if isinstance(err, BlockedError):
                hint = ("\nProbabile blocco anti-bot. Rimedi: installa curl_cffi, aumenta poll_seconds, "
                        "fai girare lo script da una connessione di casa o imposta un proxy residenziale.")
            self.telegram.send(f"⚠️ <b>{esc(self.source.label)}</b>: {self.failures} errori di fila, "
                               f"non sto controllando questa piattaforma.\nUltimo errore: {esc(err)}{esc(hint)}")
            self.down_notified = True

    def _partial_health(self) -> None:
        """Una parte (es. vinted.de) non risponde mentre il resto funziona."""
        errs = getattr(self.source, "partial_errors", []) or []
        if not errs:
            if self.partial_notified:
                self.telegram.send(f"✅ <b>{esc(self.source.label)}</b>: tutti i siti di nuovo raggiungibili.")
            self.partial_streak, self.partial_notified = 0, False
            return
        self.partial_streak += 1
        if self.partial_streak >= self.alert_after and not self.partial_notified:
            self.telegram.send(f"⚠️ <b>{esc(self.source.label)}</b>: alcuni siti non rispondono da "
                               f"{self.partial_streak} giri (gli altri funzionano).\n{esc(errs[0])}")
            self.partial_notified = True


# ---------------------------------------------------------------------- report giornaliero

def build_report(snap: dict, store, extra: str = "") -> str:
    lines = ["📊 <b>Report giornaliero Charizard Sniper</b>"]
    for name, s in sorted(snap.items()):
        line = (f"• {esc(name)}: {s.get('cycles', 0)} controlli ok, {s.get('errors', 0)} errori, "
                f"{s.get('listings', 0)} annunci letti, {s.get('alerts', 0)} avvisi")
        if s.get("errors") and s.get("last_error"):
            line += f"\n   ultimo errore: {esc(str(s['last_error'])[:120])}"
        lines.append(line)
    if not snap:
        lines.append("Nessun controllo registrato oggi.")
    if extra:
        lines.append(extra)
    lines.append(f"Avvisi totali dall'inizio: {store.count_alerts()}")
    return "\n".join(lines)


def persist_stats(store, stats, ebay_calls: int = 0) -> None:
    """Somma le statistiche di questo giro a quelle del giorno (per le esecuzioni brevi)."""
    today = dt.date.today().isoformat()
    for src, s in stats.snapshot().items():
        for k in STAT_FIELDS:
            if s[k]:
                store.meta_add(f"day:{today}:{src}:{k}", s[k])
        if s["last_error"]:
            store.meta_set(f"day:{today}:{src}:last_error", s["last_error"])
    if ebay_calls:
        store.meta_add(f"ebaycalls:{today}", ebay_calls)


def stats_from_store(store, day: str) -> dict:
    snap: dict = {}
    for key, value in store.meta_prefix(f"day:{day}:").items():
        src, field = key.rsplit(":", 1)
        snap.setdefault(src, {})[field] = value if field == "last_error" else int(float(value))
    return snap


def maybe_report_once(store, telegram, hour: int, budget: int = 0) -> bool:
    """Per le esecuzioni brevi: manda il report del giorno alla prima esecuzione dopo l'ora scelta."""
    now = dt.datetime.now()
    today = now.date().isoformat()
    if hour < 0 or now.hour < hour or store.meta_get("last_report") == today:
        return False
    calls = int(float(store.meta_get(f"ebaycalls:{today}", 0) or 0))
    extra = f"Chiamate API eBay oggi: {calls}/{budget}" if budget else ""
    telegram.send(build_report(stats_from_store(store, today), store, extra))
    store.meta_set("last_report", today)
    return True


class DailyReporter(threading.Thread):
    """Per lo script sempre acceso."""

    def __init__(self, engine, telegram, store, hour: int, stop: threading.Event, extra_info=None):
        super().__init__(name="daily-report", daemon=True)
        self.engine, self.telegram, self.store, self.hour, self.stop = engine, telegram, store, hour, stop
        self.extra_info = extra_info  # callable -> str

    def build(self) -> str:
        return build_report(self.engine.stats.snapshot(), self.store, self.extra_info() if self.extra_info else "")

    def run(self) -> None:
        while not self.stop.wait(30):
            now = dt.datetime.now()
            today = now.date().isoformat()
            if now.hour == self.hour and self.store.meta_get("last_report") != today:
                self.telegram.send(self.build())
                self.store.meta_set("last_report", today)
                self.engine.stats.reset()
