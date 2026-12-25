import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from revive import create_app
from revive.classify import evaluate, classify, suggest_limits
from revive.db import Database
from revive.hw.serial_link import parse_line, SerialStation
from revive.hw.simulator import SimulatedStation
from revive.runner import Runner

PROFILE = json.loads((Path(__file__).parent.parent / "profiles" / "stm32f103c8t6.json").read_text())
TESTS = PROFILE["tests"]
T = {t["name"]: t for t in TESTS}


# ---------------------------------------------------------------- classification
def test_evaluate_range_and_equals():
    assert evaluate(T["supply_current"], "18.6")[0] == "PASS"
    assert evaluate(T["supply_current"], "95.0")[0] == "FAIL"
    assert evaluate(T["swd_device_id"], "0x410")[0] == "PASS"
    assert evaluate(T["swd_device_id"], "0x0410")[0] == "PASS"
    assert evaluate(T["swd_device_id"], "0x414")[0] == "FAIL"
    assert evaluate(T["swd_device_id"], "ERROR")[0] == "ERROR"
    assert evaluate(T["i2c1_ack"], "ack")[0] == "PASS"
    assert evaluate(T["gpio_readback"], "15")[0] == "FAIL"
    assert evaluate(T["gpio_readback"], None)[0] == "NOT_RUN"


def test_classify_rules():
    all_pass = {t["name"]: "PASS" for t in TESTS}
    assert classify(TESTS, all_pass) == "PASS"
    assert classify(TESTS, {**all_pass, "gpio_readback": "FAIL"}) == "FAIL"
    assert classify(TESTS, {**all_pass, "swd_device_id": "FAIL"}) == "UNABLE"      # identity mismatch
    assert classify(TESTS, {**all_pass, "i2c1_ack": "NOT_RUN"}) == "UNABLE"        # never a PASS if a test did not run


def test_suggest_limits():
    s = suggest_limits([18.4, 18.6, 18.5, 18.7, 18.3], 4)
    assert s["n"] == 5 and s["lower"] < 18.3 and s["upper"] > 18.7 and s["cv"] < 2


# ---------------------------------------------------------------- runner + simulator
@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.upsert_profile(PROFILE)
    return d


def run_scenario(db, scenario):
    runner = Runner(db)
    rid = db.create_session(profile_id=PROFILE["profile_id"], part_number=PROFILE["part_number"], operator="t", mode="simulator")
    s = runner.start(rid, PROFILE, SimulatedStation(scenario, speed=50, seed=1))
    for _ in range(500):
        if s.done:
            break
        time.sleep(0.01)
    assert s.done
    return db.session(rid), db.results(rid)


@pytest.mark.parametrize("scenario,outcome", [
    ("good", "PASS"), ("short", "FAIL"), ("no_swd", "UNABLE"), ("remarked", "UNABLE"),
    ("dead_gpio", "FAIL"), ("uart_fail", "FAIL"), ("i2c_nack", "FAIL"),
])
def test_scenarios(db, scenario, outcome):
    sess, results = run_scenario(db, scenario)
    assert sess["outcome"] == outcome, sess["reason"]
    assert len(results) == len(TESTS)                       # every test has a row (run or NOT_RUN)
    if scenario == "short":
        # the supply trips at the first test, nothing else may run
        assert [r["status"] for r in results][1:] == ["NOT_RUN"] * (len(TESTS) - 1)


def test_record_ids_are_sequential(db):
    a = db.create_session(profile_id="x", operator="t")
    b = db.create_session(profile_id="x", operator="t")
    assert int(b.split("-")[-1]) == int(a.split("-")[-1]) + 1


# ---------------------------------------------------------------- serial protocol
def test_parse_line():
    assert parse_line("STEP gpio_readback") == ("step", "gpio_readback")
    assert parse_line("CURRENT 18.6") == ("current", 18.6)
    assert parse_line("RESULT swd_device_id 0x410") == ("result", "swd_device_id", "0x410")
    assert parse_line("RESULT swd_device_id PASS 0x410") == ("result", "swd_device_id", "0x410")
    assert parse_line("DONE PASS") == ("done", "PASS")
    assert parse_line("") is None


def fake_controller(fd, values):
    """Minimal stand-in for the ESP32-C3 firmware on a pseudo-terminal."""
    buf = b""
    while True:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            return
        if not chunk:
            return
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            cmd = line.decode().strip()
            if cmd.startswith("PROFILE"):
                os.write(fd, b"OK PROFILE\n")
            elif cmd == "RUN":
                for name, v in values:
                    os.write(fd, f"STEP {name}\n".encode())
                    if name == "supply_current":
                        os.write(fd, f"CURRENT {v}\n".encode())
                    os.write(fd, f"RESULT {name} {v}\n".encode())
                os.write(fd, b"DONE\n")
            elif cmd == "ABORT":
                os.write(fd, b"OK ABORT\n")


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals (pty) are not available on Windows")
def test_serial_station_end_to_end(db):
    import pty
    master, slave = pty.openpty()
    import tty
    tty.setraw(slave)
    values = [("supply_current", "18.4"), ("swd_device_id", "0x410"), ("flash_size", "64"), ("firmware_load", "OK"),
              ("gpio_readback", "16"), ("usart1_loopback", "0"), ("spi1_transfer", "0"), ("i2c1_ack", "ACK")]
    threading.Thread(target=fake_controller, args=(master, values), daemon=True).start()
    runner = Runner(db)
    rid = db.create_session(profile_id=PROFILE["profile_id"], part_number=PROFILE["part_number"], operator="t", mode="hardware")
    s = runner.start(rid, PROFILE, SerialStation(os.ttyname(slave), 115200, timeout_s=10))
    for _ in range(500):
        if s.done:
            break
        time.sleep(0.02)
    assert s.done and db.session(rid)["outcome"] == "PASS", db.session(rid)["reason"]


# ---------------------------------------------------------------- OCR
def test_ocr_on_synthetic_chip():
    cv2 = pytest.importorskip("cv2")
    import numpy as np
    from revive import vision
    if not vision.TESSERACT:
        pytest.skip("tesseract not installed")
    img = np.full((720, 960, 3), 200, np.uint8)
    cv2.rectangle(img, (230, 110), (730, 610), (40, 40, 40), -1)
    for i, t in enumerate(["STM32F103", "C8T6", "991KA 93"]):
        cv2.putText(img, t, (285, 300 + i * 70), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (215, 215, 215), 4, cv2.LINE_AA)
    cv2.circle(img, (290, 560), 16, (90, 90, 90), -1)
    img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)  # chip placed rotated in the socket
    ok, buf = cv2.imencode(".jpg", img)
    res = vision.identify(buf.tobytes(), [PROFILE])
    assert res["available"]
    assert res["candidates"][0]["part_number"] == "STM32F103C8T6"
    assert res["candidates"][0]["score"] >= 80, res


@pytest.mark.parametrize("text,ok", [
    ("STM32F103\nC8T6\n991KA 93", True),
    ("STM32\nF103C8T6", True),          # marking split over two lines
    ("HSTM3F103\nC8TG", True),          # typical OCR slips
    ("STM32F103\nR6T6\n2207T 93", False),
    ("STM32F103\nCBT6", False),         # 128 KB version
    ("STM32F103\nC6T6", False),         # 32 KB version
    ("STM32F103", False),               # part code not read
    ("STM32F401\nCCU6", False),
    ("GD32F103\nC8T6", False),          # clones
    ("CKS32F103\nC8T6", False),
    ("CS32F103\nC8T6", False),
    ("APM32F103\nC8T6", False),
    ("", False),
])
def test_marking_match_needs_family_and_part_code(text, ok):
    from revive import vision
    c = vision.match_candidates(text, [PROFILE])[0]
    assert (c["score"] >= vision.MIN_MATCH) is ok, c


def _login(app, role="admin", username="tester"):
    """Create an account and return a test client that is logged in with it."""
    from revive.auth import hash_password
    db = app.extensions["revive_db"]
    if not db.user_login_row(username):
        db.create_user(username, "Test " + role, hash_password("correct-horse-1"), role)
    c = app.test_client()
    r = c.post("/login", data={"username": username, "password": "correct-horse-1"})
    assert r.status_code == 302, r.status_code
    return c


# ---------------------------------------------------------------- web routes
def test_web_flow(tmp_path):
    app = create_app(data_dir=tmp_path)
    app.extensions["revive_db"].set_settings({"sim_speed": "50", "allow_simulator": "1"})
    c = _login(app)
    # the backend refuses to power a chip whose part number was not confirmed
    r = c.post("/api/sessions", json={"profile_id": PROFILE["profile_id"], "operator": "Om", "mode": "simulator", "scenario": "good"})
    assert r.status_code == 400
    r = c.post("/api/sessions", json={"profile_id": PROFILE["profile_id"], "operator": "Om", "mode": "simulator",
                                      "scenario": "good", "confirmed": True})
    assert r.status_code == 200
    rid = r.get_json()["record_id"]
    for _ in range(300):
        d = c.get(f"/api/sessions/{rid}").get_json()
        if d["done"]:
            break
        time.sleep(0.02)
    assert d["outcome"] == "PASS"
    page = c.get(f"/r/{rid}").get_data(as_text=True)
    assert "<svg" in page and rid in page and "PASS" in page
    assert c.get(f"/r/{rid}/label").status_code == 200
    assert c.get(f"/r/{rid}/qr.png").data[:4] == b"\x89PNG"
    assert rid in c.get("/export/sessions.csv").get_data(as_text=True)
    r = c.post("/api/sessions", json={"profile_id": PROFILE["profile_id"], "operator": "Om", "unable": True})
    assert c.get(f"/api/sessions/{r.get_json()['record_id']}").get_json()["outcome"] == "UNABLE"
    for u in ["/", "/test/new", "/history?outcome=PASS", "/profiles", "/settings"]:
        assert c.get(u).status_code == 200


def test_classify_rejects_empty_or_duplicate_tests():
    assert classify([], {}) == "UNABLE"
    assert classify([T["i2c1_ack"], T["i2c1_ack"]], {"i2c1_ack": "PASS"}) == "UNABLE"


# ---------------------------------------------------------------- visual inspection
def _board_photo(blur=False, dark=False):
    """Synthetic, sharp board-like photo (used only to exercise the pipeline, never to measure accuracy)."""
    cv2 = pytest.importorskip("cv2")
    import numpy as np
    rng = np.random.default_rng(0)
    img = np.full((900, 1200, 3), (60, 110, 40), np.uint8)
    for _ in range(120):
        x, y = int(rng.integers(0, 1150)), int(rng.integers(0, 850))
        cv2.rectangle(img, (x, y), (x + 40, y + 20), (200, 200, 200), -1)
    if blur:
        img = cv2.GaussianBlur(img, (61, 61), 30)
    if dark:
        img = (img * 0.1).astype(np.uint8)
    return cv2.imencode(".jpg", img)[1].tobytes()


def test_inspection_rules():
    from revive import inspection as vi
    pytest.importorskip("cv2")
    assert vi.inspect(b"not an image")["outcome"] == "UNABLE"
    assert vi.inspect(_board_photo(blur=True))["outcome"] == "UNABLE"
    assert vi.inspect(_board_photo(dark=True))["outcome"] == "UNABLE"
    q = lambda st: {"check": "image_quality", "status": st}
    s = lambda st: {"check": "solder_defects", "status": st}
    assert vi.outcome_of([q("PASS"), s("PASS")]) == "PASS"
    assert vi.outcome_of([q("PASS"), s("FAIL")]) == "FAIL"
    assert vi.outcome_of([q("PASS"), s("NOT_RUN")]) == "UNABLE"     # missing model is never a PASS
    assert vi.outcome_of([q("PASS"), s("ERROR")]) == "UNABLE"
    assert vi.outcome_of([q("FAIL"), s("PASS")]) == "UNABLE"


def test_inspection_without_model(monkeypatch):
    from revive import inspection as vi
    pytest.importorskip("cv2")
    monkeypatch.setattr(vi, "MODEL_PATH", Path("does_not_exist.pt"))
    r = vi.inspect(_board_photo())
    assert r["outcome"] == "UNABLE"
    assert [f["status"] for f in r["findings"]] == ["PASS", "NOT_RUN"]


def test_visual_web_flow(tmp_path, monkeypatch):
    from revive import inspection as vi
    pytest.importorskip("cv2")
    monkeypatch.setattr(vi, "MODEL_PATH", Path("does_not_exist.pt"))
    app = create_app(data_dir=tmp_path)
    c = _login(app)
    import io
    assert c.post("/api/identify", data={"image": (io.BytesIO(b"junk"), "x.jpg")}).status_code == 400
    tok = c.post("/api/identify", data={"image": (io.BytesIO(_board_photo()), "b.jpg")}).get_json()["image_token"]
    body = {"profile_id": PROFILE["profile_id"], "image_token": tok, "operator": "Om"}
    assert c.post("/api/inspect", json=body).status_code == 400                  # not confirmed
    r = c.post("/api/inspect", json={**body, "confirmed": True}).get_json()
    assert r["outcome"] == "UNABLE"
    page = c.get(r["url"]).get_data(as_text=True)
    assert "UNABLE TO INSPECT" in page and "<svg" in page and "Visual inspection" in page
    assert c.get(f"/r/{r['record_id']}/image").status_code == 200


# ---------------------------------------------------------------- reuse verdict rules
from revive import verdict as V, rings as RG


def _sess(mode, outcome, reason=""):
    return {"record_id": "RV-T", "mode": mode, "outcome": outcome, "reason": reason, "status": "done"}


def _res(statuses, values=None):
    values = values or {}
    out = []
    for t in TESTS:
        st = statuses.get(t["name"], "PASS")
        out.append({"test_name": t["name"], "label": t["label"], "status": st, "unit": t.get("unit"),
                    "measured_value": values.get(t["name"], "1" if st != "NOT_RUN" else None),
                    "numeric_value": None, "expected": t.get("expected"),
                    "lower_limit": t.get("lower"), "upper_limit": t.get("upper")})
    return out


def _vi(outcome, classes=()):
    return {"outcome": outcome, "model": "solder_defects.pt", "detections": [
        {"name": c, "label": c, "confidence": 0.8, "x1": 1, "y1": 2, "x2": 3, "y2": 4} for c in classes],
        "checks": [{"name": "image_quality", "label": "Image quality", "status": "FAIL" if outcome == "UNABLE" else "PASS",
                    "detail": "too dark" if outcome == "UNABLE" else ""}]}


def test_verdict_recommended_needs_real_hardware_for_high_confidence():
    v = V.compute(_sess("hardware", "PASS"), _res({}), None, (_sess("visual", "PASS"), _vi("PASS")))
    assert (v["verdict"], v["confidence"], v["simulated"]) == ("RECOMMENDED", "High", False)
    v = V.compute(_sess("simulator", "PASS"), _res({}), None, (_sess("visual", "PASS"), _vi("PASS")))
    assert (v["verdict"], v["confidence"], v["simulated"]) == ("RECOMMENDED", "Low", True)   # simulated: never High
    assert any("SIMULATED" in b for b in v["based_on"])


def test_verdict_rework_only_for_repairable_visual_faults():
    v = V.compute(_sess("visual", "FAIL"), [], _vi("FAIL", ["solder_bridge", "excess_solder"]))
    assert v["verdict"] == "REWORK" and v["confidence"] == "Low"
    assert all(f["action"] and f["meaning"] and f["affects"] for f in v["faults"])


def test_verdict_reject_rules():
    assert V.compute(_sess("visual", "FAIL"), [], _vi("FAIL", ["burn"]))["verdict"] == "REJECT"
    assert V.compute(_sess("visual", "FAIL"), [], _vi("FAIL", ["solder_bridge", "physical_damage"]))["verdict"] == "REJECT"
    v = V.compute(_sess("hardware", "FAIL"), _res({"gpio_readback": "FAIL"}, {"gpio_readback": "14"}), None)
    assert v["verdict"] == "REJECT" and v["confidence"] == "Medium"
    v = V.compute(_sess("hardware", "UNABLE"), _res({"swd_device_id": "FAIL", **{t["name"]: "NOT_RUN" for t in TESTS[2:]}},
                                                     {"swd_device_id": "0x414"}), None)
    assert v["verdict"] == "REJECT"                                                   # identity mismatch
    v = V.compute(_sess("simulator", "FAIL", "Over-current trip: 95.0 mA > 50 mA limit."),
                  _res({"supply_current": "FAIL", **{t["name"]: "NOT_RUN" for t in TESTS[1:]}}), None)
    assert v["verdict"] == "REJECT" and any(f["key"] == "_overcurrent" for f in v["faults"])


def test_verdict_cannot_decide():
    assert V.compute(_sess("visual", "UNABLE"), [], _vi("UNABLE"))["verdict"] == "UNDECIDED"       # unusable photo
    assert V.compute(_sess("visual", "PASS"), [], _vi("PASS"))["verdict"] == "UNDECIDED"           # electrical not run
    v = V.compute(_sess("simulator", "UNABLE"), _res({"swd_device_id": "ERROR", **{t["name"]: "NOT_RUN" for t in TESTS[2:]}}), None)
    assert v["verdict"] == "UNDECIDED" and v["confidence"] == "Low"
    assert V.compute(_sess("none", "UNABLE"), [], None)["verdict"] == "UNDECIDED"
    for case in [V.compute(_sess("visual", "FAIL"), [], _vi("FAIL", ["burn"]))]:
        assert "%" not in case["text"] and case["confidence"] in ("Low", "Medium", "High")


def test_overcurrent_trip_stops_immediately_and_fails(db):
    sess, results = run_scenario(db, "short")
    assert sess["outcome"] == "FAIL" and sess["reason"].startswith("Over-current trip"), sess["reason"]
    st = {r["test_name"]: r["status"] for r in results}
    assert st["supply_current"] == "FAIL" and all(v == "NOT_RUN" for k, v in st.items() if k != "supply_current")
    v = db.verdict(sess["record_id"])
    assert v["verdict"] == "REJECT" and v["simulated"] and v["confidence"] == "Low"


def test_rings_no_data_is_not_failure(db):
    sess, results = run_scenario(db, "short")
    r = {x["key"]: x for x in RG.for_record(sess, results, None, {})}
    assert (r["tests"]["num"], r["tests"]["den"]) == (0, 1)             # only the supply test ran
    assert r["gpio"]["state"] == "nodata" and r["periph"]["state"] == "nodata" and r["visual"]["state"] == "nodata"
    sess, results = run_scenario(db, "dead_gpio")
    r = {x["key"]: x for x in RG.for_record(sess, results, None, {"ring_green_min": "100", "ring_amber_min": "70"})}
    assert r["gpio"]["den"] == 16 and r["gpio"]["num"] < 16 and r["gpio"]["state"] == "warn"
    assert RG.state_for(100, (100, 70)) == "ok" and RG.state_for(69.9, (100, 70)) == "bad" and RG.state_for(None, (100, 70)) == "nodata"


def test_old_records_get_verdicts_without_changes(tmp_path):
    d = Database(tmp_path / "old.db")
    d.upsert_profile(PROFILE)
    rid = d.create_session(profile_id=PROFILE["profile_id"], part_number=PROFILE["part_number"], operator="o",
                           outcome="PASS", status="done", mode="simulator")
    d.finish_session(rid, "PASS", "ok", 1.0)
    with d.connect() as c:
        c.execute("DELETE FROM reuse_verdicts")
    before = d.session(rid)
    assert d.backfill_verdicts() == 1 and d.verdict(rid)["verdict"] in V.VERDICT_TEXT
    assert {k: v for k, v in d.session(rid).items()} == before


def test_linked_flow_mobile_and_pages(tmp_path, monkeypatch):
    from revive import inspection as vi
    pytest.importorskip("cv2")
    monkeypatch.setattr(vi, "MODEL_PATH", Path("does_not_exist.pt"))
    app = create_app(data_dir=tmp_path)
    app.extensions["revive_db"].set_settings({"sim_speed": "50", "allow_simulator": "1"})
    c = _login(app)
    import io
    tok = c.post("/api/identify", data={"image": (io.BytesIO(_board_photo()), "b.jpg")}).get_json()["image_token"]
    r = c.post("/api/inspect", json={"profile_id": PROFILE["profile_id"], "image_token": tok, "confirmed": True}).get_json()
    assert r["verdict"]["verdict"] == "UNDECIDED" and "faults" in r["verdict"]
    vrid = r["record_id"]
    s = c.post("/api/sessions", json={"profile_id": PROFILE["profile_id"], "mode": "simulator", "scenario": "good",
                                      "confirmed": True, "visual_record_id": vrid}).get_json()
    for _ in range(300):
        if c.get(f"/api/sessions/{s['record_id']}").get_json()["done"]:
            break
        time.sleep(0.02)
    db_ = app.extensions["revive_db"]
    assert db_.session(s["record_id"])["linked_record"] == vrid
    v = c.get(f"/api/records/{s['record_id']}/verdict").get_json()
    assert any("Visual" in b for b in v["based_on"]) and v["confidence"] == "Low"       # simulated stays Low
    phone = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"}
    page = c.get(f"/r/{s['record_id']}", headers=phone).get_data(as_text=True)
    assert "m-hero" in page and "viewport-fit=cover" in page and "SIMULATED" in page
    assert "sidebar" in c.get(f"/r/{s['record_id']}?view=full", headers=phone).get_data(as_text=True)
    assert "Reuse verdict" in c.get(f"/r/{s['record_id']}").get_data(as_text=True)
    nf = c.get("/r/RV-0000-999999")
    assert nf.status_code == 404 and "Record not found" in nf.get_data(as_text=True)
    assert c.get(f"/r/{vrid}/image?w=320").status_code == 200
    for u in ["/analytics", "/help", "/report", f"/r/{vrid}/report", "/manifest.webmanifest", "/api/dashboard"]:
        assert c.get(u).status_code == 200, u
    c.post("/settings", data={"ring_green_min": "250", "ring_amber_min": "x"})
    assert db_.settings()["ring_green_min"] == "100"


def test_simulator_off_by_default_creates_no_fake_records(tmp_path):
    app = create_app(data_dir=tmp_path)
    c = _login(app)
    r = c.post("/api/sessions", json={"profile_id": PROFILE["profile_id"], "mode": "simulator",
                                      "scenario": "good", "confirmed": True})
    assert r.status_code == 400 and "simulator is turned off" in r.get_json()["error"]
    with app.extensions["revive_db"].connect() as con:
        assert con.execute("SELECT COUNT(*) FROM test_sessions").fetchone()[0] == 0
    page = c.get("/test/new").get_data(as_text=True)
    assert 'value="simulator"' not in page
    # switching it on in Settings brings the option back, and switching it off moves the station back to hardware
    c.post("/settings", data={"station_mode": "simulator", "allow_simulator_on": "1"})
    assert 'value="simulator"' in c.get("/test/new").get_data(as_text=True)
    c.post("/settings", data={"station_mode": "simulator"})
    s = app.extensions["revive_db"].settings()
    assert s["allow_simulator"] == "0" and s["station_mode"] == "hardware"


def test_login_roles_and_public_qr_page(tmp_path):
    from revive.auth import hash_password
    app = create_app(data_dir=tmp_path)
    db = app.extensions["revive_db"]
    anon = app.test_client()
    # no account yet: everything goes to first-run setup, which only works on the station itself
    assert anon.get("/").headers["Location"].endswith("/setup")
    assert anon.get("/setup", environ_base={"REMOTE_ADDR": "192.168.1.50"}).status_code == 403
    r = anon.post("/setup", data={"username": "admin1", "display_name": "Station Admin",
                                  "password": "short", "confirm": "short"})
    assert r.status_code == 400 and db.user_count() == 0
    r = anon.post("/setup", data={"username": "admin1", "display_name": "Station Admin",
                                  "password": "long-enough-1", "confirm": "long-enough-1"})
    assert r.status_code == 302 and db.user_count() == 1
    row = db.user_login_row("admin1")
    assert row["role"] == "admin" and "long-enough-1" not in row["password_hash"]
    assert anon.get("/setup").status_code == 302  # setup is closed once an account exists
    # logged-out visitors: pages need a login, the API answers 401
    out = app.test_client()
    assert "/login" in out.get("/settings").headers["Location"]
    assert out.post("/api/sessions", json={}).status_code == 401
    # wrong password is refused, and 5 wrong tries lock the account for a minute
    for _ in range(5):
        assert out.post("/login", data={"username": "admin1", "password": "nope-nope"}).status_code == 401
    assert "Too many" in out.post("/login", data={"username": "admin1", "password": "long-enough-1"}).get_data(as_text=True)
    # an open redirect after login is not followed
    db.create_user("op1", "Op One", hash_password("operator-pw-1"), "operator")
    op = app.test_client()
    r = op.post("/login", data={"username": "op1", "password": "operator-pw-1", "next": "//evil.example/x"})
    assert r.headers["Location"] == "/"
    # operators run tests but cannot open admin pages
    assert op.get("/test/new").status_code == 200
    for url in ("/settings", "/admin/users"):
        assert op.get(url).status_code == 403
    assert op.post("/profiles/stm32f103c8t6/apply-limits", data={"test": "x"}).status_code == 403
    # the operator name on a record comes from the login, not from what the browser sends
    db.set_settings({"allow_simulator": "1", "sim_speed": "50"})
    r = op.post("/api/sessions", json={"profile_id": PROFILE["profile_id"], "operator": "Someone Else",
                                       "mode": "simulator", "scenario": "good", "confirmed": True})
    rid = r.get_json()["record_id"]
    import time
    for _ in range(500):
        if not app.extensions["revive_runner"].busy():
            break
        time.sleep(0.02)
    assert db.session(rid)["operator"] == "Op One"
    # the QR record page stays public and read-only; the full desktop record needs a login
    assert out.get(f"/r/{rid}").status_code == 200
    assert out.get(f"/r/{rid}/report").status_code == 200
    assert "/login" in out.get(f"/r/{rid}?view=full").headers["Location"]
    assert out.post(f"/r/{rid}/notes", data={"notes": "x"}).status_code == 302
    assert (db.session(rid)["notes"] or "") == ""
    # an admin can disable an account, and that ends its login at once
    adm = _login(app, "admin", "admin2")
    assert adm.post(f"/admin/users/{db.user_login_row('op1')['user_id']}", data={"action": "toggle"}).status_code == 302
    assert "/login" in op.get("/test/new").headers["Location"]
    # the last admin cannot be disabled or demoted
    a1 = db.user_login_row("admin1")["user_id"]
    adm.post(f"/admin/users/{db.user_login_row('admin2')['user_id']}", data={"action": "role", "role": "operator"})
    assert db.user_count(admins_only=True) == 2  # own role cannot be changed
    adm.post(f"/admin/users/{a1}", data={"action": "toggle"})
    assert db.user_count(admins_only=True) == 1
    r = adm.post(f"/admin/users/{db.user_login_row('admin2')['user_id']}", data={"action": "toggle"})
    assert db.user_count(admins_only=True) == 1


# ---------------------------------------------------------------- recycle bin
def test_recycle_bin(tmp_path):
    from revive.auth import hash_password
    app = create_app(data_dir=tmp_path)
    c = _login(app)
    d = app.extensions["revive_db"]
    pid = PROFILE["profile_id"]

    def photo_record(outcome, **kw):
        rid = d.create_session(profile_id=pid, part_number="STM32F103C8T6", operator="t", mode="visual", outcome=outcome, status="done")
        res = {"outcome": outcome, "reason": "", "findings": [], "detections": [] if outcome == "PASS" else
               [{"class": "burn_mark", "label": "Burn mark", "confidence": .9, "box": [1, 1, 9, 9]}]}
        d.save_inspection(rid, res, .25, False)
        d.compute_verdict(rid)
        (tmp_path / "images" / f"{rid}.jpg").write_bytes(b"jpeg")
        return rid
    a, b = photo_record("PASS"), photo_record("FAIL")
    anon = app.test_client()
    assert anon.get(f"/r/{b}").status_code == 200 and d.stats()["top_failures"]

    # only admins may delete, restore, erase or look into the bin
    d.create_user("op1", "Op", hash_password("operator-pw-1"), "operator")
    op = app.test_client()
    op.post("/login", data={"username": "op1", "password": "operator-pw-1"})
    for url in ("/records/trash", "/records/restore", "/records/purge"):
        assert op.post(url, data={"rid": b}).status_code == 403
    assert op.get("/recycle-bin").status_code == 403
    assert "Delete selected" not in op.get("/history").get_data(as_text=True)
    assert "/login" in anon.post("/records/trash", data={"rid": b}).headers["Location"]
    # a record must be in the bin before it can be erased
    c.post("/records/purge", data={"rid": b})
    assert d.session(b)

    # delete: gone from lists, counts, exports and the public page, but nothing is erased
    c.post("/records/trash", data={"rid": b})
    assert b not in c.get("/history").get_data(as_text=True).split("<main")[1].split("<table")[1]
    assert b not in c.get("/export/sessions.csv").get_data(as_text=True)
    st, dash = d.stats(), d.dashboard()
    assert (st["total"], st["fail"], st["today"], st["top_failures"]) == (1, 0, 1, [])
    assert sum(dash["verdicts"].values()) == 1 and dash["alarms"] == 0 and dash["modes"] == {"visual": 1}
    assert b in c.get("/recycle-bin").get_data(as_text=True)
    for u in (f"/r/{b}", f"/r/{b}/image", f"/r/{b}/report", f"/r/{b}/qr.png"):
        assert anon.get(u).status_code == 404, u
    assert op.get(f"/r/{b}").status_code == 404
    assert "is in the recycle bin" in c.get(f"/r/{b}").get_data(as_text=True)
    assert c.post(f"/r/{b}/notes", data={"notes": "x"}).status_code == 404

    # restore brings everything back
    c.post("/records/restore", data={"rid": b})
    assert d.stats()["fail"] == 1 and len(d.inspection(b)["detections"]) == 1 and anon.get(f"/r/{b}").status_code == 200

    # a photo record that a kept electrical record uses stays visible there and cannot be erased
    e = d.create_session(profile_id=pid, part_number="x", operator="t", mode="hardware", outcome="PASS", status="done", linked_record=a)
    c.post("/records/trash", data={"rid": a})
    assert anon.get(f"/r/{a}/image").status_code == 200
    c.post("/records/purge", data={"rid": a})
    assert d.session(a)

    # erase for good: rows and photos go, and the record number is never given to another chip
    c.post("/records/trash", data={"rid": [a, b, e]})
    c.post("/records/purge", data={"rid": [a, b, e]})
    assert not d.trashed() and not d.session(b) and not (tmp_path / "images" / f"{b}.jpg").exists()
    with d.connect() as con:
        for t in ("test_sessions", "visual_findings", "visual_inspections", "reuse_verdicts"):
            assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0
    assert int(d.next_record_id()[-6:]) == int(e[-6:]) + 1


def test_photo_viewer_is_wired_up(tmp_path, monkeypatch):
    import io
    from revive import inspection as vi
    pytest.importorskip("cv2")
    monkeypatch.setattr(vi, "MODEL_PATH", Path("does_not_exist.pt"))
    c = _login(create_app(data_dir=tmp_path))
    assert "data-zoom" in c.get("/test/new").get_data(as_text=True)
    tok = c.post("/api/identify", data={"image": (io.BytesIO(_board_photo()), "b.jpg")}).get_json()["image_token"]
    rid = c.post("/api/inspect", json={"profile_id": PROFILE["profile_id"], "image_token": tok, "confirmed": True}).get_json()["record_id"]
    for url in (f"/r/{rid}", f"/r/{rid}?m=1"):
        page = c.get(url).get_data(as_text=True)
        assert "js/photo_viewer.js" in page
        for link in __import__("re").findall(r'data-zoom="([^"]+)"', page):
            assert c.get(link).mimetype == "image/jpeg"
    assert f'data-zoom="/r/{rid}/image"' in c.get(f"/r/{rid}").get_data(as_text=True)
