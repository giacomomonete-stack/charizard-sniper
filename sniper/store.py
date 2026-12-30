"""Database SQLite: annunci visti, avvisi inviati, verifiche foto, stato."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading

from .medals import diameters_mm
from .models import Listing

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS items(
    source TEXT, item_id TEXT, title TEXT, price REAL, currency TEXT, url TEXT,
    extra_text TEXT, first_seen TEXT, last_seen TEXT,
    PRIMARY KEY(source, item_id));
CREATE TABLE IF NOT EXISTS alerts(
    source TEXT, item_id TEXT, card TEXT, tier TEXT, price REAL, currency TEXT,
    title TEXT, url TEXT, sent_at TEXT, silent INTEGER DEFAULT 0,
    PRIMARY KEY(source, item_id, card));
CREATE TABLE IF NOT EXISTS vision(
    source TEXT, item_id TEXT, card TEXT, result TEXT, checked_at TEXT,
    PRIMARY KEY(source, item_id, card));
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


def _kept(source: str, text):
    """Di eBay non si conservano titoli, link né descrizioni: restano ID e prezzo."""
    return "" if source == "ebay" else text


def _measures(text: str) -> str:
    """Della descrizione eBay serve solo il diametro (per Pio IX)."""
    return " ".join(f"diametro {d:g} mm" for d in diameters_mm(text))


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def _one(self, sql: str, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def _exec(self, sql: str, args=()):
        with self.lock:
            self.conn.execute(sql, args)
            self.conn.commit()

    # ------------------------------------------------------------------ items
    def upsert_item(self, l: Listing) -> bool:
        """Salva/aggiorna l'annuncio. True se non era mai stato visto."""
        now = _now()
        with self.lock:
            cur = self.conn.execute(
                "UPDATE items SET title=?, price=?, currency=?, url=?, last_seen=? WHERE source=? AND item_id=?",
                (_kept(l.source, l.title), l.price, l.currency, _kept(l.source, l.url), now, l.source, l.item_id))
            is_new = cur.rowcount == 0
            if is_new:
                self.conn.execute(
                    "INSERT INTO items(source,item_id,title,price,currency,url,first_seen,last_seen) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (l.source, l.item_id, _kept(l.source, l.title), l.price, l.currency, _kept(l.source, l.url), now, now))
            self.conn.commit()
        return is_new

    def get_extra_text(self, source: str, item_id: str) -> str | None:
        row = self._one("SELECT extra_text FROM items WHERE source=? AND item_id=?", (source, item_id))
        return row["extra_text"] if row else None

    def set_extra_text(self, source: str, item_id: str, text: str):
        self._exec("UPDATE items SET extra_text=? WHERE source=? AND item_id=?", (_measures(text or "") if source == "ebay" else text or "", source, item_id))

    # ------------------------------------------------------------------ alerts
    def get_alert(self, source: str, item_id: str, card: str):
        return self._one("SELECT * FROM alerts WHERE source=? AND item_id=? AND card=?", (source, item_id, card))

    def record_alert(self, l: Listing, card: str, tier: str, silent: bool = False):
        self._exec(
            "INSERT OR REPLACE INTO alerts(source,item_id,card,tier,price,currency,title,url,sent_at,silent) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (l.source, l.item_id, card, tier, l.price, l.currency, _kept(l.source, l.title), _kept(l.source, l.url), _now(), int(silent)))

    def update_alert_price(self, source: str, item_id: str, card: str, price: float):
        self._exec("UPDATE alerts SET price=? WHERE source=? AND item_id=? AND card=?", (price, source, item_id, card))

    def count_alerts(self) -> int:
        return self._one("SELECT COUNT(*) AS n FROM alerts")["n"]

    # ------------------------------------------------------------------ vision
    def vision_get(self, source: str, item_id: str, card: str) -> dict | None:
        row = self._one("SELECT result FROM vision WHERE source=? AND item_id=? AND card=?", (source, item_id, card))
        return json.loads(row["result"]) if row else None

    def vision_put(self, source: str, item_id: str, card: str, result: dict):
        self._exec("INSERT OR REPLACE INTO vision(source,item_id,card,result,checked_at) VALUES(?,?,?,?,?)",
                   (source, item_id, card, json.dumps(result, ensure_ascii=False), _now()))

    def vision_count_today(self) -> int:
        today = dt.date.today().isoformat()
        return self._one("SELECT COUNT(*) AS n FROM vision WHERE checked_at >= ?", (today,))["n"]

    # ------------------------------------------------------------------ meta
    def meta_get(self, key: str, default=None):
        row = self._one("SELECT value FROM meta WHERE key=?", (key,))
        return row["value"] if row else default

    def meta_set(self, key: str, value):
        self._exec("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, str(value)))

    def meta_add(self, key: str, n: int):
        self.meta_set(key, int(float(self.meta_get(key, 0) or 0)) + int(n))

    def meta_prefix(self, prefix: str) -> dict:
        with self.lock:
            rows = self.conn.execute("SELECT key, value FROM meta WHERE key LIKE ?", (prefix + "%",)).fetchall()
        return {r["key"][len(prefix):]: r["value"] for r in rows}
