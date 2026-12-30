"""Verifica foto gratuita (OpenCV), senza servizi a pagamento.

1. Cerca Charizard nella foto confrontandola con le due carte di riferimento (SIFT).
2. Raddrizza la carta e ritaglia la zona da controllare.
3. Italiana: cerca il timbro "EDIZIONE 1". Giapponese: NON decide sulla stella,
   manda l'ingrandimento dell'angolo perché la controlli tu.

È meno affidabile di un occhio umano: non scarta mai un annuncio trovato dal testo.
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
MIN_TEXT_INLIERS = 40          # corrispondenze nella metà bassa: stessa lingua del riferimento
STAMP_MIN = 0.78               # somiglianza minima del timbro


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
            out[name] = {"inliers": inliers, "text": int((src[keep][:, 1] > H / 2).sum()), "card": warped}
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

    def __init__(self, cfg: dict, store, fetch=fetch_image):
        self.cards = Cards()
        self.store = store
        self.fetch = fetch
        self.max_images = int(cfg.get("max_images", 4))
        self.max_discover = int(cfg.get("max_discover_per_run", 60))
        self.discovered = 0

    def _scan(self, listing) -> dict:
        """Legge le foto: miglior riconoscimento per riferimento e miglior timbro."""
        best, stamp = {}, (0.0, None)
        for url in listing.image_urls[: self.max_images]:
            data = self.fetch(url)
            if not data:
                continue
            for name, hit in self.cards.locate(data).items():
                if name not in best or hit["inliers"] > best[name]["inliers"]:
                    best[name] = hit
                score = self.cards.stamp_score(hit["card"])
                if score > stamp[0]:
                    stamp = (score, hit["card"])
        return {"best": best, "stamp": stamp}

    def check(self, listing, card: str) -> dict:
        cached = self.store.vision_get(listing.source, listing.item_id, card)
        if cached:
            return cached
        scan = self._scan(listing)
        best, (score, stamped) = scan["best"], scan["stamp"]
        result = {"verdict": "unsure", "confidence": 0.0, "local": True,
                  "note": "Charizard set base non riconosciuto nelle foto: controlla a mano"}
        crop = None
        if best:
            ref = "jp" if card == JP_CARD else "it"
            hit = best.get(ref) or max(best.values(), key=lambda h: h["inliers"])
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
        self.store.vision_put(listing.source, listing.item_id, card, result)
        return dict(result, crop=crop)

    def discover(self, listing) -> str | None:
        """Carta riconosciuta dalle sole foto, anche con un titolo generico."""
        if self.store.vision_get(listing.source, listing.item_id, "discover"):
            return None
        if self.discovered >= self.max_discover:
            return None
        self.discovered += 1
        scan = self._scan(listing)
        best, (score, _) = scan["best"], scan["stamp"]
        found = None
        if best.get("it", {}).get("text", 0) >= MIN_TEXT_INLIERS and score >= STAMP_MIN:
            found = IT_CARD
        elif best.get("jp", {}).get("text", 0) >= MIN_TEXT_INLIERS:
            found = JP_CARD
        self.store.vision_put(listing.source, listing.item_id, "discover", {"card": found})
        return found
