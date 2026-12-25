"""Photo-level evaluation of the ReVIVE visual inspection, using the same code the web app runs.

For every image in the dataset's held-out TEST split:
  truth     = DEFECT if its label file contains a defect class the app fails on, CLEAN if it has no boxes
  predicted = the app's visual outcome (PASS / FAIL / UNABLE)
Images whose only labels are observation classes (solder_void, oxidation) are skipped.

    .venv\\Scripts\\python.exe tools\\eval_visual.py --data ..\\datasets\\pcb_solder\\final_solder
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from revive import inspection as vi  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--split", default="test")
    ap.add_argument("--conf", type=float, nargs="+", default=[0.25, 0.35, 0.5])
    ap.add_argument("--quality-gate", action="store_true", help="keep the app's image-quality gate switched on")
    a = ap.parse_args()
    d = Path(a.data)
    names = [l.strip()[2:] for l in (d / "data.yaml").read_text().splitlines() if l.strip().startswith("- ")]
    items = []
    for img in sorted((d / "images" / a.split).glob("*.jpg")):
        lab = d / "labels" / a.split / (img.stem + ".txt")
        cls = {names[int(l.split()[0])] for l in lab.read_text().splitlines() if l.strip()} if lab.exists() else set()
        if cls & vi.DEFECT_CLASSES:
            items.append((img, "DEFECT", cls))
        elif not cls:
            items.append((img, "CLEAN", cls))
    print(f"{len(items)} test photos: {sum(t == 'DEFECT' for _, t, _ in items)} with defects, "
          f"{sum(t == 'CLEAN' for _, t, _ in items)} clean")

    report = {"split": a.split, "photos": len(items), "quality_gate": a.quality_gate, "by_threshold": {}}
    if not a.quality_gate:
        # measure the detector alone (the dataset's clean test photos are all near-black AOI tiles,
        # which the app's quality gate correctly refuses)
        vi.MIN_SHARPNESS, vi.MIN_SIDE_PX = 0.0, 1
        vi.MIN_BRIGHTNESS, vi.MAX_BRIGHTNESS = 0, 256
    for conf in a.conf:
        cm = {("DEFECT", o): 0 for o in ("PASS", "FAIL", "UNABLE")}
        cm.update({("CLEAN", o): 0 for o in ("PASS", "FAIL", "UNABLE")})
        missed_bridge, bridge_total, times = 0, 0, []
        for img, truth, cls in items:
            t0 = time.perf_counter()
            r = vi.inspect(img.read_bytes(), conf)
            times.append((time.perf_counter() - t0) * 1000)
            cm[(truth, r["outcome"])] += 1
            if "solder_bridge" in cls:
                bridge_total += 1
                if not any(x["class"] == "solder_bridge" for x in r["detections"]):
                    missed_bridge += 1
        nd = sum(v for (t, _), v in cm.items() if t == "DEFECT")
        nc = sum(v for (t, _), v in cm.items() if t == "CLEAN")
        res = {
            "defect_photos": nd, "clean_photos": nc,
            "defect_photos_failed": cm[("DEFECT", "FAIL")],
            "false_pass": cm[("DEFECT", "PASS")], "false_pass_rate": round(cm[("DEFECT", "PASS")] / nd, 3),
            "clean_photos_passed": cm[("CLEAN", "PASS")],
            "false_alarm": cm[("CLEAN", "FAIL")], "false_alarm_rate": round(cm[("CLEAN", "FAIL")] / nc, 3),
            "unable": cm[("DEFECT", "UNABLE")] + cm[("CLEAN", "UNABLE")],
            "photos_with_bridge": bridge_total, "bridge_photos_missed": missed_bridge,
            "mean_ms_per_photo": round(sum(times) / len(times), 1),
        }
        report["by_threshold"][str(conf)] = res
        print(f"\nconf {conf}: defect photos caught {res['defect_photos_failed']}/{nd}, FALSE PASS {res['false_pass']} "
              f"({res['false_pass_rate'] * 100:.1f}%) | clean passed {res['clean_photos_passed']}/{nc}, "
              f"false alarm {res['false_alarm']} ({res['false_alarm_rate'] * 100:.1f}%) | "
              f"bridge photos missed {missed_bridge}/{bridge_total} | {res['mean_ms_per_photo']} ms/photo")
    out = ROOT / "models" / ("visual_eval_test_full_pipeline.json" if a.quality_gate else "visual_eval_test.json")
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\nSaved", out)


if __name__ == "__main__":
    main()
