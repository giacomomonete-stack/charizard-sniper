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


def test_title_must_name_charizard():
    from sniper.matcher import title_has_name
    for t in ("Charizard 4/102", "Dracaufeu set de base", "Glurak Basis", "リザードン 旧裏", "喷火龙", "리자몽"):
        assert title_has_name(t), t
    assert not title_has_name("carte pokemon vecchie")
    assert not title_has_name("ポケモンカード まとめ")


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
    assert res["verdict"] == "rejected" and res["crop"] is None
    assert (REFS / "stamp_it.png").exists()


def test_medals():
    from sniper.medals import classify_medals, diameters_mm

    def cards(title, desc=""):
        return [m.card for m in classify_medals(title, desc)]

    assert cards("Medaglia Gioacchino Napoleone Re delle Due Sicilie") == ["med_murat"]
    assert cards("Médaille Joachim Napoléon Murat") == ["med_murat"]
    assert cards("Medaglia PIVS IX Pont Max", "argento, diametro mm 72") == ["med_pio"]
    assert cards("Medaglia Pio IX diam. 7,3 cm") == ["med_pio"]
    assert cards("Medaglia Pio IX 45 mm") == [] and cards("Medaglia Pio IX") == []
    assert cards("Medaglia ottagonale Napoli 1840 ferrovia") == ["med_ottagonale"]
    assert cards("Medaglia Croce Rossa Italiana 1915 argento") == ["med_cri"]
    assert cards("Medaglia Croce Rossa Italiana oro 1918") == ["med_cri"]
    assert cards("Medaglia Croce Rossa bronzo") == []
    assert cards("Medaglia Ferdinando II di Borbone") == ["med_ferdinando"]
    assert cards("Libro medaglie Murat") == [] and cards("5 lire Ferdinando II") == []
    assert diameters_mm("Ø 80") == [80]


def test_medal_reads_description_and_respects_cap(tmp_path):
    from tests.test_engine import L, FakeSource, make_engine
    eng, _, tg = make_engine(tmp_path, max_alerts_per_run=1)
    src = FakeSource(enrich_text="Diametro 75 mm")
    eng.process(src, [L("1", "Medaglia Pio IX"), L("2", "Medaglia Murat")], "live")
    assert len(tg.sent) == 1 and "PIO IX" in tg.sent[0]["text"]


def test_medal_photo_is_mandatory(tmp_path):
    import cv2
    import numpy as np

    from sniper.models import Listing
    from sniper.photo import PhotoChecker
    from sniper.store import Store
    blank = cv2.imencode(".jpg", np.full((600, 600, 3), 128, np.uint8))[1].tobytes()
    st = Store(str(tmp_path / "m.db"))
    pc = PhotoChecker({}, st, fetch=lambda url: blank)
    assert pc.check(Listing("s", "1", "t", "u", image_urls=["x"]), "med_pio")["verdict"] == "rejected"
    none = PhotoChecker({}, st, fetch=lambda url: None)
    assert none.check(Listing("s", "2", "t", "u", image_urls=["x"]), "med_pio")["verdict"] == "nophoto"


def test_rejected_medal_is_not_sent(tmp_path):
    from tests.test_engine import L, FakeSource, FakeVision, make_engine
    vis = FakeVision("rejected")
    vis.local = True
    eng, _, tg = make_engine(tmp_path, vision=vis)
    eng.process(FakeSource(), [L("1", "Medaglia Murat")], "live")
    assert tg.sent == []


def test_samples_send_one_per_category_without_recording(tmp_path):
    from sniper.config import DEFAULTS
    from sniper.samples import run_samples
    from tests.test_engine import L, FakeSource, FakeTelegram, FakeVision
    vis = FakeVision("confirmed")
    vis.local = True
    tg = FakeTelegram()
    src = FakeSource(deep_items=[L("1", "Medaglia Murat"), L("2", "Medaglia Murat bis")])
    run_samples(DEFAULTS, [src], tg, lambda store: vis)
    texts = [m["text"] for m in tg.sent]
    assert sum("SUPERA I CONTROLLI" in t for t in texts) == 1
    assert "Riepilogo" in texts[-1]


def test_star_detected_only_when_drawn():
    import numpy as np
    from sniper.photo import H, K, W, STAR_MIN, star_score, star_shape
    card = np.full((H * K, W * K, 3), 190, np.uint8)
    card[1650:1660, 100:1150] = 20
    assert star_score(card) < STAR_MIN
    s = star_shape(14)
    card[1690:1690 + s.shape[0], 1150:1150 + s.shape[1]] = s[..., None]
    assert star_score(card) >= STAR_MIN
