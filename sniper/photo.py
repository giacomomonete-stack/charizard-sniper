"""Verifica foto gratuita (OpenCV), senza servizi a pagamento.

1. Cerca Charizard nella foto confrontandola con le due carte di riferimento (SIFT).
2. Raddrizza la carta e ritaglia la zona da controllare.
3. Italiana: cerca il timbro "EDIZIONE 1". Giapponese: se trova la stella di rarità
   nell'angolo scarta; se non la trova manda comunque l'ingrandimento da controllare.

La foto è obbligatoria: se il soggetto non si riconosce, l'annuncio viene scartato.
Per le medaglie si riconoscono solo i coni delle foto di riferimento.
"""
from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np

from .matcher import IT_CARD, JP_CARD
from .vision import fetch_image

log = logging.getLogger(__name__)

REFS = Path(__file__).parent / "refs"
W, H, K = 630, 880, 2          # carta raddrizzata; K = ingrandimento
MIN_INLIERS = 15               # sotto: Charizard non riconosciuto
MEDAL_REFS = {
    "med_murat": ("murat_1", "murat_2", "murat_3"),
    "med_pio": ("pio_1",),
    "med_ottagonale": ("ottagonale_fronte", "ottagonale_retro", "ottagonale_retro2"),
    "med_cri": ("cri_pace", "cri_1918", "cri_1915"),
    "med_ferdinando": ("ferdinando_1", "ottagonale_fronte"),
}
CACHE = "#2"                  # cambia quando cambiano le regole: ricontrolla tutto
STAMP_MIN = 0.78               # somiglianza minima del timbro
STAR_MIN = 0.69                # da questa somiglianza in su c'è la stella (senza: max 0,65)


def star_shape(r: int) -> np.ndarray:
    """Stella piena a cinque punte, scura su fondo chiaro."""
    a = -np.pi / 2 + np.arange(10) * np.pi / 5
    radius = np.where(np.arange(10) % 2 == 0, r, r * 0.42)
    pts = np.stack([r + 4 + radius * np.cos(a), r + 4 + radius * np.sin(a)], axis=1)
    t = np.full((2 * r + 9, 2 * r + 9), 190, np.uint8)
    cv2.fillPoly(t, [np.int32(pts)], 30, cv2.LINE_AA)
    return cv2.GaussianBlur(t, (3, 3), 0)


def star_score(card: np.ndarray) -> float:
    win = cv2.cvtColor(card[820 * K:872 * K + 1, 440 * K:612 * K + 1], cv2.COLOR_BGR2GRAY)
    return max(float(cv2.minMaxLoc(cv2.matchTemplate(win, star_shape(r), cv2.TM_CCOEFF_NORMED))[1])
               for r in range(9, 21))


class Cards:
    def __init__(self):
        self.sift = cv2.SIFT_create(nfeatures=4000)
        self.refs = {}
        for name in ("jp", "it"):
            z = np.load(REFS / f"{name}.npz")
            self.refs[name] = (z["pts"], z["des"].astype(np.float32))
        self.stamp = cv2.imread(str(REFS / "stamp_it.png"), cv2.IMREAD_GRAYSCALE)

    def locate(self, data: bytes) -> dict:
        """{'jp': {...}, 'it': {...}} per i riferimenti riconosciuti nella foto."""
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return {}
        big = max(img.shape[:2])
        if big > 1600:
            img = cv2.resize(img, None, fx=1600 / big, fy=1600 / big, interpolation=cv2.INTER_AREA)
        kp, des = self.sift.detectAndCompute(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), None)
        if des is None or len(kp) < MIN_INLIERS:
            return {}
        matcher = cv2.BFMatcher(cv2.NORM_L2)
        out = {}
        for name, (pts, ref) in self.refs.items():
            pairs = matcher.knnMatch(ref, des, k=2)
            good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
            if len(good) < MIN_INLIERS:
                continue
            src = np.float32([pts[m.queryIdx] for m in good])
            dst = np.float32([kp[m.trainIdx].pt for m in good])
            hom, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
            if hom is None:
                continue
            keep = mask.ravel().astype(bool)
            # punti di arrivo distinti: evita false omografie che collassano su pochi punti
            inliers = len({tuple(p) for p in dst[keep].round().tolist()})
            quad = cv2.perspectiveTransform(np.float32([[(0, 0), (W, 0), (W, H), (0, H)]]), hom)[0]
            if inliers < MIN_INLIERS or not cv2.isContourConvex(quad) or cv2.contourArea(quad) < 5000:
                continue
            warped = cv2.warpPerspective(img, np.diag([K, K, 1.0]) @ np.linalg.inv(hom), (W * K, H * K),
                                         flags=cv2.INTER_CUBIC)
            out[name] = {"inliers": inliers, "card": warped}
        return out

    def stamp_score(self, card: np.ndarray) -> float:
        win = cv2.cvtColor(card[440 * K:540 * K, 0:140 * K], cv2.COLOR_BGR2GRAY)
        best = 0.0
        for scale in (0.85, 0.92, 1.0, 1.08, 1.15):
            t = cv2.resize(self.stamp, None, fx=K * scale, fy=K * scale, interpolation=cv2.INTER_CUBIC)
            best = max(best, float(cv2.minMaxLoc(cv2.matchTemplate(win, t, cv2.TM_CCOEFF_NORMED))[1]))
        return best


def _jpeg(img: np.ndarray) -> bytes:
    if img.shape[1] < 900:
        img = cv2.resize(img, None, fx=900 / img.shape[1], fy=900 / img.shape[1], interpolation=cv2.INTER_CUBIC)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


def zoom(card: np.ndarray, which: str) -> bytes:
    if which == IT_CARD:
        return _jpeg(card[420 * K:560 * K, 0:240 * K])
    return _jpeg(card[790 * K:H * K, 390 * K:W * K])


class PhotoChecker:
    local = True
    cache_tag = CACHE

    def __init__(self, cfg: dict, store, fetch=fetch_image):
        self.cards = Cards()
        self.medals = Medals()
        self.store = store
        self.fetch = fetch
        self.max_images = max(12, int(cfg.get("max_images", 12)))

    def check(self, listing, card: str) -> dict:
        """verdict: confirmed / unsure / rejected (soggetto assente) / nophoto (foto non scaricabili)."""
        cached = self.store.vision_get(listing.source, listing.item_id, card + CACHE)
        if cached:
            return cached
        photos = [d for d in (self.fetch(u) for u in listing.image_urls[: self.max_images]) if d]
        if not photos:
            return {"verdict": "nophoto", "local": True, "confidence": 0.0, "note": ""}  # si riprova
        log.info("foto lette %d/%d%s: %s", len(photos), len(listing.image_urls),
                 " (solo copertina)" if listing.extra.get("photos_partial") else "", listing.url)
        if card in MEDAL_REFS:
            return self._check_medal(listing, card, photos)
        scan = self._scan(photos)
        best, (score, stamped) = scan["best"], scan["stamp"]
        star, starred = scan["star"]
        crop = None
        if best and card == JP_CARD and star >= STAR_MIN:
            result = {"verdict": "rejected", "confidence": 1.0, "local": True,
                      "note": "stella di rarità trovata in basso a destra"}
            crop = zoom(starred, JP_CARD)
        elif not best:
            result = {"verdict": "rejected", "confidence": 1.0, "local": True,
                      "note": "Charizard set base non riconosciuto nelle foto"}
        else:
            ref = "jp" if card == JP_CARD else "it"
            hit = best.get(ref) or max(best.values(), key=lambda h: h["inliers"])
            result = {"verdict": "unsure", "confidence": 0.0, "local": True}
            if card == IT_CARD and score >= STAMP_MIN:
                result.update(verdict="confirmed", confidence=score,
                              note="timbro 1ª edizione trovato; la lingua controllala tu")
                crop = zoom(stamped, IT_CARD)
            elif card == IT_CARD:
                result["note"] = "carta trovata, timbro NON riconosciuto: guarda l'ingrandimento"
                crop = zoom(hit["card"], IT_CARD)
            else:
                result["note"] = "carta trovata: nell'angolo dell'ingrandimento NON deve esserci la stella"
                crop = zoom(hit["card"], JP_CARD)
        self._remember(listing, card, result)
        return dict(result, crop=crop)

    def _check_medal(self, listing, card: str, photos: list) -> dict:
        score = 0
        for data in photos:
            scores = self.medals.scores(data)
            score = max([score] + [scores.get(n, 0) for n in MEDAL_REFS[card]])
        if score >= MEDAL_MIN:
            result = {"verdict": "confirmed", "confidence": 1.0, "local": True,
                      "note": "medaglia uguale a un tuo modello"}
        else:
            result = {"verdict": "rejected", "confidence": 1.0, "local": True,
                      "note": "nessuna foto corrisponde ai modelli"}
        self._remember(listing, card, result)
        return result

    def _remember(self, listing, card: str, result: dict) -> None:
        # uno scarto fatto senza aver visto tutte le foto non è definitivo
        if result["verdict"] == "rejected" and listing.extra.get("photos_partial"):
            return
        self.store.vision_put(listing.source, listing.item_id, card + CACHE, result)

    def _scan(self, photos: list) -> dict:
        """Miglior riconoscimento per riferimento e miglior timbro."""
        best, stamp, star = {}, (0.0, None), (0.0, None)
        for data in photos:
            for name, hit in self.cards.locate(data).items():
                if name not in best or hit["inliers"] > best[name]["inliers"]:
                    best[name] = hit
                score = self.cards.stamp_score(hit["card"])
                if score > stamp[0]:
                    stamp = (score, hit["card"])
                found = star_score(hit["card"])
                if found > star[0]:
                    star = (found, hit["card"])
        return {"best": best, "stamp": stamp, "star": star}


MEDAL_MIN = 8    # corrispondenze minime con una foto di riferimento


class Medals:
    """Confronta la foto con i modelli di medaglia forniti (stesso conio)."""

    def __init__(self):
        self.sift = cv2.SIFT_create(nfeatures=4000)
        self.refs = {}
        for f in sorted((REFS / "medals").glob("*.npz")):
            z = np.load(f)
            self.refs[f.stem] = (z["pts"], z["des"].astype(np.float32), tuple(z["size"]))

    def scores(self, data: bytes) -> dict:
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return {}
        k = min(1600 / max(img.shape), max(1.0, 700 / max(img.shape)))
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
        kp, des = self.sift.detectAndCompute(img, None)
        if des is None or len(kp) < MEDAL_MIN:
            return {}
        matcher = cv2.BFMatcher(cv2.NORM_L2)
        out = {}
        for name, (pts, ref, (w, h)) in self.refs.items():
            good = [p[0] for p in matcher.knnMatch(ref, des, k=2)
                    if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
            out[name] = 0
            if len(good) < 8:
                continue
            src = np.float32([pts[m.queryIdx] for m in good])
            dst = np.float32([kp[m.trainIdx].pt for m in good])
            hom, mask = cv2.findHomography(src, dst, cv2.RANSAC, 6.0)
            if hom is None:
                continue
            quad = cv2.perspectiveTransform(np.float32([[(0, 0), (w, 0), (w, h), (0, h)]]), hom)[0]
            if not cv2.isContourConvex(quad) or cv2.contourArea(quad) < 2500:
                continue
            out[name] = len({tuple(p) for p in dst[mask.ravel().astype(bool)].round().tolist()})
        return out
