"""Train the ReVIVE solder / assembly defect detector and install it into models/.

Dataset : "PCB Solder & Assembly Defect Detection" by ParsaVictor (Hugging Face),
          research / educational use, 9 classes, YOLO format.
Start   : official Ultralytics COCO-pretrained weights (transfer learning, not trained from scratch).

    .venv\\Scripts\\python.exe tools\\train_solder.py --data ..\\datasets\\pcb_solder\\final_solder
    .venv\\Scripts\\python.exe tools\\train_solder.py --data ... --epochs 1 --fraction 0.05   # quick smoke test

Outputs: models/solder_defects.pt, models/solder_defects.json (metadata + measured metrics),
         runs/solder/<name>/ (Ultralytics plots: PR curves, confusion matrix, results.csv).
"""
import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="folder that contains images/ and labels/ (final_solder)")
    ap.add_argument("--base", default="yolo11s.pt", help="Ultralytics pretrained weights to start from")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--imgsz", type=int, default=800)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--patience", type=int, default=15)
    ap.add_argument("--fraction", type=float, default=1.0, help="use part of the training set (smoke tests)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--name", default=None)
    a = ap.parse_args()

    import torch
    from ultralytics import YOLO, __version__ as ul_version

    data_dir = Path(a.data).resolve()
    src = data_dir / "data.yaml"
    names = [l.strip()[2:] for l in src.read_text().splitlines() if l.strip().startswith("- ")]
    yaml_path = ROOT / "runs" / "solder_data.yaml"
    yaml_path.parent.mkdir(parents=True, exist_ok=True)
    yaml_path.write_text(
        f"path: {data_dir.as_posix()}\ntrain: images/train\nval: images/val\ntest: images/test\n"
        f"nc: {len(names)}\nnames:\n" + "".join(f"  - {n}\n" for n in names), encoding="utf-8")

    device = 0 if torch.cuda.is_available() else "cpu"
    name = a.name or f"{Path(a.base).stem}_{a.imgsz}_{datetime.now():%Y%m%d_%H%M}"
    print(f"Training {a.base} on {data_dir} | device={device} | epochs={a.epochs} imgsz={a.imgsz} batch={a.batch}")

    model = YOLO(a.base)
    model.train(data=str(yaml_path), epochs=a.epochs, imgsz=a.imgsz, batch=a.batch, patience=a.patience,
                device=device, workers=a.workers, fraction=a.fraction, project=str(ROOT / "runs" / "solder"),
                name=name, exist_ok=True, seed=0, deterministic=False, plots=True,
                # board photos may be taken in any orientation; no colour flips that break copper / solder appearance
                degrees=0.0, flipud=0.5, fliplr=0.5, mosaic=1.0, close_mosaic=10)

    run_dir = ROOT / "runs" / "solder" / name
    best = run_dir / "weights" / "best.pt"
    trained = YOLO(str(best))

    metrics = {}
    for split in ("val", "test"):
        m = trained.val(data=str(yaml_path), split=split, imgsz=a.imgsz, batch=a.batch, device=device,
                        project=str(run_dir), name=f"eval_{split}", exist_ok=True, plots=True, verbose=False)
        per_class = {}
        for i, cls_idx in enumerate(m.box.ap_class_index):
            per_class[names[int(cls_idx)]] = {
                "precision": round(float(m.box.p[i]), 3), "recall": round(float(m.box.r[i]), 3),
                "mAP50": round(float(m.box.ap50[i]), 3), "mAP50_95": round(float(m.box.ap[i]), 3)}
        metrics[split] = {"precision": round(float(m.box.mp), 3), "recall": round(float(m.box.mr), 3),
                          "mAP50": round(float(m.box.map50), 3), "mAP50_95": round(float(m.box.map), 3),
                          "per_class": per_class,
                          "speed_ms_per_image": {k: round(v, 1) for k, v in m.speed.items()}}
        print(f"[{split}] P={metrics[split]['precision']} R={metrics[split]['recall']} "
              f"mAP50={metrics[split]['mAP50']} mAP50-95={metrics[split]['mAP50_95']}")

    out_dir = ROOT / "models"
    out_dir.mkdir(exist_ok=True)
    if a.fraction >= 1.0:
        shutil.copy2(best, out_dir / "solder_defects.pt")
        target = out_dir / "solder_defects.json"
    else:  # smoke tests never replace the installed model
        target = run_dir / "smoke_test.json"
    info = {
        "name": "ReVIVE solder/assembly defect detector",
        "version": name,
        "base_weights": a.base, "ultralytics": ul_version, "torch": torch.__version__,
        "device": torch.cuda.get_device_name(0) if device == 0 else "cpu",
        "trained_on": datetime.now().isoformat(timespec="seconds"),
        "dataset": {"name": "PCB Solder & Assembly Defect Detection", "author": "ParsaVictor",
                    "url": "https://huggingface.co/datasets/ParsaVictor/pcb-solder-defect-detection",
                    "license": "research, educational and internal engineering use",
                    "classes": names, "fraction_used": a.fraction},
        "hyperparameters": {"epochs": a.epochs, "imgsz": a.imgsz, "batch": a.batch, "patience": a.patience},
        "metrics": metrics,
        "note": "Metrics are measured on the dataset's own val/test splits (generic assembled PCBs). "
                "They are NOT measured on STM32 Blue Pill boards.",
    }
    target.write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(f"Saved {target}")


if __name__ == "__main__":
    main()
