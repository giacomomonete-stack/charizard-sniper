import json

import pytest

from sniper.sources import BlockedError, EbaySource, SubitoSource, VintedSource
from sniper.sources.subito import ads_from_html, parse_ad
from sniper.sources.vinted import extract_vinted_description
from tests.fakes import FakeResponse, FakeSession

# ---------------------------------------------------------------- eBay
EBAY_ITEMS = {
    "total": 2,
    "itemSummaries": [
        {"itemId": "v1|111|0", "title": "Charizard No Rarity Japanese Base Set 1996 PSA 6",
         "price": {"value": "3200.00", "currency": "USD"}, "itemWebUrl": "https://www.ebay.com/itm/111",
         "image": {"imageUrl": "https://i.ebayimg.com/images/g/abc/s-l225.jpg"},
         "additionalImages": [{"imageUrl": "https://i.ebayimg.com/images/g/def/s-l500.jpg"}],
         "itemLocation": {"country": "JP", "city": "Tokyo"}, "seller": {"username": "jpseller"},
         "buyingOptions": ["FIXED_PRICE", "BEST_OFFER"], "itemCreationDate": "2026-11-24T09:00:00.000Z"},
        {"itemId": "v1|222|0", "title": "Charizard 1a edizione ITA set base",
         "currentBidPrice": {"value": "850.00", "currency": "EUR"}, "itemWebUrl": "https://www.ebay.it/itm/222",
         "itemLocation": {"country": "IT"}, "buyingOptions": ["AUCTION"], "bidCount": 7,
         "itemEndDate": "2026-11-28T20:00:00.000Z"},
    ],
}


def ebay(cfg_extra=None, routes=None):
    cfg = {"client_id": "id", "client_secret": "sec", "marketplaces": ["EBAY_IT"], "poll_seconds": 90}
    cfg.update(cfg_extra or {})
    sess = FakeSession(routes or [
        ("POST", "oauth2/token", FakeResponse(json={"access_token": "T", "expires_in": 7200})),
        ("GET", "item_summary/search", FakeResponse(json=EBAY_ITEMS)),
    ])
    return EbaySource(cfg, session=sess), sess


def test_ebay_parse():
    src, sess = ebay()
    items = {l.item_id: l for l in src.live()}
    a = items["v1|111|0"]
    assert a.price == 3200.0 and a.currency == "USD" and a.country == "JP"
    assert a.image_urls[0].endswith("s-l1600.jpg") and a.image_urls[1].endswith("s-l1600.jpg")
    assert a.seller == "jpseller"
    b = items["v1|222|0"]
    assert b.price == 850.0 and b.extra["bids"] == 7 and "AUCTION" in b.extra["buying_options"]
    _, url, kw = [c for c in sess.calls if "search" in c[1]][0]
    assert kw["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_IT"
    assert kw["params"]["sort"] == "newlyListed" and kw["params"]["filter"] == "deliveryCountry:IT"


def test_ebay_filter_rejected_then_retry():
    responses = [FakeResponse(400, text="bad filter"), FakeResponse(json=EBAY_ITEMS)]
    src, sess = ebay(routes=[
        ("POST", "oauth2/token", FakeResponse(json={"access_token": "T", "expires_in": 7200})),
        ("GET", "item_summary/search", responses),
    ])
    assert len(src.live()) == 2 and src._no_filter


def test_ebay_wrong_category_fallback():
    responses = [FakeResponse(json={"total": 0}), FakeResponse(json=EBAY_ITEMS)]
    src, _ = ebay(routes=[
        ("POST", "oauth2/token", FakeResponse(json={"access_token": "T", "expires_in": 7200})),
        ("GET", "item_summary/search", responses),
    ])
    assert len(src.live()) == 2 and "EBAY_IT" in src._no_category


def test_ebay_budget_interval():
    src, _ = ebay({"marketplaces": ["EBAY_IT", "EBAY_US", "EBAY_DE"], "poll_seconds": 30,
                   "deep_queries": ["a"] * 7, "deep_pages": 2, "daily_call_budget": 4500})
    # 4 chiamate per giro (IT, US, DE + glurak) -> sotto 4500/giorno serve >= ~86 s
    assert src.poll_seconds >= 85


def test_ebay_missing_keys():
    with pytest.raises(ValueError):
        EbaySource({"client_id": ""})


def test_ebay_enrich_aspects():
    src, _ = ebay(routes=[
        ("POST", "oauth2/token", FakeResponse(json={"access_token": "T", "expires_in": 7200})),
        ("GET", "/item/", FakeResponse(json={"description": "<p>Carta <b>originale</b></p>",
                                             "localizedAspects": [{"name": "Features", "value": "No Rarity Symbol"},
                                                                  {"name": "Language", "value": "Japanese"}]})),
    ])
    from sniper.models import Listing
    text = src.enrich(Listing("ebay", "v1|1|0", "x", "u", extra={"marketplace": "EBAY_IT"}))
    assert "No Rarity Symbol" in text and "Carta originale" in text


# ---------------------------------------------------------------- Vinted
VINTED_JSON = {"items": [
    {"id": 555, "title": "Charizard giapponese no rarity", "price": {"amount": "450.0", "currency_code": "EUR"},
     "total_item_price": {"amount": "473.2", "currency_code": "EUR"}, "url": "https://www.vinted.it/items/555-charizard",
     "photo": {"url": "https://images1.vinted.net/t/a/f800/1.jpeg", "full_size_url": "https://images1.vinted.net/a/full.jpeg",
               "high_resolution": {"timestamp": 1764000000}}, "user": {"login": "mario"}},
    {"id": 556, "title": "Charizard ita", "price": "30.0", "currency": "EUR", "photo": {}},
]}


def vinted_factory(routes):
    def factory():
        return FakeSession(routes)
    return factory


def test_vinted_parse():
    src = VintedSource({"domains": ["www.vinted.it"], "pause_between_requests": 0},
                       session_factory=vinted_factory([
                           ("GET", "/api/v2/catalog/items", FakeResponse(json=VINTED_JSON)),
                           ("GET", "vinted.it/", FakeResponse(text="<html>home</html>")),
                       ]))
    items = {l.item_id: l for l in src.live()}
    a = items["555"]
    assert a.price == 450.0 and a.country == "IT" and a.image_urls == ["https://images1.vinted.net/a/full.jpeg"]
    assert a.extra["total_with_fees"] == 473.2 and a.seller == "mario" and a.created_at.startswith("2025")
    b = items["556"]
    assert b.price == 30.0 and b.url == "https://www.vinted.it/items/556"


def test_vinted_401_then_new_session():
    created = []

    def factory():
        n = len(created)
        created.append(n)
        resp = FakeResponse(401) if n == 0 else FakeResponse(json=VINTED_JSON)
        return FakeSession([("GET", "/api/v2/catalog/items", resp), ("GET", "vinted.it/", FakeResponse(text="ok"))])

    src = VintedSource({"domains": ["www.vinted.it"], "pause_between_requests": 0}, session_factory=factory)
    assert len(src.live()) == 2 and len(created) == 2


def test_vinted_blocked():
    src = VintedSource({"domains": ["www.vinted.it"], "pause_between_requests": 0},
                       session_factory=vinted_factory([
                           ("GET", "/api/v2/catalog/items", FakeResponse(403)),
                           ("GET", "vinted.it/", FakeResponse(text="ok"))]))
    with pytest.raises(BlockedError):
        src.live()


def test_vinted_local_name_fr():
    src = VintedSource({"domains": ["www.vinted.fr"]}, session_factory=None)
    assert src._queries_live("www.vinted.fr") == ["charizard", "dracaufeu"]


def test_vinted_description_extract():
    page = '<meta name="description" content="Carta giapponese &amp; no rarity">' \
           '<script>{"description":"Charizard senza simbolo di rarit\\u00e0, ottime condizioni"}</script>'
    d = extract_vinted_description(page)
    assert "senza simbolo di rarità" in d and "Carta giapponese & no rarity" in d


# ---------------------------------------------------------------- Subito
SUBITO_AD = {
    "urn": "id:ad:608241847:list:609041251",
    "subject": "Charizard prima edizione set base",
    "body": "Carta in italiano, ottime condizioni",
    "urls": {"default": "https://www.subito.it/collezionismo/charizard-milano-608241847.htm"},
    "features": [{"uri": "/price", "values": [{"key": "1200", "value": "1.200 €"}]}],
    "images": [{"cdn_base_url": "https://images.sbito.it/api/v1/sbt-ads-images-pro/images/aa/aa1"}],
    "geo": {"town": {"value": "Milano"}, "region": {"value": "Lombardia"}},
    "dates": {"display": "2026-11-24 10:12:00"},
    "advertiser": {"name": "Luca"},
}


def test_subito_parse_ad():
    l = parse_ad(SUBITO_AD)
    assert l.item_id == "608241847" and l.price == 1200.0 and l.country == "IT"
    assert l.image_urls[0].endswith("aa1?rule=fullscreen-1x-auto")
    assert l.location == "Milano, Lombardia" and l.seller == "Luca"


def test_subito_api_then_html_fallback():
    next_data = {"props": {"pageProps": {"initialState": {"items": {"originalList": [{"item": SUBITO_AD}]}}}}}
    page = f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script></html>'
    src = SubitoSource({"pause_between_requests": 0}, session_factory=vinted_factory([
        ("GET", "hades.subito.it", FakeResponse(403)),
        ("GET", "annunci-italia", FakeResponse(text=page)),
        ("GET", "www.subito.it/", FakeResponse(text="home")),
    ]))
    items = src.live()
    assert len(items) == 1 and items[0].title == "Charizard prima edizione set base"
    assert src._working_mode == "html"


def test_subito_api_ok():
    src = SubitoSource({"pause_between_requests": 0}, session_factory=vinted_factory([
        ("GET", "hades.subito.it", FakeResponse(json={"ads": [SUBITO_AD]})),
        ("GET", "www.subito.it/", FakeResponse(text="home")),
    ]))
    assert len(src.live()) == 1 and src._working_mode == "api"


def test_subito_html_without_next_data_is_blocked():
    with pytest.raises(BlockedError):
        ads_from_html("<html>captcha</html>")
