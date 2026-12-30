"""Caricamento di config.toml con valori predefiniti e variabili d'ambiente."""
from __future__ import annotations

import copy
import os
import tomllib

DEFAULTS = {
    "telegram": {"bot_token": "", "chat_ids": []},
    "general": {
        "db_path": "sniper.db",
        "log_file": "sniper.log",
        "log_level": "INFO",
        "deep_scan_hours": 6,
        "notify_existing_on_first_run": True,
        "max_price_eur": 0,
        "daily_report_hour": 21,
        "price_drop_alert_pct": 5,
        "failure_alert_after": 5,
        "fetch_details": True,
    },
    "cards": {
        "jp_no_rarity": {"enabled": True, "notify_possible": True},
        "it_first_edition": {"enabled": True, "notify_possible": False},
    },
    "ebay": {
        "enabled": True,
        "client_id": "",
        "client_secret": "",
        "marketplaces": ["EBAY_IT", "EBAY_US", "EBAY_DE"],
        "ship_to": "IT",
        "poll_seconds": 90,
        "category_ids": "183454",
        "daily_call_budget": 4500,
        "live_queries": ["charizard"],
        "deep_queries": [
            "charizard no rarity", "charizard japanese base", "charizard giapponese", "リザードン 初版",
            "charizard prima edizione", "charizard 1st edition italian", "charizard ita 1st",
        ],
        "deep_pages": 2,
    },
    "vinted": {
        "enabled": True,
        "domains": ["www.vinted.it", "www.vinted.fr", "www.vinted.de"],
        "poll_seconds": 90,
        "live_queries": ["charizard"],
        "deep_queries": [
            "charizard giapponese", "charizard japanese", "charizard japonais", "charizard no rarity",
            "charizard prima edizione", "charizard 1st edition", "charizard ita",
        ],
        "deep_pages": 3,
        "proxy": "",
        "pause_between_requests": 1.5,
    },
    "subito": {
        "enabled": True,
        "poll_seconds": 90,
        "live_queries": ["charizard"],
        "deep_queries": ["charizard"],
        "deep_pages": 15,
        "mode": "auto",
        "proxy": "",
        "pause_between_requests": 1.5,
    },
    "vision": {
        "enabled": False,
        "anthropic_api_key": "",
        "model": "claude-sonnet-5-5",
        "mode": "possible",
        "max_checks_per_day": 150,
        "max_images": 3,
    },
}

ENV_OVERRIDES = {
    "TELEGRAM_BOT_TOKEN": ("telegram", "bot_token"),
    "EBAY_CLIENT_ID": ("ebay", "client_id"),
    "EBAY_CLIENT_SECRET": ("ebay", "client_secret"),
    "ANTHROPIC_API_KEY": ("vision", "anthropic_api_key"),
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | None) -> dict:
    data = {}
    if path and os.path.exists(path):
        with open(path, "rb") as f:
            data = tomllib.load(f)
    cfg = _merge(DEFAULTS, data)
    for env, (section, key) in ENV_OVERRIDES.items():
        if os.environ.get(env):
            cfg[section][key] = os.environ[env]
    if os.environ.get("TELEGRAM_CHAT_IDS"):
        cfg["telegram"]["chat_ids"] = [c.strip() for c in os.environ["TELEGRAM_CHAT_IDS"].split(",") if c.strip()]
    cfg["telegram"]["chat_ids"] = [str(c) for c in cfg["telegram"]["chat_ids"]]
    cfg["ebay"]["_deep_scan_hours"] = cfg["general"]["deep_scan_hours"]
    return cfg
