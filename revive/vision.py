"""Marking identification (report Section 6.3 / Fig. 6.3).

Pipeline: decode -> grayscale + denoise -> find package outline -> crop -> try 4 rotations ->
Tesseract OCR (A-Z, 0-9) -> fuzzy match against profile marking patterns -> ranked candidates.
OpenCV and the tesseract binary are optional: without them the operator selects the part manually.
"""
import difflib
import re
import shutil
import subprocess
import tempfile
import os

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None
    np = None

MIN_MATCH = 70  # % similarity to a profile marking pattern below which the marking counts as not recognised


def _find_tesseract():
    found = shutil.which("tesseract")
    if found:
        return found
    # default Windows install locations (UB Mannheim installer) when PATH was not updated
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        p = os.path.join(base, "Tesseract-OCR", "tesseract.exe") if base else ""
        if p and os.path.isfile(p):
            return p
    return None


TESSERACT = _find_tesseract()


def available():
    return {"opencv": cv2 is not None, "tesseract": TESSERACT is not None}


def capture(camera_index=0, width=1920, height=1080):
    """Grab one JPEG frame from the station camera (USB camera on the Raspberry Pi)."""
    if cv2 is None:
        raise RuntimeError("OpenCV is not installed")
    cap = cv2.VideoCapture(int(camera_index))
    try:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        frame = None
        for _ in range(5):  # let auto-exposure settle
            ok, frame = cap.read()
        if not ok or frame is None:
            raise RuntimeError(f"camera {camera_index} returned no frame")
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        return buf.tobytes()
    finally:
        cap.release()


def _ocr(img, psm=6):
    """Run tesseract on a binary image; returns (text, mean confidence 0-100)."""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "m.png")
        cv2.imwrite(p, img)
        cfg = ["--psm", str(psm), "--dpi", "150", "-c", "tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"]
        proc = subprocess.run([TESSERACT, p, "stdout", *cfg, "tsv"], capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f"tesseract failed: {proc.stderr.strip()[:200]}")
        out = proc.stdout
    words, confs = [], []
    lines = {}
    for row in out.splitlines()[1:]:
        f = row.split("\t")
        if len(f) < 12 or not f[11].strip():
            continue
        try:
            c = float(f[10])
        except ValueError:
            continue
        if c < 0:
            continue
        key = (f[2], f[3], f[4])
        lines.setdefault(key, []).append(f[11].strip())
        confs.append(c)
    text = "\n".join(" ".join(v) for v in lines.values())
    return text, (sum(confs) / len(confs) if confs else 0.0)


def _package_crop(gray):
    """Crop to the largest roughly-square dark contour (the package body); fall back to the full frame."""
    h, w = gray.shape
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in contours:
        x, y, cw, ch = cv2.boundingRect(c)
        area = cw * ch
        if area < 0.05 * w * h or not (0.6 < cw / max(ch, 1) < 1.6):
            continue
        if best is None or area > best[2] * best[3]:
            best = (x, y, cw, ch)
    if best is None:
        return gray
    x, y, cw, ch = best
    m = int(0.08 * min(cw, ch))  # trim leads / edges
    return gray[y + m:y + ch - m, x + m:x + cw - m]


def _prepare(gray, method="otsu"):
    """Scale the package crop to ~1400 px wide and binarise it (dark text on white for tesseract)."""
    scale = 1400 / max(1, gray.shape[1])
    g = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    g = cv2.normalize(g, None, 0, 255, cv2.NORM_MINMAX)
    b = cv2.GaussianBlur(g, (5, 5), 0)
    if method == "adaptive":
        th = cv2.adaptiveThreshold(b, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 61, -5)
    else:
        _, th = cv2.threshold(b, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if np.mean(th) < 127:  # markings are light-on-dark
        th = 255 - th
    return th


def _prepare_flat(gray, width):
    """Scale to `width` and remove uneven lighting. Suits real laser-etched markings, which are low-contrast."""
    f = width / max(1, gray.shape[1])
    g = cv2.resize(gray, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)
    g = cv2.GaussianBlur(g, (7, 7), 0)
    flat = g.astype(np.float32) - cv2.GaussianBlur(g, (0, 0), width / 12).astype(np.float32)
    return cv2.normalize(flat, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)


# Characters OCR mixes up. B and 8 are deliberately NOT merged: C8 (64 KB) and CB (128 KB) are different chips.
_FOLD = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "G": "6"})


def _split_part(profile):
    """('STM32F103', 'C8T6'): the family is the shortest marking pattern that starts the part number."""
    part = profile["part_number"].upper()
    heads = [m.upper() for m in profile.get("marking_patterns", []) if part.startswith(m.upper()) and m.upper() != part]
    fam = min(heads, key=len) if heads else part
    return fam, part[len(fam):]


def _match_part(text, profile):
    """(family score, part-code score), each 0-1. Both are needed to call the part recognised."""
    fam, code = (x.translate(_FOLD) for x in _split_part(profile))
    lead = re.match(r"[A-Z]*", _split_part(profile)[0]).group()[-2:].translate(_FOLD)  # "TM" of STM32; clones read GD, CK, CS...
    t = re.sub(r"[^A-Z0-9]", "", text.upper()).translate(_FOLD)
    best = (0.0, 0.0)
    for n in range(max(1, len(fam) - 2), len(fam) + 2):
        for i in range(max(1, len(t) - n + 1)):
            win = t[i:i + n]
            f = difflib.SequenceMatcher(None, fam, win).ratio()
            if lead not in win:
                f *= 0.5  # another maker's prefix: not this part, however similar the rest is
            if f < best[0] - 0.15 or f < 0.4:
                continue
            c = 1.0 if not code else 0.0
            for j in range(i + n, min(len(t) - len(code), i + n + 6) + 1) if code else ():
                w = t[j:j + len(code)]
                m = sum(x == y for x, y in zip(w, code)) / len(code)
                c = max(c, m if w[:2] == code[:2] else min(m, 0.5))  # pin count + flash size must match exactly
            best = max(best, (f, c), key=lambda v: (min(v), v[0]))
    return best


def match_candidates(text, profiles, top=3):
    out = []
    for p in profiles:
        f, c = _match_part(text, p)
        out.append({"profile_id": p["profile_id"], "part_number": p["part_number"], "package": p.get("package"),
                    "score": round(min(f, c) * 100, 1), "family_score": round(f * 100, 1), "code_score": round(c * 100, 1)})
    out.sort(key=lambda c: (-c["score"], -c["family_score"]))
    return out[:top]


def identify(image_bytes, profiles):
    av = available()
    if not (av["opencv"] and av["tesseract"]):
        return {"available": False, "text": "", "confidence": 0, "rotation": None,
                "candidates": [{"profile_id": p["profile_id"], "part_number": p["part_number"],
                                "package": p.get("package"), "score": None} for p in profiles],
                "message": "OCR not available on this computer (install OpenCV and Tesseract). Select the part manually."}
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("could not decode image")
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 7, 40, 40)
    crop = _package_crop(gray)
    rots = [(0, None), (90, cv2.ROTATE_90_CLOCKWISE), (180, cv2.ROTATE_180), (270, cv2.ROTATE_90_COUNTERCLOCKWISE)]

    def attempt(rot, im, psm=6):
        code = dict(rots)[rot]
        text, conf = _ocr(im if code is None else cv2.rotate(im, code), psm)
        cands = match_candidates(text, profiles)
        c = cands[0] if cands else {"score": 0, "family_score": 0}
        return (c["score"] + c["family_score"] + 0.2 * conf, rot, text, conf, cands)

    def good(r):
        return bool(r[4]) and r[4][0]["score"] >= 90

    # find the orientation first, then retry that orientation with other preparations until one reads well
    f600, f700 = _prepare_flat(crop, 600), _prepare_flat(crop, 700)
    best = max((attempt(r, im, psm) for r, _ in rots for im, psm in ((f600, 6), (f700, 11))), key=lambda x: x[0])
    for prep, psm in ((lambda: f700, 4), (lambda: _prepare_flat(crop, 850), 4), (lambda: _prepare_flat(crop, 500), 6),
                      (lambda: _prepare_flat(crop, 1000), 11), (lambda: _prepare(crop, "otsu"), 6),
                      (lambda: _prepare(crop, "adaptive"), 6)):
        if good(best):
            break
        best = max(best, attempt(best[1], prep(), psm), key=lambda x: x[0])
    _, rot, text, conf, cands = best
    top = cands[0]["score"] if cands else 0
    msg = None
    if top < MIN_MATCH:
        if cands and cands[0]["family_score"] >= MIN_MATCH:
            prof = next(p for p in profiles if p["profile_id"] == cands[0]["profile_id"])
            fam, code = _split_part(prof)
            msg = (f"The marking looks like {fam}, but the part code {code} was not read. It may be a different chip of "
                   "the same family. Check the chip by eye and confirm only if the full part number matches.")
        else:
            msg = ("Marking not recognised. Use a sharp close-up of the chip, or check it by eye: "
                   "if it is not one of the listed parts, record UNABLE TO TEST.")
    # note: 'rotation' is the orientation in which the text reads best, not a pin-1 check
    return {"available": True, "text": text.strip(), "confidence": round(conf, 1), "rotation": rot,
            "candidates": cands, "recognised": top >= MIN_MATCH, "message": msg}
