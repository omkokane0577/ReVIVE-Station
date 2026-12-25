# ReVIVE Station

ReVIVE Station helps electronics labs test recovered microcontrollers before reuse. The web app reads chip markings from a photo, guides the operator through electrical and functional tests, and saves each result with a QR code that links to the chip’s test record.

Run the station on a Raspberry Pi 4 with an ESP32-C3 controller, or try the built-in simulator on a PC without test hardware.

ReVIVE stands for *Recovered-chip Vision and Interface Validation Engine*.

This release does not include captured data, screenshots, training datasets, or model weights. Visual defect detection requires separately obtained or trained weights; check the applicable dataset and dependency licenses before use.

## What the station does

- identifies the chip from a photo of its marking (OpenCV + Tesseract OCR) and asks the operator to confirm the part;
- runs the test sequence through the ESP32-C3 RISC-V controller, or through a built-in **simulator** when no hardware is connected;
- shows every step live, with the supply current and a station log;
- classifies the chip as **PASS**, **FAIL** or **UNABLE TO TEST**;
- stores every session and result in **SQLite**;
- generates a **QR code** and a printable 50 × 30 mm label for every chip; scanning the code opens that chip's record page;
- sets current limits from golden (known-good) samples, using µ ± kσ;
- exports all records as CSV.

## 1. Quick start (any PC with Python 3.9+)

```bash
pip install -r requirements.txt
python run.py --host 127.0.0.1  # open http://localhost:5000
```

For a separate demo, run these commands instead. Complete account setup in the browser on first use. Each seed run adds 20 simulated records.

```bash
python seed_demo.py
python run.py --data data/demo --host 127.0.0.1
```

Choose **New test → Select manually → tick the confirmation → Power up and test**. In simulator mode you can pick the kind of chip to simulate: good, shorted, no SWD response, remarked, damaged GPIO, damaged USART or I²C NACK.

## 2. Install on the Raspberry Pi 4

```bash
sudo apt update
sudo apt install -y python3-pip python3-opencv tesseract-ocr
cd ~/revive_station
pip install -r requirements.txt --break-system-packages
python run.py --host 0.0.0.0 --port 5000
```

To start the site automatically at boot:

```bash
sudo cp revive-station.service /etc/systemd/system/
sudo systemctl enable --now revive-station
```

Open `http://<pi-address>:5000` on the operator display. To let phones open scanned QR codes, go to **Settings → Public base URL** and enter the Pi's address on your Wi-Fi, for example `http://192.168.1.50:5000`.

## 3. Connecting the hardware

1. Plug the ESP32-C3 into the Pi over USB. It appears as `/dev/ttyACM0`.
2. Go to **Settings → Default station → Hardware**, set the serial port, and press **Check connection**. It should report `PONG`.
3. Put the USB camera on the stand and set **Camera index** (usually `0`). **Capture from station camera** then grabs the image directly.

### Controller protocol (ESP32-C3 firmware must implement this)

One ASCII line per message, ending in `\n`, at 115200 baud over USB CDC.

| Pi → controller | Meaning |
|---|---|
| `PING` | Reply `PONG <firmware version>` |
| `PROFILE <json>` | Device profile on one line; reply `OK PROFILE` |
| `RUN` | Start the sequence for the loaded profile |
| `ABORT` | Switch the DUT supply off immediately; reply `OK ABORT` |

| Controller → Pi | Meaning |
|---|---|
| `STEP <test_name>` | A test is starting |
| `CURRENT <mA>` | Live INA219 reading (send several during `supply_current`) |
| `RESULT <test_name> <value>` | Raw measured value, e.g. `RESULT swd_device_id 0x410`. `ERROR` means the step could not run |
| `LOG <text>` | Free text shown in the station log |
| `DONE` | Sequence finished and supply off |
| `ERR <message>` | Fatal error; the Pi records UNABLE TO TEST |

The Pi checks every value against the profile limits itself. The controller therefore does not need to know the limits; it only has to measure and report. Test names and expected values are listed in `profiles/stm32f103c8t6.json`.

## 4. How a chip is classified

- **FAIL**: any executed test is outside its limits. Supply over-current stops the sequence immediately.
- **UNABLE TO TEST**: the part was not confirmed, SWD did not respond, the device ID or flash size did not match the profile (possibly a remarked part), or a required test could not run.
- **PASS**: every required test ran and met its limit.

## 5. Adding another MCU family

Copy `profiles/stm32f103c8t6.json`, change the part number, marking patterns, limits and tests, and import it on the **Profiles** page (or drop it in the `profiles/` folder and restart).

## 6. Project layout

```
run.py                     start the web server
seed_demo.py               create simulated demo records
profiles/                  MCU profiles (JSON)
revive/__init__.py         web routes and API
revive/db.py               SQLite schema and queries
revive/runner.py           runs one test session in the background
revive/classify.py         PASS / FAIL / UNABLE rules and golden-sample limits
revive/vision.py           camera capture and OCR pipeline
revive/qr.py               QR code generation
revive/hw/simulator.py     simulated station
revive/hw/serial_link.py   ESP32-C3 controller over USB serial
revive/templates, static   web pages, styles and scripts
tests/                     automated tests (python -m pytest)
data/                      revive.db and captured images (created on first run)
```

## 7. Tests

```bash
python -m pytest -q
```

The tests cover the classification rules, every simulator scenario, the serial protocol against a fake controller, OCR on a synthetic chip image, and the web pages, QR and CSV export. On Windows, pytest skips the serial end-to-end test because it requires a pseudo-terminal. Run the suite on Linux to include that test.

## 8. Visual inspection (Stage I, software only)

**New test → Upload a photo → confirm the part → Inspect photo.** No power is applied. The photo goes through:

1. **Image quality**: the file must decode, be at least 480 px on its short side, in focus and properly exposed.
2. **Solder / assembly defects**: a YOLO26s detector (`models/solder_defects.pt`) finds solder bridges,
   excess or insufficient solder, missing or shifted components, burns and physical damage. Large photos are tiled.

Outcome: **VISUAL FAIL** if a defect is detected; **UNABLE TO INSPECT** if the photo is unusable or the detector
could not run; **VISUAL PASS** only when every check ran and found nothing. The original photo, the annotated photo,
every check and every detection box are stored in SQLite (`visual_inspections`, `visual_findings`) and get a QR record.

A visual PASS is not an electrical test: hidden shorts, damaged silicon or a remarked part cannot be seen in a photo.

### Training the detector

Dataset: *PCB Solder & Assembly Defect Detection* by ParsaVictor,
https://huggingface.co/datasets/ParsaVictor/pcb-solder-defect-detection (research / educational use, 9 classes,
5,209 images, YOLO labels). Unpack `images_and_labels.zip` to `..\datasets\pcb_solder\`, then:

```powershell
.\.venv\Scripts\python.exe tools\train_solder.py --data ..\datasets\pcb_solder\final_solder --base yolo26s.pt
```

The script starts from the official Ultralytics COCO weights, writes `models/solder_defects.pt` and
`models/solder_defects.json` (metrics measured on the dataset's own val/test split) and keeps all plots in `runs/solder/`.
The metrics describe generic assembled PCBs, not STM32 Blue Pill boards.

## License

The original ReVIVE Station code and documentation are available under the [MIT License](LICENSE).

Bundled third-party assets retain their own licenses: [Chart.js](revive/static/vendor/Chart.js-LICENSE.txt), [@kurkle/color](revive/static/vendor/kurkle-color-LICENSE.txt) and [Inter](revive/static/fonts/OFL-Inter.txt). Separately installed dependencies, datasets and model weights are subject to their respective terms.
