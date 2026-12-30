import pytest

from sniper.matcher import IT_CARD, JP_CARD, POSSIBLE, STRONG, classify


def tiers(title, desc="", italian_context=False):
    return {m.card: m.tier for m in classify(title, desc, italian_context)}


# ------------------------------------------------------------------ Giapponese NO RARITY
@pytest.mark.parametrize("title", [
    "Charizard No Rarity Symbol Japanese Base Set 1996 Holo PSA 7",
    "1996 POKEMON BASE SET JAPANESE NO RARITY SYMBOL #6 CHARIZARD-HOLO PSA 1 MK",
    "Charizard giapponese senza simbolo rarità set base 1996",
    "リザードン 初版 マークなし 旧裏",
    "Dracaufeu japonais sans symbole de rareté 1996",
    "Glurak japanisch ohne Seltenheitssymbol Base Set",
    "Base Set Charizard No Rarity Symbol 1ED Pokemon Card Japanese 1996 MP",
    "Charizard JP norarity holo",
    "Charizard giapponese no rarity - originale, non è un falso",
    "Charizard no rarity japanese 100% original no fake",
    "Charizard Japanese first print 1996 holo",
])
def test_jp_strong(title):
    assert tiers(title).get(JP_CARD) == STRONG, title


@pytest.mark.parametrize("title", [
    "Charizard giapponese set base 1996 holo",
    "Pokemon Japanese Base Set Charizard Holo No.006 Played",
    "Charizard Japanese 1st edition holo vintage",
    "リザードン LV.76 旧裏 ホロ",
])
def test_jp_possible(title):
    assert tiers(title).get(JP_CARD) == POSSIBLE, title


@pytest.mark.parametrize("title", [
    "Charizard VMAX Japanese 1st edition",
    "Charizard Japanese Base Set with rarity symbol 1996",
    "Japanese Charizard CP6 20th anniversary 1st edition 011/087",
    "Charizard ex 151 Japanese SAR",
    "Japanese Charizard Pokemon Card Classic CLL",
    "Japanese Charizard 25th Anniversary Promo",
    "Fake Charizard no rarity japanese proxy",
    "Charizard giapponese peluche",
    "Dark Charizard Japanese Rocket no rarity",
    "Charizard giapponese con simbolo di rarità 1996",
    "Charizard Japanese",                       # troppo generico
    "Charizard Base Set Unlimited 4/102 English",
])
def test_jp_none(title):
    assert JP_CARD not in tiers(title), title


# ------------------------------------------------------------------ Italiano PRIMA EDIZIONE
@pytest.mark.parametrize("title", [
    "Charizard prima edizione italiano set base 4/102",
    "Charizard 1a edizione ITA holo",
    "Charizard 1ª edizione ita",
    "Charizard 1° edizione ita PSA 8",
    "CHARIZARD 1ST EDITION ITALIAN BASE SET 4/102 HOLO",
    "Charizard edizione 1 italiana",
    "Charizard ita senza graffi prima edizione",
    "Charizard set base 1 ed. ita",
])
def test_it_strong(title):
    assert tiers(title).get(IT_CARD) == STRONG, title


def test_it_strong_italian_context_without_language():
    res = classify("Charizard prima edizione set base", italian_context=True)
    assert res and res[0].card == IT_CARD and res[0].tier == STRONG
    assert any("lingua NON indicata" in w for w in res[0].warnings)


@pytest.mark.parametrize("title", [
    "Charizard ita set base 4/102 holo",
    "Charizard 1st edition base set 4/102",         # lingua non indicata, contesto estero
    "Charizard prima edizione ita/eng",
    "Charizard prima edizione ita unlimited?",      # contraddittorio
])
def test_it_possible(title):
    assert tiers(title).get(IT_CARD) == POSSIBLE, title


@pytest.mark.parametrize("title", [
    "Charizard set base ita unlimited",
    "Charizard ita non prima edizione",
    "Charizard ita non è la prima edizione",
    "Charizard 1st edition shadowless english",
    "Charizard Oscuro prima edizione Team Rocket ita",
    "Charizard di Blaine prima edizione Gym Challenge ita",
    "Charizard ita XY Evoluzioni 11/108",
    "Peluche Charizard",
    "Charizard prima edizione italiano carta in metallo",
    "Charizard prima edizione inglese",
    "Charizard Celebrations 25th ita",
    "Charizard set base 2 ita",
])
def test_it_none(title):
    assert IT_CARD not in tiers(title), title


# ------------------------------------------------------------------ casi misti / descrizione
def test_description_only_signals():
    assert tiers("Carta Pokemon rara", "Charizard set base prima edizione italiano 4/102").get(IT_CARD) == STRONG


def test_description_mentions_other_cards_is_not_excluded():
    assert tiers("Charizard prima edizione ita", "ho anche carte VMAX e GX in vendita").get(IT_CARD) == STRONG


def test_description_fake_excludes():
    assert tiers("Charizard prima edizione ita", "replica di alta qualità") == {}


def test_lot_with_both_cards():
    res = {m.card: m for m in classify("Lotto Charizard prima edizione ita + Charizard giapponese no rarity")}
    assert res[JP_CARD].tier == STRONG
    assert res[IT_CARD].tier == POSSIBLE
    assert any("LOTTO" in w for w in res[JP_CARD].warnings)


def test_graded_detected():
    res = classify("Charizard 1st edition ita PSA 9")
    assert res[0].graded == "PSA 9"


def test_unrelated():
    assert classify("Blastoise prima edizione ita") == []
    assert classify("Vestito da sposa") == []


def test_french_first_edition_is_not_italian():
    assert IT_CARD not in tiers("Dracaufeu 1ère édition set de base", italian_context=False)
    assert IT_CARD not in tiers("Dracaufeu édition 1 wizards", italian_context=True)
