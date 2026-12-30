"""Riconoscimento testuale delle due carte cercate.

Carta A  (jp_no_rarity):     Charizard / リザードン, set base giapponese 1996,
                              prima tiratura SENZA simbolo di rarità (in basso a destra).
Carta B  (it_first_edition): Charizard set base ITALIANO 4/102, PRIMA EDIZIONE
                              (timbro rotondo "EDIZIONE 1" sotto l'illustrazione, a sinistra).

Esiti:
  STRONG   = il testo dice esplicitamente ciò che cerchi (es. "no rarity", "prima edizione" + "ita")
  POSSIBLE = è plausibile ma non dichiarato (es. "charizard giapponese 1996" senza "no rarity")

Le esclusioni sui modelli di carta (VMAX, Celebrations, 151, ...) si applicano solo al TITOLO,
perché le descrizioni spesso elencano altre carte ("vendo anche GX, VMAX...").
Le esclusioni "falso/proxy/peluche" si applicano a titolo + descrizione.
Una parola preceduta da negazione ("non è un falso", "no fake") non conta.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

STRONG = "strong"
POSSIBLE = "possible"

JP_CARD = "jp_no_rarity"
IT_CARD = "it_first_edition"

CARD_LABELS = {
    JP_CARD: "Charizard GIAPPONESE 1996 · NO RARITY",
    IT_CARD: "Charizard ITALIANO set base · PRIMA EDIZIONE",
}


# --------------------------------------------------------------------------- utilità

def fold(text: str) -> str:
    """Minuscolo, senza accenti latini, katakana intatti (リザードン resta リザードン)."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    out: list[str] = []
    for ch in unicodedata.normalize("NFD", text):
        if unicodedata.category(ch) == "Mn" and out and ord(out[-1]) < 0x250:
            continue  # toglie accenti solo su lettere latine
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


def _rx(*patterns: str) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


# negazione immediatamente prima della parola (max 2 parole "di riempimento" in mezzo)
_NEGATION_TAIL = re.compile(
    r"(?:\bnon|\bno|\bnot|\bnessun[oa]?|\bmai|\bsenza|\bwithout|\bpas|\bkein\w*|\bnicht|\bnever|"
    r"\bisn'?t|\bnie)\s*[:\-]?\s+"
    r"(?:(?:e|e'|is|it'?s|un|una|uno|la|il|lo|a|an|the|di|de|un'|ein|eine|si\s+tratta\s+di)\s+){0,2}$"
)


def _negated(text: str, start: int) -> bool:
    window = text[max(0, start - 30):start]
    window = re.split(r"[.;!?\n|/]", window)[-1]
    return bool(_NEGATION_TAIL.search(window))


def first_unnegated(rx: re.Pattern, text: str) -> str | None:
    """Ritorna il primo match non negato, oppure None."""
    for m in rx.finditer(text):
        if not _negated(text, m.start()):
            end = m.end()
            while end < len(text) and text[end].isalnum():  # parola intera, es. "no rar" -> "no rarity"
                end += 1
            return text[m.start():end].strip()
    return None


# --------------------------------------------------------------------------- pattern comuni

NAME_RX = _rx(
    r"\bcharizard", r"\bcharizar\b", r"\bcharizad", r"\bcharzard", r"\bcharisard",
    r"\bcharixard", r"\bcharazard", r"\bcarizard", r"\bchrizard",
    r"\bdracaufeu", r"\bglurak", r"\blizardon", r"リザードン",
)

# Falsi e oggetti che non sono la carta (titolo + descrizione, con negazione)
EXCL_PRODUCT_RX = _rx(
    r"\bproxy", r"\bfake\b", r"\bfals[oaie]\b", r"\breplica", r"\bripro(?:duzion|d)",
    r"\breprint", r"\bristampa", r"\bcustom\b", r"\bfan\s*-?\s*art", r"\bfan\s*-?\s*made",
    r"\borica\b", r"\bunofficial", r"\bnon\s+ufficial", r"\bnot\s+official",
    r"\bmetal\s+card", r"\bcarta\s+(?:in\s+)?metallo", r"\bmetallo\b",
    r"\bgold(?:en)?\s+(?:card|metal|plated|foil)", r"\b24\s*k\b", r"\bplaccat",
    r"\bnft\b", r"\bdigital\s+(?:card|code|copy)", r"\bcodice\s+online", r"\bcode\s+card",
    r"\bpeluche", r"\bplush", r"\bfigure\b", r"\bfigurine", r"\bfunko", r"\baction\s+figure",
    r"\bstatu(?:e|a|etta)\b", r"\bposter\b", r"\bsticker", r"\badesiv", r"\btazos?\b",
    r"\bportachiavi", r"\bkeychain", r"\bkey\s*ring", r"\bt-?shirt", r"\bmaglietta", r"\bfelpa\b",
    r"\bhoodie", r"\btazza\b", r"\bmug\b", r"\blego\b", r"\bpuzzle", r"\bcosplay",
    r"\bempty\s+(?:slab|case)", r"\bslab\s+vuot", r"\bsolo\s+(?:lo\s+)?(?:slab|case|custodia|teca)",
    r"\bcase\s+only", r"\bart\s*print", r"\bstampa\s+artistica", r"\bframed\s+art",
    r"\bacrylic", r"\bacrilic", r"\btcg\s+pocket", r"\bpokemon\s+pocket", r"\bspilla\b",
)

# Altre carte Charizard / altri set (solo titolo, con negazione)
EXCL_OTHER_CARDS_RX = _rx(
    r"\bvmax\b", r"\bvstar\b", r"\b(?:charizard|dracaufeu|glurak)\s+v\b",
    r"\b(?:charizard|dracaufeu|glurak)\s+ex\b", r"\bex\s+charizard", r"\bgx\b",
    r"\bmega\s+(?:charizard|dracaufeu|glurak)", r"\bm\s+charizard", r"\bmega\s+evolu",
    r"\bcharizard\s+break\b", r"\btag\s*team", r"\bradiant", r"\bradioso", r"\bradieux",
    r"\bstrahlend", r"\bshining", r"\bluccicante", r"\bgold\s+star", r"\bstella\s+d.?oro",
    r"\bcharizard\s+star\b", r"★", r"\bdelta\s+species", r"δ", r"\bcrystal\s+(?:charizard|type)",
    r"\bcharizard\s+crystal", r"\bcristallo",
    r"\bdark\b", r"\boscuro\b", r"\bdunkles", r"\bobscur",
    r"\bblaine", r"\bpyro\b", r"カツラ", r"\bteam\s+rocket", r"\brocket\b", r"\bgym\b",
    r"\bpalestra", r"\bchallenge\b", r"\bleaders?\b", r"\bneo\b", r"\bvending",
    r"\bcelebration", r"\b25\s*(?:th|°|o)?\s*anniv", r"\bevolutions\b", r"\bevoluzioni\b", r"\bxy\b",
    r"\b151\b", r"\bsv\s*\d", r"\bsv\b", r"\bscarlet", r"\bscarlatt", r"\bobsidian", r"\bossidiana",
    r"\bpaldea", r"\bburning\s+shadows", r"\bombre\s+infuocate", r"\bdarkness\s+ablaze",
    r"\boscurita\s+incandescente", r"\bshining\s+fates", r"\bhidden\s+fates", r"\bdestino\s+(?:splendente|sfuggente|di\s+paldea)",
    r"\bchampion'?s?\s+path", r"\bcammino\s+del\s+campione", r"\bbase\s*set\s*2", r"\bset\s*base\s*2",
    r"\bbase\s+2\b", r"\blegendary\s+collection", r"\bcollezione\s+leggendaria", r"\bultra\s+premium",
    r"\bupc\b", r"\btrainer\s+gallery", r"\btg\s?\d", r"\bfull\s*art", r"\bspecial\s+art",
    r"\bsar\b", r"\bsir\b", r"\bchr\b", r"\bmcdonald", r"\bpokemon\s+go\b", r"\bjumbo", r"\boversize",
    r"\bflash\s*fire", r"\bfuoco\s+infernale", r"\bsteam\s+siege", r"\bplasma\b", r"\bdragon\s+(?:frontiers|vault|majesty)",
    r"\bteam\s+up\b", r"\bcosmic\s+eclipse", r"\bvivid\s+voltage", r"\bbrilliant\s+stars", r"\bcrown\s+zenith",
    r"\bzenit\s+regale", r"\bpaldean\s+fates", r"\bsurging\s+sparks", r"\bprismatic", r"\bterastal",
    r"\bsword\s*(?:&|and)\s*shield", r"\bspada\s+e\s+scudo", r"\bsun\s*(?:&|and)\s*moon", r"\bsole\s+e\s+luna",
    r"\bpromo\b", r"\bpokemon\s+(?:card\s+game\s+)?classic", r"\bclassic\s+collection", r"\bcll\b",
)

GRADED_RX = re.compile(r"\b(psa|bgs|cgc|sgc|ace|gma|pca|ags|tag)\s*(10|[1-9](?:[.,]5)?)\b")
LOT_RX = _rx(r"\blott[oi]\b", r"\blot\b", r"\bbundle\b", r"\bset\s+completo", r"\bcomplete\s+set",
             r"\b\d+\s*carte\b", r"\b\d+\s*cards\b", r"\bcollezione\s+(?:di|completa)")


# --------------------------------------------------------------------------- carta A: giapponese no rarity

JP_LANG_RX = _rx(r"\bjap", r"\bgiappon", r"\bgiapp\b", r"\bjpn?\b", r"日本", r"日版", r"[ァ-ヺ]{2,}")

NO_RARITY_RX = _rx(
    r"\bno[\s\-_]*rar",                                   # no rarity / no-rarity / norarity / no rarita
    r"\bnon[\s\-_]*rarity",
    r"\bwithout\s+(?:a\s+|the\s+|any\s+)?(?:rarity|symbol|star)",
    r"\bsenza\s+(?:il\s+|la\s+|alcun\s+)?(?:simbol|rarit|stell|marchi)",
    r"\bsans\s+(?:le\s+|la\s+)?(?:symbol|rarete|etoile)",
    r"\bohne\s+(?:seltenheit|symbol|rarity|stern)",
    r"\bsin\s+(?:simbolo|rareza)",
    r"\bno\s+(?:rarity\s+)?(?:symbol|simbolo|star|stella|mark)\b",
    r"\bfirst\s+print", r"\b1st\s+print", r"\bprima\s+stampa", r"\bprima\s+tiratura",
    r"\bpremiere\s+impression", r"\bprimera\s+impresion",
    r"初版", r"マーク\s*(?:なし|無し)", r"レアリティ\s*(?:なし|無し)", r"レアマーク\s*(?:なし|無し)",
)

# Indizi "set base 1996" quando manca la dicitura no rarity -> POSSIBLE
JP_ERA_RX = _rx(
    r"\b1996\b", r"\bbase\b", r"\bbasic\b", r"\bset\s+base", r"\bexpansion\s+pack\b", r"拡張パック",
    r"\bno\.?\s*0{0,2}6\b", r"初期", r"旧裏", r"\bold\s*back", r"\blv\.?\s*76\b",
    r"\bfirst\s+ed", r"\b1st\s*\.?\s*ed", r"\b1\s*ed\b", r"\bprima\s+edizione", r"\bvintage\b",
)

# Esclusioni specifiche JP
JP_EXCL_ANY_RX = _rx(
    r"\bwith\s+(?:the\s+)?(?:rarity|star|symbol)", r"\bcon\s+(?:il\s+|la\s+)?(?:simbolo|rarit|stella)",
    r"\bavec\s+(?:le\s+|la\s+)?(?:symbole|rarete|etoile)", r"\bmit\s+(?:seltenheit|symbol|stern)",
    r"\brarity\s+(?:version|ver\.)",
)
JP_EXCL_TITLE_RX = _rx(
    r"\b\d{3}\s*/\s*\d{2,3}\b",                 # numerazione moderna (es. 011/087)
    r"\bcp\s*6\b", r"\b20\s*(?:th|°|o)?\s*anniv", r"\bexpansion\s+pack\s+20", r"\btopsun",
    r"\bbandai", r"\bcarddass", r"\bmeiji", r"\bvs\b", r"\bweb\b", r"\be-?card",
    r"\b4\s*/\s*102\b",                         # numerazione occidentale
)


# --------------------------------------------------------------------------- carta B: italiana prima edizione

IT_LANG_RX = _rx(r"\bita\b", r"\bital(?:ian[oaei]?|ien(?:ne|isch)?|iaans)\b", r"\bin\s+italiano",
                 r"\blingua\s+italiana", r"\bversione\s+italiana")

OTHER_LANG_RX = _rx(
    r"\benglish\b", r"\binglese\b", r"\beng\b", r"\bengl\b", r"\bgerman\b", r"\btedesc", r"\bdeutsch",
    r"\bfrench\b", r"\bfrances", r"\bfrancais", r"\bspanish", r"\bspagnol", r"\bespanol",
    r"\bjap", r"\bgiappon", r"\bjpn?\b", r"\bkorean", r"\bcorean", r"\bchinese", r"\bcinese",
    r"\bportugu", r"\bportoghes", r"\bdutch\b", r"\bolandese", r"\bshadowless", r"リザードン",
    r"\bdracaufeu", r"\bglurak", r"\blizardon",   # nomi francese/tedesco/giapponese = carta non italiana
)

FIRST_ED_RX = _rx(
    r"\bprima\s+ed(?:izione|iz\b|iz\.|\.|\b)",
    r"\b1\s*(?:a|o|°|\^a?)?\s*\.?\s*ed(?:izione|iz\b|iz\.|ition|\.|\b)",   # 1a/1°/1 edizione, 1ed, 1. edition
    r"\b1st\s*\.?\s*ed", r"\bfirst\s+ed",
    r"\bedizione\s+(?:n\.?\s*)?(?:1|uno)\b",
    r"\b1(?:ere|re)\s+ed", r"\bpremiere\s+ed", r"\berste\s+(?:edition|auflage)", r"\b1\.\s*auflage",
    r"\bprimera\s+edicion",
)

IT_NOT_FIRST_RX = _rx(
    r"\bunlimited\b", r"\bsenza\s+(?:il\s+)?timbro", r"\bno\s+stamp", r"\bwithout\s+(?:the\s+)?stamp",
    r"\bseconda\s+edizione", r"\b2\s*(?:a|°|o)?\s*edizione", r"\bnon\s+(?:e\s+)?(?:la\s+|una\s+)?prima\s+ed",
    r"\bnot\s+(?:a\s+)?(?:1st|first)\s+ed",
)

IT_BASE_RX = _rx(
    r"\bset\s+base\b", r"\bbase\s+set\b", r"\bbase\b", r"\b4\s*/\s*102\b", r"\b1999\b", r"\b2000\b",
    r"\bwizards?\b", r"\bwotc\b", r"\bturbofuoco\b", r"\bbrucia\s+energia",
)

IT_EXCL_TITLE_RX = _rx(
    r"\b4\s*/\s*82\b", r"\b21\s*/\s*82\b", r"\b2\s*/\s*132\b",   # Charizard Oscuro / di Blaine
    r"\bjungle\b", r"\bgiungla\b", r"\bfossil", r"\bexpedition\b",
)


# --------------------------------------------------------------------------- classificazione

@dataclass
class Match:
    card: str
    tier: str
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    graded: str = ""

    @property
    def label(self) -> str:
        return CARD_LABELS[self.card]


def _where(rx: re.Pattern, title_f: str) -> str:
    return "titolo" if first_unnegated(rx, title_f) else "descrizione"


def _common_info(title_f: str, full_f: str) -> tuple[list[str], str]:
    warnings = []
    if first_unnegated(LOT_RX, title_f):
        warnings.append("sembra un LOTTO: verifica che contenga la carta giusta")
    g = GRADED_RX.search(full_f)
    graded = f"{g.group(1).upper()} {g.group(2).replace(',', '.')}" if g else ""
    return warnings, graded


def _classify_jp(title_f: str, full_f: str) -> Match | None:
    if not JP_LANG_RX.search(full_f):
        return None
    if first_unnegated(JP_EXCL_TITLE_RX, title_f):
        return None
    if first_unnegated(JP_EXCL_ANY_RX, full_f):
        return None
    strong = first_unnegated(NO_RARITY_RX, full_f)
    if strong:
        return Match(JP_CARD, STRONG, [f'giapponese + "{strong}" ({_where(NO_RARITY_RX, title_f)})'])
    era = first_unnegated(JP_ERA_RX, full_f)
    if era:
        return Match(JP_CARD, POSSIBLE,
                     [f'giapponese + "{era}" ({_where(JP_ERA_RX, title_f)})'],
                     ['"no rarity" NON indicato: controlla la foto (nessuna stella in basso a destra)'])
    return None


def _classify_it(title_f: str, full_f: str, italian_context: bool) -> Match | None:
    if first_unnegated(IT_EXCL_TITLE_RX, title_f):
        return None
    first = first_unnegated(FIRST_ED_RX, full_f)
    not_first = first_unnegated(IT_NOT_FIRST_RX, full_f)
    italian = first_unnegated(IT_LANG_RX, full_f)
    other = first_unnegated(OTHER_LANG_RX, title_f)
    base = first_unnegated(IT_BASE_RX, full_f)

    if first:
        where = _where(FIRST_ED_RX, title_f)
        if not_first:
            return Match(IT_CARD, POSSIBLE, [f'"{first}" ({where})'],
                         [f'contiene anche "{not_first}": testo contraddittorio'])
        if italian and not other:
            return Match(IT_CARD, STRONG, [f'"{first}" ({where}) + "{italian}"'])
        if italian and other:
            return Match(IT_CARD, POSSIBLE, [f'"{first}" ({where}) + "{italian}"'],
                         [f'nel titolo c\'è anche "{other}": lingua da verificare'])
        if other:
            return None  # prima edizione ma in un'altra lingua
        if italian_context:
            return Match(IT_CARD, STRONG, [f'"{first}" ({where})'],
                         ["lingua NON indicata (annuncio dall'Italia): verifica che sia italiana"])
        return Match(IT_CARD, POSSIBLE, [f'"{first}" ({where})'], ["lingua NON indicata"])

    if not_first or other:
        return None
    if italian and base:
        return Match(IT_CARD, POSSIBLE, [f'"{italian}" + "{base}"'],
                     ["edizione NON indicata: cerca il timbro EDIZIONE 1 a sinistra sotto l'illustrazione"])
    return None


def classify(title: str, description: str = "", italian_context: bool = False) -> list[Match]:
    """Ritorna 0, 1 o 2 Match (una per carta)."""
    title_f = fold(title)
    full_f = fold(f"{title}\n{description}")
    if not NAME_RX.search(full_f):
        return []
    if not NAME_RX.search(title_f):
        # nome solo nella descrizione: accettiamo solo titoli generici ("carta pokemon holo", "lotto carte")
        if not re.search(r"pokemon|carta|carte|card|holo|psa|bgs|cgc|lott[oi]|\blot\b", title_f):
            return []
    if first_unnegated(EXCL_PRODUCT_RX, full_f):
        return []
    if first_unnegated(EXCL_OTHER_CARDS_RX, title_f):
        return []

    warnings, graded = _common_info(title_f, full_f)
    results = []
    for m in (_classify_jp(title_f, full_f), _classify_it(title_f, full_f, italian_context)):
        if m:
            m.warnings = warnings + m.warnings
            m.graded = graded
            results.append(m)
    return results


def explain(title: str, description: str = "", italian_context: bool = False) -> str:
    """Debug leggibile: perché un titolo è (o non è) un match."""
    full_f = fold(f"{title}\n{description}")
    title_f = fold(title)
    lines = [f"testo normalizzato: {full_f!r}"]
    for name, rx, scope in [
        ("nome", NAME_RX, full_f), ("escl. prodotto", EXCL_PRODUCT_RX, full_f),
        ("escl. altre carte", EXCL_OTHER_CARDS_RX, title_f), ("lingua JP", JP_LANG_RX, full_f),
        ("no rarity", NO_RARITY_RX, full_f), ("era JP", JP_ERA_RX, full_f),
        ("escl. JP", JP_EXCL_TITLE_RX, title_f), ("lingua IT", IT_LANG_RX, full_f),
        ("altra lingua", OTHER_LANG_RX, title_f), ("prima ed.", FIRST_ED_RX, full_f),
        ("non prima ed.", IT_NOT_FIRST_RX, full_f), ("set base", IT_BASE_RX, full_f),
    ]:
        lines.append(f"  {name:18s}: {first_unnegated(rx, scope)!r}")
    res = classify(title, description, italian_context)
    lines.append("RISULTATO: " + (", ".join(f"{m.card}={m.tier}" for m in res) or "nessun match"))
    for m in res:
        lines.append(f"  {m.card}: motivi={m.reasons} avvisi={m.warnings} gradata={m.graded!r}")
    return "\n".join(lines)


_CARD_HINT_RX = _rx(r"\bpokemon", r"\bpokémon", r"ポケモン", r"\bcart[ae]\b", r"\bcards?\b")


def may_be_hidden_charizard(title: str, description: str = "") -> bool:
    """Annuncio di carte senza esclusioni: vale la pena guardare le foto."""
    t, d = fold(title), fold(description)
    if not (NAME_RX.search(t) or _CARD_HINT_RX.search(t)):
        return False
    return not (first_unnegated(EXCL_PRODUCT_RX, f"{t}\n{d}") or first_unnegated(EXCL_OTHER_CARDS_RX, t))
