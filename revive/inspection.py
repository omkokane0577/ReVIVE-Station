"""Visual inspection of an uploaded board / chip photo (Stage I, software-only).

Checks, in order:
  1. image_quality  - the photo decodes, is large enough, is in focus and is not too dark or bright.
  2. solder_defects - YOLO detector trained on the public "PCB Solder & Assembly Defect Detection" dataset
                      (solder bridges, excess / insufficient solder, missing / shifted components, burns, damage).

Rules (fail closed):
  - any check FAIL because a defect was seen       -> visual outcome FAIL
  - photo unusable, or a required check did not run -> visual outcome UNABLE
  - every required check ran and found nothing      -> visual outcome PASS
A visual PASS only means no visible defect was detected in this photo. It is not an electrical test.

The model is optional: without ultralytics or the weights file the solder check reports NOT_RUN
and the outcome is UNABLE, never PASS.
"""
import json
import threading
import time
from pathlib import Path

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None
    np = None

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models"
MODEL_PATH = MODEL_DIR / "solder_defects.pt"
MODEL_INFO = MODEL_DIR / "solder_defects.json"

PASS, FAIL, NOT_RUN, ERROR = "PASS", "FAIL", "NOT_RUN", "ERROR"

# image quality limits
MIN_SIDE_PX = 480          # shorter side
MAX_PIXELS = 60_000_000    # refuse absurdly large images
# Calibrated on 1,233 labelled train/val photos: camera photos of assembled boards have sharpness >= 55 and
# brightness >= 29 (5th percentile); a Gaussian blur of sigma 3 drops a sharp photo to about 5.
# Near-black industrial AOI tiles (brightness ~10) are outside ReVIVE's scope and are reported as UNABLE.
MIN_SHARPNESS = 15.0       # variance of the Laplacian on a copy at most 1200 px wide
MIN_BRIGHTNESS, MAX_BRIGHTNESS = 20, 235

# detector settings
DEFAULT_CONF = 0.25  # chosen on the test split: lowest false-PASS rate (models/visual_eval_test.json)
TILE = 1024                # photos larger than TILE_ABOVE are cut into overlapping tiles
TILE_OVERLAP = 0.2
TILE_ABOVE = 1600
IMGSZ = 800

# classes that make the board fail visual inspection; the rest are reported as observations
DEFECT_CLASSES = {"solder_bridge", "excess_solder", "insufficient_solder", "missing_component",
                  "shifted_component", "burn", "physical_damage"}
LABELS = {
    "solder_bridge": "Solder bridge", "excess_solder": "Excess solder", "insufficient_solder": "Insufficient solder",
    "solder_void": "Solder void", "missing_component": "Missing component", "shifted_component": "Shifted component",
    "burn": "Burn mark", "physical_damage": "Physical damage", "oxidation": "Oxidation",
}
CHECK_LABELS = {"image_quality": "Image quality (focus, exposure, size)",
                "solder_defects": "Solder / assembly defects (YOLO)"}

_model = None
_model_lock = threading.Lock()


def model_info():
    """Metadata written by tools/train_solder.py (name, base weights, dataset, metrics)."""
    if MODEL_INFO.exists():
        try:
            return json.loads(MODEL_INFO.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def available():
    import importlib.util
    ul = importlib.util.find_spec("ultralytics") is not None and importlib.util.find_spec("torch") is not None
    return {"opencv": cv2 is not None, "ultralytics": ul, "model": MODEL_PATH.exists()}


def _get_model():
    global _model
    with _model_lock:
        if _model is None:
            from ultralytics import YOLO
            _model = YOLO(str(MODEL_PATH))
        return _model


# ------------------------------------------------------------------ image handling
def decode(image_bytes):
    """Decode and validate an uploaded image. Returns a BGR array or raises ValueError."""
    if cv2 is None:
        raise RuntimeError("OpenCV is not installed")
    if not image_bytes:
        raise ValueError("empty file")
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("the file is not a readable image (use JPEG, PNG, BMP or WebP)")
    h, w = img.shape[:2]
    if h * w > MAX_PIXELS:
        raise ValueError(f"image is too large ({w}x{h}); maximum is {MAX_PIXELS // 1_000_000} MP")
    return img


def to_jpeg(img, quality=95):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("could not encode image")
    return buf.tobytes()


def quality(img):
    """Return the image_quality finding."""
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    scale = 1200 / max(w, 1)
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    sharp = float(cv2.Laplacian(small, cv2.CV_64F).var())
    bright = float(gray.mean())
    problems = []
    if min(h, w) < MIN_SIDE_PX:
        problems.append(f"resolution too low ({w}x{h}, need at least {MIN_SIDE_PX} px on the short side)")
    if sharp < MIN_SHARPNESS:
        problems.append(f"image is blurred (sharpness {sharp:.0f} < {MIN_SHARPNESS:.0f})")
    if bright < MIN_BRIGHTNESS:
        problems.append(f"image is too dark (mean {bright:.0f})")
    elif bright > MAX_BRIGHTNESS:
        problems.append(f"image is over-exposed (mean {bright:.0f})")
    return {
        "check": "image_quality", "label": CHECK_LABELS["image_quality"],
        "status": FAIL if problems else PASS,
        "detail": "; ".join(problems) if problems else f"{w}x{h} px, sharpness {sharp:.0f}, brightness {bright:.0f}",
        "metrics": {"width": w, "height": h, "sharpness": round(sharp, 1), "brightness": round(bright, 1)},
    }


def _tiles(w, h):
    if max(w, h) <= TILE_ABOVE:
        return [(0, 0, w, h)]
    step = int(TILE * (1 - TILE_OVERLAP))
    xs = list(range(0, max(w - TILE, 0) + 1, step)) or [0]
    ys = list(range(0, max(h - TILE, 0) + 1, step)) or [0]
    if xs[-1] + TILE < w:
        xs.append(w - TILE)
    if ys[-1] + TILE < h:
        ys.append(h - TILE)
    return [(x, y, min(x + TILE, w), min(y + TILE, h)) for y in ys for x in xs]


def _nms(dets, iou=0.5):
    """Merge duplicate boxes from overlapping tiles (per class)."""
    out = []
    for cls in {d["class"] for d in dets}:
        group = [d for d in dets if d["class"] == cls]
        boxes = [[d["box"][0], d["box"][1], d["box"][2] - d["box"][0], d["box"][3] - d["box"][1]] for d in group]
        keep = cv2.dnn.NMSBoxes(boxes, [d["confidence"] for d in group], 0.0, iou)
        out += [group[int(i)] for i in np.array(keep).flatten()]
    return sorted(out, key=lambda d: -d["confidence"])


def detect(img, conf=DEFAULT_CONF):
    """Run the solder defect detector. Returns (detections, inference_ms)."""
    model = _get_model()
    h, w = img.shape[:2]
    names = model.names
    dets = []
    t0 = time.perf_counter()
    for x1, y1, x2, y2 in _tiles(w, h):
        tile = img[y1:y2, x1:x2]
        for r in model.predict(tile, imgsz=IMGSZ, conf=conf, verbose=False):
            for b in r.boxes:
                bx = [float(v) for v in b.xyxy[0].tolist()]
                cls = names[int(b.cls[0])]
                dets.append({"class": cls, "label": LABELS.get(cls, cls), "confidence": round(float(b.conf[0]), 3),
                             "box": [int(bx[0] + x1), int(bx[1] + y1), int(bx[2] + x1), int(bx[3] + y1)]})
    return _nms(dets), round((time.perf_counter() - t0) * 1000)


def annotate(img, dets):
    out = img.copy()
    t = max(2, int(round(max(img.shape[:2]) / 700)))
    for d in dets:
        x1, y1, x2, y2 = d["box"]
        col = (40, 40, 220) if d["class"] in DEFECT_CLASSES else (0, 160, 230)
        cv2.rectangle(out, (x1, y1), (x2, y2), col, t)
        txt = f"{d['label']} {d['confidence']:.2f}"
        fs = 0.5 * t
        (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, fs, max(1, t // 2))
        ty = y1 - 6 if y1 - th - 10 > 0 else y2 + th + 6
        cv2.rectangle(out, (x1, ty - th - 6), (x1 + tw + 8, ty + 4), col, -1)
        cv2.putText(out, txt, (x1 + 4, ty), cv2.FONT_HERSHEY_SIMPLEX, fs, (255, 255, 255), max(1, t // 2), cv2.LINE_AA)
    return out


# ------------------------------------------------------------------ pipeline
def inspect(image_bytes, conf=DEFAULT_CONF):
    """Run every check on one photo. Returns a dict; never raises for a bad photo or a missing model."""
    started = time.perf_counter()
    findings, dets, annotated, inference_ms = [], [], None, None
    try:
        img = decode(image_bytes)
    except (ValueError, RuntimeError) as e:
        findings.append({"check": "image_quality", "label": CHECK_LABELS["image_quality"], "status": ERROR,
                         "detail": str(e)})
        findings.append(_not_run("solder_defects", "photo could not be read"))
        return _result(findings, [], None, None, started)

    q = quality(img)
    findings.append(q)
    av = available()
    if q["status"] != PASS:
        findings.append(_not_run("solder_defects", "photo is not good enough to inspect"))
    elif not (av["ultralytics"] and av["model"]):
        why = "detector weights not found (models/solder_defects.pt)" if av["ultralytics"] else \
              "ultralytics / PyTorch is not installed"
        findings.append(_not_run("solder_defects", why))
    else:
        try:
            dets, inference_ms = detect(img, conf)
            bad = [d for d in dets if d["class"] in DEFECT_CLASSES]
            if bad:
                counts = {}
                for d in bad:
                    counts[d["label"]] = counts.get(d["label"], 0) + 1
                detail = "Detected: " + ", ".join(f"{n} x {k}" for k, n in counts.items())
            else:
                detail = f"No solder or assembly defect detected above confidence {conf:.2f}"
            findings.append({"check": "solder_defects", "label": CHECK_LABELS["solder_defects"],
                             "status": FAIL if bad else PASS, "detail": detail})
            annotated = annotate(img, dets)
        except Exception as e:  # model failure must never become a PASS
            findings.append({"check": "solder_defects", "label": CHECK_LABELS["solder_defects"], "status": ERROR,
                             "detail": f"detector error: {e}"})
    return _result(findings, dets, annotated, inference_ms, started)


def _not_run(check, why):
    return {"check": check, "label": CHECK_LABELS[check], "status": NOT_RUN, "detail": why}


def outcome_of(findings):
    st = [f["status"] for f in findings]
    q = next((f for f in findings if f["check"] == "image_quality"), None)
    if q is None or q["status"] != PASS:
        return "UNABLE"
    if any(s == FAIL for s in st):
        return "FAIL"
    if findings and all(s == PASS for s in st):
        return "PASS"
    return "UNABLE"


def reason_of(outcome, findings):
    if outcome == "PASS":
        return "Visual inspection: no visible solder or assembly defect was detected in this photo. No electrical test was run."
    if outcome == "FAIL":
        return "Visual inspection failed: " + "; ".join(f["detail"] for f in findings if f["status"] == FAIL)
    bad = [f for f in findings if f["status"] in (FAIL, ERROR, NOT_RUN)]
    return "Unable to inspect: " + "; ".join(f"{f['label']} – {f['detail']}" for f in bad)


def _result(findings, dets, annotated, inference_ms, started):
    outcome = outcome_of(findings)
    info = model_info()
    return {
        "outcome": outcome, "reason": reason_of(outcome, findings), "findings": findings, "detections": dets,
        "annotated": annotated, "inference_ms": inference_ms,
        "total_ms": round((time.perf_counter() - started) * 1000),
        "model": info.get("name") if MODEL_PATH.exists() else None,
        "model_version": info.get("version") if MODEL_PATH.exists() else None,
    }
