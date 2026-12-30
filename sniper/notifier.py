"""Invio messaggi Telegram (Bot API)."""
from __future__ import annotations

import json
import logging
import threading
import time

import requests

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096


class Telegram:
    def __init__(self, token: str, chat_ids, dry_run: bool = False, image_fetcher=None, require_chats: bool = True):
        self.token = (token or "").strip()
        self.chat_ids = [str(c).strip() for c in (chat_ids or []) if str(c).strip()]
        self.dry_run = dry_run
        self.image_fetcher = image_fetcher  # callable(url) -> bytes | None, per caricare la foto se Telegram non riesce
        self.session = requests.Session()
        self.lock = threading.Lock()
        self._last = 0.0
        if not dry_run and not self.token:
            raise ValueError("manca [telegram] bot_token in config.toml (vedi README, punto 2)")
        if not dry_run and require_chats and not self.chat_ids:
            raise ValueError("manca [telegram] chat_ids: lancia  python main.py --telegram-setup")

    def _call(self, method: str, data: dict, files=None) -> dict:
        url = API.format(token=self.token, method=method)
        for _ in range(4):
            try:
                r = self.session.post(url, data=data, files=files, timeout=30)
            except requests.RequestException as e:
                log.warning("Telegram %s: %s", method, e)
                time.sleep(3)
                continue
            try:
                j = r.json()
            except ValueError:
                j = {"ok": False, "description": r.text[:200]}
            if r.status_code == 429:
                wait = int((j.get("parameters") or {}).get("retry_after", 5))
                time.sleep(wait + 1)
                continue
            if not j.get("ok"):
                log.warning("Telegram %s fallito: %s", method, j.get("description"))
            return j
        return {"ok": False}

    def send(self, text: str, photo_url: str | None = None, button: tuple[str, str] | None = None) -> bool:
        if self.dry_run:
            print("\n" + "=" * 60 + "\n[TELEGRAM dry-run]" + (f" foto={photo_url}" if photo_url else ""))
            print(text + (f"\n[bottone] {button[0]} -> {button[1]}" if button else ""))
            return True
        markup = json.dumps({"inline_keyboard": [[{"text": button[0], "url": button[1]}]]}) if button else None
        ok_all = True
        with self.lock:
            for chat in self.chat_ids:
                wait = 1.1 - (time.time() - self._last)  # max ~1 messaggio/secondo per chat
                if wait > 0:
                    time.sleep(wait)
                ok = False
                if photo_url and len(text) <= CAPTION_LIMIT:
                    base = {"chat_id": chat, "caption": text, "parse_mode": "HTML", "reply_markup": markup}
                    ok = self._call("sendPhoto", dict(base, photo=photo_url)).get("ok", False)
                    if not ok and self.image_fetcher:
                        img = self.image_fetcher(photo_url)
                        if img:
                            ok = self._call("sendPhoto", base, files={"photo": ("foto.jpg", img)}).get("ok", False)
                if not ok:
                    ok = self._call("sendMessage", {
                        "chat_id": chat, "text": text[:TEXT_LIMIT], "parse_mode": "HTML",
                        "reply_markup": markup, "disable_web_page_preview": "false"}).get("ok", False)
                if not ok and button:  # es. link rifiutato dal bottone: manda il link nel testo
                    ok = self._call("sendMessage", {
                        "chat_id": chat, "text": f"{text}\n\n{button[1]}"[:TEXT_LIMIT],
                        "parse_mode": "HTML"}).get("ok", False)
                self._last = time.time()
                ok_all = ok_all and ok
        return ok_all

    def send_image(self, data: bytes, caption: str = "") -> bool:
        if self.dry_run:
            print(f"[TELEGRAM dry-run] immagine di {len(data)} byte: {caption}")
            return True
        ok = True
        with self.lock:
            for chat in self.chat_ids:
                time.sleep(max(0.0, 1.1 - (time.time() - self._last)))
                ok = self._call("sendPhoto", {"chat_id": chat, "caption": caption, "parse_mode": "HTML"},
                                files={"photo": ("zoom.jpg", data)}).get("ok", False) and ok
                self._last = time.time()
        return ok

    # ------------------------------------------------------------------ setup
    def bot_name(self) -> str:
        """Nome visibile del bot a cui appartiene il token."""
        try:
            r = self.session.get(API.format(token=self.token, method="getMe"), timeout=30)
            return r.json().get("result", {}).get("first_name", "?")
        except Exception:
            return "?"

    def discover_chats(self) -> list[tuple[str, str]]:
        """Chat che hanno scritto al bot (serve aver mandato /start al bot)."""
        r = self.session.get(API.format(token=self.token, method="getUpdates"), timeout=30)
        data = r.json()
        if not data.get("ok", True):
            # solo codice e descrizione: l'URL contiene il token
            raise RuntimeError(f"errore {data.get('error_code')}: {data.get('description')}")
        chats = {}
        for upd in data.get("result", []):
            for key in ("message", "channel_post", "my_chat_member", "edited_message"):
                chat = (upd.get(key) or {}).get("chat")
                if chat:
                    name = chat.get("title") or " ".join(
                        x for x in (chat.get("first_name"), chat.get("last_name")) if x) or chat.get("username", "")
                    chats[str(chat["id"])] = name
        return list(chats.items())
