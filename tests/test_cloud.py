"""Modalità cloud: esecuzioni brevi ripetute (--once) che condividono lo stesso database."""
import copy
import datetime as dt
import sys
import threading

import pytest

import main as main_mod
from sniper.config import DEFAULTS
from sniper.engine import Engine
from sniper.runner import SourceRunner, maybe_report_once, persist_stats
from sniper.store import Store
from tests.fakes import FakeTelegram
from tests.test_engine import L, FakeSource


def test_health_persists_between_runs(tmp_path):
    store = Store(str(tmp_path / "s.db"))
    tg = FakeTelegram()
    cfg = copy.deepcopy(DEFAULTS)

    class Broken(FakeSource):
        name = "vinted"
        label = "Vinted"

        def live(self):
            raise RuntimeError("HTTP 403")

    store.meta_set("initialized:vinted", "1")
    store.meta_set("last_deep:vinted", 9e12)
    for _ in range(6):   # 6 esecuzioni separate, ognuna con un runner nuovo
        eng = Engine(cfg, store, tg)
        SourceRunner(Broken(), eng, store, tg, cfg["general"], threading.Event()).run_checked()
    assert sum("errori di fila" in m["text"] for m in tg.sent) == 1

    class Fixed(Broken):
        def live(self):
            return []

    SourceRunner(Fixed(), Engine(cfg, store, tg), store, tg, cfg["general"], threading.Event()).run_checked()
    assert "di nuovo operativo" in tg.sent[-1]["text"]


class StubTelegram(FakeTelegram):
    instances = []

    def __init__(self, token, chat_ids, dry_run=False, image_fetcher=None, require_chats=True):
        super().__init__()
        if not token and not dry_run:
            raise ValueError("manca token")
        self.chat_ids = list(chat_ids)
        StubTelegram.instances.append(self)

    def discover_chats(self):
        return [("987654", "Giacomo")]


def run_main(monkeypatch, tmp_path, sources, extra_args=()):
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text(f'[general]\ndb_path = "{tmp_path}/state/s.db"\nlog_file = ""\nlog_level = "WARNING"\n'
                        '[telegram]\nbot_token = "T"\n')
    monkeypatch.setattr(main_mod, "Telegram", StubTelegram)
    monkeypatch.setattr(main_mod, "build_sources", lambda cfg: sources)
    monkeypatch.setattr(sys, "argv", ["main.py", "--config", str(cfg_file), "--once", *extra_args])
    return main_mod.main()


def test_once_mode_multiple_runs(monkeypatch, tmp_path):
    StubTelegram.instances = []
    src = FakeSource(deep_items=[L("1", "Charizard prima edizione ita")],
                     live_items=[L("2", "Charizard No Rarity Japanese")])
    src.describe = lambda: "Fake ogni 1s"
    assert run_main(monkeypatch, tmp_path, [src]) == 0
    first = [m["text"] for m in StubTelegram.instances[-1].sent]
    assert "collegato" in first[0] and "987654" in first[0]          # chat scoperta in automatico
    assert "Charizard Sniper attivo" in first[1]                     # benvenuto
    assert "eBay non attivo" in first[1]
    assert any("Già online" in t for t in first) and any("NUOVO" in t for t in first)

    src.live_items.append(L("3", "Charizard 1a edizione ita"))
    assert run_main(monkeypatch, tmp_path, [src]) == 0
    second = [m["text"] for m in StubTelegram.instances[-1].sent]
    assert StubTelegram.instances[-1].chat_ids == ["987654"]          # chat ricordata
    alerts = [t for t in second if "PRIMA EDIZIONE" in t or "NO RARITY" in t]
    assert len(alerts) == 1 and "1a edizione" in alerts[0]           # solo il nuovo, nessun doppione
    assert not any("attivo" in t for t in second)                    # benvenuto una volta sola


def test_once_mode_missing_token(monkeypatch, tmp_path):
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text(f'[general]\ndb_path = "{tmp_path}/s.db"\nlog_file = ""\n')
    monkeypatch.setattr(sys, "argv", ["main.py", "--config", str(cfg_file), "--once"])
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert main_mod.main() == 1


def test_no_chat_found_fails(monkeypatch, tmp_path):
    class NoChat(StubTelegram):
        def discover_chats(self):
            return []

    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text(f'[general]\ndb_path = "{tmp_path}/s.db"\nlog_file = ""\n[telegram]\nbot_token = "T"\n')
    monkeypatch.setattr(main_mod, "Telegram", NoChat)
    monkeypatch.setattr(sys, "argv", ["main.py", "--config", str(cfg_file), "--once"])
    assert main_mod.main() == 1


def test_daily_report_once(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "r.db"))
    tg = FakeTelegram()
    cfg = copy.deepcopy(DEFAULTS)
    for _ in range(3):
        eng = Engine(cfg, store, tg)
        eng.stats.add("ebay", cycles=1, listings=200, alerts=1)
        persist_stats(store, eng.stats, ebay_calls=4)
    hour_now = dt.datetime.now().hour
    assert maybe_report_once(store, tg, hour_now, 4500)
    txt = tg.sent[-1]["text"]
    assert "3 controlli ok" in txt and "600 annunci letti" in txt and "12/4500" in txt
    assert not maybe_report_once(store, tg, hour_now, 4500)        # una volta al giorno


def test_workflow_and_cloud_config():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load(open(".github/workflows/sniper.yml"))
    triggers = wf.get("on") or wf.get(True)
    assert triggers["schedule"][0]["cron"] == "*/5 * * * *"
    steps = wf["jobs"]["scan"]["steps"]
    assert any("--once" in (s.get("run") or "") for s in steps)
    from sniper.config import load_config
    cfg = load_config("config.cloud.toml")
    assert cfg["general"]["db_path"].startswith("state/") and cfg["vision"]["enabled"] == "auto"
    assert not cfg["telegram"]["bot_token"]                             # nessuna chiave nel repo pubblico


def test_vinted_photos_skip_avatar():
    from sniper.sources.vinted import extract_vinted_photos
    base = "https://images1.vinted.net/t/"
    page = (f'"{base}A/f800/1.webp?s=x\\u0026v=1" "{base}A/310x430/1.webp?s=y" '
            f'"{base}AV/f800/2.webp?s=z" "{base}AV/310x310/2.webp?s=w"')
    assert extract_vinted_photos(page) == [f"{base}A/f800/1.webp?s=x&v=1"]


def test_zoom_decides_the_mark(tmp_path, monkeypatch):
    import io

    from PIL import Image

    from sniper.matcher import JP_CARD
    from sniper.models import Listing
    from sniper.store import Store
    from sniper.vision import VisionChecker
    buf = io.BytesIO()
    Image.new("RGB", (800, 1100), "orange").save(buf, "PNG")
    monkeypatch.setattr("sniper.vision.fetch_image", lambda url: buf.getvalue())
    for mark, expected in (("absent", "confirmed"), ("present", "rejected"), ("not_visible", "unsure")):
        vc = VisionChecker({"anthropic_api_key": "k"}, Store(str(tmp_path / f"{mark}.db")))
        answers = iter([{"rarity_symbol": "absent", "confidence": 0.9, "zone_image": 1, "zone_box": [700, 900, 980, 990]},
                        {"zone_correct": True, "mark": mark, "confidence": 0.9}])
        vc._ask = lambda blocks, prompt: next(answers)
        assert vc.check(Listing("s", "1", "t", "u", image_urls=["x"]), JP_CARD)["verdict"] == expected


def test_hidden_charizard_filter():
    from sniper.matcher import may_be_hidden_charizard
    assert may_be_hidden_charizard("carte pokemon vecchie")
    assert not may_be_hidden_charizard("carta pokemon charizard vmax")
    assert not may_be_hidden_charizard("bicicletta usata")


def test_local_checker_reads_stamp_and_corner(tmp_path):
    import cv2
    import numpy as np

    from sniper.matcher import IT_CARD
    from sniper.models import Listing
    from sniper.photo import REFS, PhotoChecker
    from sniper.store import Store
    blank = cv2.imencode(".jpg", np.full((600, 400, 3), 128, np.uint8))[1].tobytes()
    pc = PhotoChecker({}, Store(str(tmp_path / "p.db")), fetch=lambda url: blank)
    res = pc.check(Listing("s", "1", "t", "u", image_urls=["x"]), IT_CARD)
    assert res["verdict"] == "unsure" and res["crop"] is None
    assert pc.discover(Listing("s", "2", "carte pokemon", "u", image_urls=["x"])) is None
    assert (REFS / "stamp_it.png").exists()
