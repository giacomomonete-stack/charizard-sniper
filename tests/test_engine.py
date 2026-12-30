import copy
import threading

from sniper.config import DEFAULTS, load_config
from sniper.engine import Engine, format_alert
from sniper.matcher import IT_CARD, JP_CARD, classify
from sniper.models import Listing
from sniper.runner import SourceRunner
from sniper.store import Store
from sniper.vision import VisionChecker, verdict_from
from tests.fakes import FakeResponse, FakeSession, FakeTelegram


def make_engine(tmp_path, vision=None, **general):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["general"].update(general)
    store = Store(str(tmp_path / "t.db"))
    tg = FakeTelegram()
    return Engine(cfg, store, tg, vision), store, tg


class FakeSource:
    name = "fake"
    label = "Fake"
    poll_seconds = 1

    def __init__(self, deep_items=(), live_items=(), enrich_text=""):
        self.deep_items, self.live_items, self.enrich_text = list(deep_items), list(live_items), enrich_text
        self.enriched = 0

    def deep(self):
        return self.deep_items

    def live(self):
        return self.live_items

    def enrich(self, l):
        self.enriched += 1
        return self.enrich_text


def L(item_id, title, price=100.0, country="", desc="", **kw):
    return Listing("fake", item_id, title, f"https://x/{item_id}", desc, price, "EUR",
                   ["https://img/1.jpg"], country=country, **kw)


def test_strong_alert_once_then_price_drop(tmp_path):
    eng, store, tg = make_engine(tmp_path)
    src = FakeSource()
    l = L("1", "Charizard No Rarity Japanese 1996", 500)
    assert eng.process(src, [l], "live") == 1
    assert "NO RARITY" in tg.sent[0]["text"] and tg.sent[0]["button"][1] == "https://x/1"
    assert eng.process(src, [l], "live") == 0 and len(tg.sent) == 1        # nessun doppione
    eng.process(src, [L("1", "Charizard No Rarity Japanese 1996", 450)], "live")
    assert "RIBASSO" in tg.sent[-1]["text"] and "€500,00" in tg.sent[-1]["text"]
    eng.process(src, [L("1", "Charizard No Rarity Japanese 1996", 445)], "live")   # -1%: niente
    assert len(tg.sent) == 2


def test_possible_jp_notified_by_default_it_not(tmp_path):
    eng, _, tg = make_engine(tmp_path)
    src = FakeSource()
    eng.process(src, [L("2", "Charizard giapponese set base 1996")], "live")
    eng.process(src, [L("3", "Charizard ita set base 4/102")], "live")
    assert len(tg.sent) == 1 and "POSSIBILE" in tg.sent[0]["text"]
    assert src.enriched == 2   # ha provato a leggere la descrizione completa


def test_enrich_upgrades_to_strong(tmp_path):
    eng, store, tg = make_engine(tmp_path)
    src = FakeSource(enrich_text="Carta con timbro prima edizione")
    eng.process(src, [L("4", "Charizard ita set base 4/102")], "live")
    assert len(tg.sent) == 1 and "match forte" in tg.sent[0]["text"]
    assert store.get_extra_text("fake", "4") == "Carta con timbro prima edizione"
    eng.process(src, [L("4", "Charizard ita set base 4/102")], "live")
    assert src.enriched == 1   # la descrizione si legge una volta sola


def test_initial_silent_option(tmp_path):
    eng, store, tg = make_engine(tmp_path, notify_existing_on_first_run=False)
    eng.process(FakeSource(), [L("5", "Charizard prima edizione ita")], "initial")
    assert tg.sent == [] and store.get_alert("fake", "5", IT_CARD)["silent"] == 1


def test_max_price(tmp_path):
    eng, _, tg = make_engine(tmp_path, max_price_eur=1000)
    eng.process(FakeSource(), [L("6", "Charizard prima edizione ita", 5000)], "live")
    eng.process(FakeSource(), [L("7", "Charizard prima edizione ita", 900)], "live")
    assert len(tg.sent) == 1 and "x/7" in tg.sent[0]["button"][1]


def test_card_disabled(tmp_path):
    eng, _, tg = make_engine(tmp_path)
    eng.cards[JP_CARD]["enabled"] = False
    eng.process(FakeSource(), [L("8", "Charizard No Rarity Japanese")], "live")
    assert tg.sent == []


class FakeVision:
    mode = "possible"

    def __init__(self, verdict):
        self.verdict = verdict
        self.calls = 0

    def check(self, l, card):
        self.calls += 1
        return {"verdict": self.verdict, "confidence": 0.9, "note": "test"}


def test_vision_confirms_possible_it(tmp_path):
    vis = FakeVision("confirmed")
    eng, _, tg = make_engine(tmp_path, vision=vis)
    eng.process(FakeSource(), [L("9", "Charizard ita set base 4/102")], "live")
    assert len(tg.sent) == 1 and "✅🔥" in tg.sent[0]["text"] and "conferma" in tg.sent[0]["text"]


def test_vision_rejects_possible_jp(tmp_path):
    vis = FakeVision("rejected")
    eng, _, tg = make_engine(tmp_path, vision=vis)
    eng.process(FakeSource(), [L("10", "Charizard giapponese set base 1996")], "live")
    assert tg.sent == []


def test_vision_clear_rejection_blocks_strong(tmp_path):
    eng, _, tg = make_engine(tmp_path, vision=FakeVision("rejected"))
    eng.process(FakeSource(), [L("11", "Charizard No Rarity Japanese")], "live")
    assert tg.sent == []


def test_vision_unsure_still_sends_strong(tmp_path):
    eng, _, tg = make_engine(tmp_path, vision=FakeVision("unsure"))
    eng.process(FakeSource(), [L("12", "Charizard No Rarity Japanese")], "live")
    assert len(tg.sent) == 1


def test_caption_fits_telegram_limit():
    l = Listing("ebay", "x", "Charizard No Rarity Japanese " + "A" * 400, "https://u", price=3200, currency="USD",
                location="Tokyo, JP", seller="s" * 40,
                extra={"marketplace": "EBAY_US", "buying_options": ["AUCTION", "BEST_OFFER"], "bids": 3,
                       "end_date": "2026-11-30T18:00:00.000Z"})
    m = classify(l.title)[0]
    m.warnings += ["sembra un LOTTO: verifica che contenga la carta giusta"]
    txt = format_alert(l, m, {"verdict": "unsure", "confidence": 0.5, "note": "n" * 160}, "live")
    assert len(txt) < 1024 and "≈ €" in txt and "ASTA" in txt


def test_runner_initial_then_live(tmp_path):
    eng, store, tg = make_engine(tmp_path)
    src = FakeSource(deep_items=[L("20", "Charizard prima edizione ita")],
                     live_items=[L("21", "Charizard No Rarity Japanese")])
    r = SourceRunner(src, eng, store, tg, eng.general, threading.Event())
    r.run_once()
    texts = [m["text"] for m in tg.sent]
    assert "Già online" in texts[0] and "scansione iniziale completata" in texts[1] and "NUOVO" in texts[2]
    assert store.meta_get("initialized:fake") == "1"
    r.run_once()   # niente da rifare, nessun doppione
    assert len(tg.sent) == 3


def test_runner_failure_alert(tmp_path):
    eng, store, tg = make_engine(tmp_path, failure_alert_after=2)

    class Broken(FakeSource):
        def live(self):
            raise RuntimeError("HTTP 403")

    r = SourceRunner(Broken(), eng, store, tg, eng.general, threading.Event())
    for _ in range(3):
        try:
            r.run_once()
            r._health(True, None)
        except Exception as e:
            r._health(False, e)
    alerts = [m for m in tg.sent if "errori di fila" in m["text"]]
    assert len(alerts) == 1
    r._health(True, None)
    assert "di nuovo operativo" in tg.sent[-1]["text"]


# ---------------------------------------------------------------- vision (senza rete)
def test_verdict_mapping():
    assert verdict_from(JP_CARD, {"rarity_symbol": "absent", "confidence": 0.8})["verdict"] == "confirmed"
    assert verdict_from(JP_CARD, {"rarity_symbol": "present", "confidence": 0.8})["verdict"] == "rejected"
    assert verdict_from(JP_CARD, {"rarity_symbol": "not_visible", "confidence": 0.9})["verdict"] == "unsure"
    assert verdict_from(IT_CARD, {"first_edition_stamp": "present", "language": "it", "confidence": 0.9})["verdict"] == "confirmed"
    assert verdict_from(IT_CARD, {"first_edition_stamp": "present", "language": "en", "confidence": 0.9})["verdict"] == "rejected"
    assert verdict_from(IT_CARD, {"first_edition_stamp": "absent", "confidence": 0.7})["verdict"] == "rejected"
    assert verdict_from(IT_CARD, {"looks_fake": True, "confidence": 0.8})["verdict"] == "rejected"


def test_vision_checker_request(tmp_path, monkeypatch):
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (2000, 1000), "orange").save(buf, "PNG")
    monkeypatch.setattr("sniper.vision.fetch_image", lambda url: buf.getvalue())
    sess = FakeSession([("POST", "api.anthropic.com", FakeResponse(json={"content": [
        {"type": "text", "text": 'Ecco: {"is_target_card": true, "rarity_symbol": "absent", "confidence": 0.85, "note": "nessuna stella", "zone_image": 1, "zone_box": [700, 900, 980, 990], "zone_correct": true, "mark": "absent"}'}]}))])
    store = Store(str(tmp_path / "v.db"))
    vc = VisionChecker({"anthropic_api_key": "k", "model": "claude-sonnet-5-5"}, store, session=sess)
    l = L("30", "Charizard giapponese 1996")
    res = vc.check(l, JP_CARD)
    assert res["verdict"] == "confirmed"
    _, _, kw = sess.calls[0]
    body = kw["json"]
    img = body["messages"][0]["content"][0]
    assert img["type"] == "image" and img["source"]["media_type"] == "image/jpeg"
    assert kw["headers"]["anthropic-version"] == "2023-06-01"
    assert vc.check(l, JP_CARD) == res and len(sess.calls) == 2     # 2 passaggi, poi cache


def test_load_config_defaults_and_env(tmp_path, monkeypatch):
    p = tmp_path / "c.toml"
    p.write_text('[telegram]\nchat_ids = [12345]\n[cards.it_first_edition]\nnotify_possible = true\n')
    monkeypatch.setenv("EBAY_CLIENT_ID", "abc")
    cfg = load_config(str(p))
    assert cfg["telegram"]["chat_ids"] == ["12345"]
    assert cfg["cards"]["it_first_edition"]["notify_possible"] is True
    assert cfg["cards"]["jp_no_rarity"]["notify_possible"] is True
    assert cfg["ebay"]["client_id"] == "abc" and cfg["ebay"]["marketplaces"]


def test_partial_errors_alert(tmp_path):
    eng, store, tg = make_engine(tmp_path, failure_alert_after=2)
    src = FakeSource(live_items=[])
    src.partial_errors = ["Vinted www.vinted.de: HTTP 403"]
    store.meta_set("initialized:fake", "1")
    store.meta_set("last_deep:fake", 9e12)
    r = SourceRunner(src, eng, store, tg, eng.general, threading.Event())
    for _ in range(3):
        r.run_once()
        r._health(True, None)
    assert sum("alcuni siti non rispondono" in m["text"] for m in tg.sent) == 1
    src.partial_errors = []
    r._health(True, None)
    assert "di nuovo raggiungibili" in tg.sent[-1]["text"]


def test_telegram_fallbacks():
    from sniper.notifier import Telegram
    tg = Telegram("T", ["1"])
    calls = []

    def post(url, data=None, files=None, timeout=None):
        calls.append((url.rsplit("/", 1)[-1], data, files))
        ok = url.endswith("sendMessage") and "reply_markup" not in {k for k, v in (data or {}).items() if v}
        return FakeResponse(json={"ok": ok, "description": "BUTTON_URL_INVALID" if not ok else ""})

    tg.session.post = post
    tg.image_fetcher = lambda url: b"\xff\xd8\xff fake"
    assert tg.send("ciao", photo_url="https://img/x.jpg", button=("Apri", "bad-url"))
    methods = [c[0] for c in calls]
    assert methods == ["sendPhoto", "sendPhoto", "sendMessage", "sendMessage"]
    assert "bad-url" in calls[-1][1]["text"]


def test_name_only_in_description_is_ignored(tmp_path):
    eng, _, tg = make_engine(tmp_path)
    eng.process(FakeSource(), [L("90", "carta rara 1996", desc="Charizard giapponese no rarity")], "live")
    assert tg.sent == []
