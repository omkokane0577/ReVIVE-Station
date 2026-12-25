"""Show the progress of the solder-detector training (reads runs/solder/<run>/results.csv and the log).

    .venv\\Scripts\\python.exe tools\\show_training.py            # once
    .venv\\Scripts\\python.exe tools\\show_training.py --watch    # refresh every 30 s (Ctrl+C to stop viewing)
"""
import argparse
import csv
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs" / "solder"


def latest_run():
    runs = [p for p in RUNS.glob("*") if (p / "args.yaml").exists() and p.name != "smoke"]
    return max(runs, key=lambda p: p.stat().st_mtime) if runs else None


def bar(frac, width=40):
    n = int(round(frac * width))
    return "[" + "#" * n + "-" * (width - n) + "]"


def show():
    run = latest_run()
    if not run:
        print("No training run found in", RUNS)
        return
    total = 60
    m = re.search(r"^epochs:\s*(\d+)", (run / "args.yaml").read_text(), re.M)
    if m:
        total = int(m.group(1))
    rows = []
    if (run / "results.csv").exists():
        with open(run / "results.csv", newline="") as f:
            rows = [{k.strip(): v.strip() for k, v in r.items()} for r in csv.DictReader(f)]
    done = len(rows)

    # progress inside the current epoch, from the live log
    in_epoch, status = 0.0, "training"
    log = RUNS / "train_full.log"
    if log.exists():
        tail = log.read_bytes()[-4000:].decode("utf-8", "ignore").replace("\r", "\n")
        steps = re.findall(r"\s(\d+)/(\d+)\s+[\d.]+(?:it/s|s/it)", tail)
        if steps:
            a, b = map(int, steps[-1])
            in_epoch = a / b if b else 0
        if "Saved " in tail and "models" in tail or "[test]" in tail:
            status = "FINISHED"
        elif "EarlyStopping" in tail or "Stopping training early" in tail:
            status = "stopped early (no improvement) - running final evaluation"
        elif re.search(r"Error|Traceback", tail):
            status = "ERROR - check runs\\solder\\train_full.log"

    if status == "training" and done >= total:
        status = "all epochs done - final evaluation on the test set (a few minutes)"
    secs = [float(r["time"]) for r in rows if r.get("time")]
    per_epoch = (secs[-1] / len(secs)) if secs else None  # 'time' is cumulative seconds
    frac = min(1.0, (done + (in_epoch if status == "training" else 0)) / total)
    left = per_epoch * (total - done - in_epoch) if per_epoch and status == "training" else 0

    os.system("cls" if os.name == "nt" else "clear")
    print("ReVIVE - solder / assembly defect detector training")
    print("Run      :", run.name)
    print("Status   :", status)
    print(f"Epoch    : {done}/{total} finished" + (f"  (epoch {done + 1}: {in_epoch * 100:.0f}% done)" if status == "training" else ""))
    print(f"Progress : {bar(frac)} {frac * 100:.1f}%")
    if per_epoch:
        print(f"Speed    : {per_epoch / 60:.1f} min per epoch")
    if left:
        h, mnt = divmod(int(left // 60), 60)
        print(f"Time left: about {h} h {mnt} min (less if it stops early)")
    if rows:
        print()
        print(f"{'Epoch':>5} {'Precision':>10} {'Recall':>8} {'mAP50':>7} {'mAP50-95':>9}")
        for r in rows[-10:]:
            print(f"{r['epoch']:>5} {float(r['metrics/precision(B)']):>10.3f} {float(r['metrics/recall(B)']):>8.3f} "
                  f"{float(r['metrics/mAP50(B)']):>7.3f} {float(r['metrics/mAP50-95(B)']):>9.3f}")
        best = max(rows, key=lambda r: float(r["metrics/mAP50-95(B)"]))
        print(f"\nBest so far: epoch {best['epoch']}  mAP50 {float(best['metrics/mAP50(B)']):.3f}  "
              f"mAP50-95 {float(best['metrics/mAP50-95(B)']):.3f}")
        print("(scores are on the dataset's validation images, not on Blue Pill boards)")
    return status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--every", type=int, default=30)
    a = ap.parse_args()
    if not a.watch:
        show()
        return
    try:
        while True:
            st = show()
            if st and st.startswith(("FINISHED", "ERROR")):
                break
            print(f"\nRefreshing every {a.every} s - press Ctrl+C to close this viewer (training keeps running).")
            time.sleep(a.every)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
