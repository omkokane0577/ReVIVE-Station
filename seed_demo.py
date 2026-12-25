"""Fill the database with simulated test sessions for a demo (does not need any hardware).

    python seed_demo.py            # adds 20 simulated chips
    python seed_demo.py --n 50
"""
import argparse
import random
import time

from revive import create_app
from revive.runner import Runner
from revive.hw.simulator import SimulatedStation

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=20)
ap.add_argument("--data", default="data/demo")
a = ap.parse_args()

app = create_app(data_dir=a.data)
db = app.extensions["revive_db"]
runner = Runner(db)
profile = db.profile(db.profiles()[0]["profile_id"])
operators = ["Demo Operator 1", "Demo Operator 2", "Demo Operator 3"]
golden = 0
for i in range(a.n):
    scenario = "good" if i < 6 else "random"
    station = SimulatedStation(scenario, speed=60)
    rid = db.create_session(profile_id=profile["profile_id"], part_number=profile["part_number"],
                            operator=random.choice(operators), mode="simulator", scenario=station.scenario,
                            ocr_text="STM32F103\nC8T6", ocr_confidence=round(random.uniform(82, 96), 1))
    state = runner.start(rid, profile, station)
    deadline = time.monotonic() + 60
    while not state.done:
        if time.monotonic() > deadline:
            runner.abort(rid)
            raise TimeoutError(f"Simulation timed out for {rid}")
        time.sleep(0.02)
    s = db.session(rid)
    if s["outcome"] == "PASS" and golden < 5:
        db.set_golden(rid, True)
        golden += 1
    print(rid, s["outcome"])
