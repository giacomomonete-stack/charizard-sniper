#!/usr/bin/env python3
"""Charizard Sniper - avvio.

  python main.py                     avvia il monitoraggio 24/7
  python main.py --telegram-setup    trova il tuo chat_id e manda un messaggio di prova
  python main.py --once --dry-run    un giro completo, stampa a schermo senza Telegram
  python main.py --check "titolo"    mostra come viene classificato un titolo
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import signal
import sys
import threading
from logging.handlers import RotatingFileHandler

from sniper.medals import QUERIES as MEDAL_QUERIES
from sniper.config import load_config
from sniper.engine import Engine
from sniper.http import HAVE_CFFI
from sniper.matcher import explain
from sniper.notifier import Telegram
from sniper.runner import DailyReporter, SourceRunner, maybe_report_once, persist_stats
from sniper.sources import EbaySource, SubitoSource, VintedSource
from sniper.store import Store
from sniper.vision import VisionChecker, fetch_image

log = logging.getLogger("sniper")


def setup_logging(log_file: str | None, verbose: bool, level: str = "INFO") -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        handlers.append(RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8"))
    lvl = logging.DEBUG if verbose else getattr(logging, str(level).upper(), logging.INFO)
    logging.basicConfig(level=lvl, handlers=handlers,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def build_sources(cfg: dict) -> list:
    sources = []
    for key, cls in (("ebay", EbaySource), ("vinted", VintedSource), ("subito", SubitoSource)):
        if not cfg[key].get("enabled", True):
            continue
        try:
            sources.append(cls(cfg[key]))
        except ValueError as e:
            log.error("%s disattivato: %s", key, e)
    return sources


def telegram_setup(tg: Telegram) -> None:
    chats = tg.discover_chats()
    if not chats:
        print("Nessuna chat trovata. Apri Telegram, cerca il tuo bot, premi AVVIA (/start), poi rilancia.")
        return
    print("Chat trovate (copia l'id in config.toml -> [telegram] chat_ids):")
    for cid, name in chats:
        print(f"  {cid}   {name}")
    tg.chat_ids = [c for c, _ in chats]
    tg.send("✅ Charizard Sniper collegato a questa chat.")
    print("Messaggio di prova inviato.")


def resolve_chats(tg: Telegram, store: Store) -> bool:
    """Se chat_ids non è impostato, usa la chat che ha premuto Avvia sul bot (e la ricorda)."""
    if tg.chat_ids:
        return True
    saved = store.meta_get("chat_ids")
    if saved:
        tg.chat_ids = saved.split(",")
        return True
    try:
        chats = tg.discover_chats()
    except Exception as e:
        log.error("Telegram: impossibile leggere le chat del bot (token giusto?): %s", e)
        return False
    if not chats:
        log.error("Telegram: il token è valido, è del bot '%s'.", getattr(tg, "bot_name", lambda: "?")())
        log.error("Telegram: nessuna chat trovata. Apri il tuo bot su Telegram e premi AVVIA, poi riprova.")
        return False
    tg.chat_ids = [c for c, _ in chats]
    store.meta_set("chat_ids", ",".join(tg.chat_ids))
    tg.send("✅ <b>Charizard Sniper collegato a questa chat.</b>\n"
            f"chat_id: <code>{', '.join(tg.chat_ids)}</code>\n"
            "Consiglio: salvalo anche come secret TELEGRAM_CHAT_IDS su GitHub.")
    return True


def startup_summary(cfg: dict, sources: list, vision) -> str:
    cards = [k for k, v in cfg["cards"].items() if v.get("enabled", True)]
    missing = [k for k in ("ebay", "vinted", "subito")
               if cfg[k].get("enabled", True) and k not in {s.name for s in sources}]
    text = ("🤖 <b>Charizard Sniper attivo</b>\n" + "\n".join(f"• {s.describe()}" for s in sources)
            + f"\nCarte: {', '.join(cards)}\nVerifica foto: "
            + ("locale (gratuita)" if getattr(vision, "local", False) else "AI" if vision else "disattivata"))
    if "ebay" in missing:
        text += "\n⚠️ eBay non attivo: mancano le chiavi EBAY_CLIENT_ID / EBAY_CLIENT_SECRET."
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description="Charizard Sniper")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--dry-run", action="store_true", help="non invia su Telegram, stampa a schermo")
    ap.add_argument("--samples", action="store_true", help="manda un esempio per categoria")
    ap.add_argument("--once", action="store_true", help="un solo giro (scansione profonda + recenti) e poi esce")
    ap.add_argument("--telegram-setup", action="store_true")
    ap.add_argument("--check", metavar="TITOLO", help="classifica un titolo e spiega perché")
    ap.add_argument("--desc", default="", help="descrizione opzionale per --check")
    ap.add_argument("--italia", action="store_true", help="con --check: annuncio pubblicato in Italia")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):  # console Windows: niente crash su emoji/giapponese
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass

    cfg = load_config(args.config)
    if args.check:
        print(explain(args.check, args.desc, italian_context=args.italia))
        return 0

    setup_logging(cfg["general"].get("log_file"), args.verbose, cfg["general"].get("log_level", "INFO"))
    try:
        tg = Telegram(cfg["telegram"]["bot_token"], cfg["telegram"]["chat_ids"], dry_run=args.dry_run,
                      image_fetcher=fetch_image, require_chats=False)
    except ValueError as e:
        log.error("Telegram: %s", e)
        return 1
    if args.telegram_setup:
        telegram_setup(tg)
        return 0

    store = Store(cfg["general"]["db_path"])
    if not args.dry_run and not resolve_chats(tg, store):
        return 1

    vision = None
    v_enabled = cfg["vision"].get("enabled")
    if v_enabled is True or (v_enabled == "auto" and cfg["vision"].get("anthropic_api_key")):
        try:
            vision = VisionChecker(cfg["vision"], store)
        except ValueError as e:
            log.error("verifica foto disattivata: %s", e)
    if vision is None and v_enabled in (True, "auto"):
        try:
            from sniper.photo import PhotoChecker  # gratuita, richiede OpenCV
            vision = PhotoChecker(cfg["vision"], store)
        except Exception as e:
            log.error("verifica foto locale disattivata: %s", e)

    if cfg["general"].get("medals", True):
        for name in ("ebay", "vinted", "subito"):
            cfg[name].setdefault("extra_queries", MEDAL_QUERIES)
    sources = build_sources(cfg)
    if not sources:
        log.error("Nessuna piattaforma attiva: controlla config.toml")
        return 1
    if not HAVE_CFFI:
        log.warning("Suggerito: pip install curl_cffi (riduce i blocchi di Vinted e Subito)")

    if args.samples:
        from sniper.photo import PhotoChecker
        from sniper.samples import run_samples
        run_samples(cfg, sources, tg, lambda st: PhotoChecker(cfg["vision"], st))
        return 0

    engine = Engine(cfg, store, tg, vision)
    stop = threading.Event()
    runners = [SourceRunner(s, engine, store, tg, cfg["general"], stop) for s in sources]
    hour = int(cfg["general"].get("daily_report_hour", 21))
    summary = startup_summary(cfg, sources, vision)

    if args.once:  # esecuzione breve (GitHub Actions, cron): un giro e poi esce
        if store.meta_get("welcomed") != "1":
            tg.send(summary)
            store.meta_set("welcomed", "1")
        for r in runners:
            r.run_checked()
        eb = next((s for s in sources if s.name == "ebay"), None)
        if engine.unreadable:
            log.warning("foto non scaricabili: %s annunci saltati (si riprova al prossimo giro)", engine.unreadable)
            today = dt.date.today().isoformat()
            if store.meta_get("unreadable_day") != today:
                tg.send(f"⚠️ {engine.unreadable} annunci saltati: non riesco a scaricare le foto per verificarle.")
                store.meta_set("unreadable_day", today)
        persist_stats(store, engine.stats, eb.calls.count if eb else 0)
        maybe_report_once(store, tg, hour, eb.daily_budget if eb else 0)
        log.info("Giro singolo completato.")
        return 0

    tg.send(summary)

    def ebay_info() -> str:
        eb = next((s for s in sources if s.name == "ebay"), None)
        return f"Chiamate API eBay oggi: {eb.calls.count}/{eb.daily_budget}" if eb else ""

    if hour >= 0:
        DailyReporter(engine, tg, store, hour, stop, extra_info=ebay_info).start()
    for r in runners:
        r.start()

    def _stop(*_):
        log.info("Arresto richiesto...")
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    while not stop.wait(1):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
