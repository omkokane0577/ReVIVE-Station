"""Runs one test session in a background thread and keeps live progress for the web page (report Fig. 6.2)."""
import threading
import time

from .classify import evaluate, gate, classify, reason_for, NOT_RUN, FAIL, OUT_UNABLE, OUT_FAIL
from .hw import StationError


class Session:
    def __init__(self, record_id, profile):
        self.record_id = record_id
        self.profile = profile
        self.steps = {t["name"]: {"label": t.get("label", t["name"]), "status": "PENDING", "value": None,
                                  "unit": t.get("unit")} for t in profile["tests"]}
        self.order = [t["name"] for t in profile["tests"]]
        self.current_step = None
        self.current_ma = None
        self.current_trace = []
        self.log = []
        self.outcome = None
        self.reason = None
        self.done = False
        self.started = time.time()
        self.duration = None
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()

    def snapshot(self):
        with self.lock:
            return {
                "record_id": self.record_id,
                "steps": [{"name": n, **self.steps[n]} for n in self.order],
                "current_step": self.current_step,
                "current_ma": self.current_ma,
                "current_trace": self.current_trace[-40:],
                "log": self.log[-30:],
                "outcome": self.outcome,
                "reason": self.reason,
                "done": self.done,
                "elapsed": round((self.duration if self.done else time.time() - self.started), 1),
            }


class Runner:
    def __init__(self, db):
        self.db = db
        self.sessions = {}
        self._busy = threading.Lock()

    def busy(self):
        return any(not s.done for s in self.sessions.values())

    def get(self, record_id):
        return self.sessions.get(record_id)

    def start(self, record_id, profile, station):
        s = Session(record_id, profile)
        self.sessions[record_id] = s
        threading.Thread(target=self._run, args=(s, station), daemon=True).start()
        return s

    def abort(self, record_id):
        s = self.sessions.get(record_id)
        if s and not s.done:
            s.stop_flag.set()
            return True
        return False

    def _run(self, s, station):
        tests = s.profile["tests"]
        by_name = {t["name"]: t for t in tests}
        raw, statuses, seq = {}, {}, [0]
        stop_outcome = [None]
        trip = [None]  # (milliamps, limit) when the software over-current trip fired

        def log(text):
            with s.lock:
                s.log.append(f"{time.time() - s.started:5.1f}s  {text}")

        def emit(kind, *args):
            if kind == "log":
                log(args[0])
            elif kind == "step":
                with s.lock:
                    s.current_step = args[0]
                    if args[0] in s.steps:
                        s.steps[args[0]]["status"] = "RUNNING"
            elif kind == "current":
                with s.lock:
                    s.current_ma = args[0]
                    s.current_trace.append(round(args[0], 2))
                lim = s.profile.get("current_limit_ma")
                if lim and args[0] > lim and stop_outcome[0] is None:
                    # software trip: stop at once. This backs up, and never replaces, the hardware current limiter.
                    trip[0] = (args[0], lim)
                    stop_outcome[0] = OUT_FAIL
                    log(f"Software trip: {args[0]:.1f} mA > {lim} mA limit – stopping, supply off")
                    station.abort()
            elif kind == "result":
                name, value = args[0], args[1]
                test = by_name.get(name)
                if not test:
                    log(f"Ignoring unknown result {name}")
                    return
                status, num = evaluate(test, value)
                raw[name], statuses[name] = value, status
                seq[0] += 1
                self.db.add_result(s.record_id, seq[0], test, status, value, num)
                with s.lock:
                    s.steps[name].update(status=status, value=value)
                log(f"{test.get('label', name)}: {value} {test.get('unit') or ''} -> {status}")
                g = gate(test, status)
                if g and stop_outcome[0] is None:
                    stop_outcome[0] = g
                    log(f"Stopping sequence ({g}); supply off")
                    station.abort()

        def should_stop():
            return s.stop_flag.is_set() or stop_outcome[0] is not None

        error = None
        try:
            station.run(s.profile, emit, should_stop)
        except StationError as e:
            error = str(e)
            log(f"Station error: {error}")
        except Exception as e:  # keep the station usable whatever happens
            error = f"{type(e).__name__}: {e}"
            log(f"Unexpected error: {error}")

        # an over-current trip during the supply test is that test's (failed) result
        if trip[0] and "supply_current" in by_name and "supply_current" not in statuses:
            t = by_name["supply_current"]
            statuses["supply_current"], raw["supply_current"] = FAIL, f"{trip[0][0]:.1f}"
            seq[0] += 1
            self.db.add_result(s.record_id, seq[0], t, FAIL, raw["supply_current"], trip[0][0])
            with s.lock:
                s.steps["supply_current"].update(status=FAIL, value=raw["supply_current"])

        # tests that never ran
        for t in tests:
            if t["name"] not in statuses:
                statuses[t["name"]] = NOT_RUN
                seq[0] += 1
                self.db.add_result(s.record_id, seq[0], t, NOT_RUN, None, None)
                with s.lock:
                    s.steps[t["name"]]["status"] = NOT_RUN

        if trip[0]:
            outcome, status = OUT_FAIL, "done"
            reason = f"Over-current trip: {trip[0][0]:.1f} mA > {trip[0][1]} mA limit. Supply switched off; no further tests run."
        elif s.stop_flag.is_set():
            outcome, reason, status = OUT_UNABLE, "Aborted by operator before all checks ran.", "aborted"
        elif error:
            outcome, reason, status = OUT_UNABLE, f"Station error: {error}", "done"
        else:
            outcome = classify(tests, statuses)
            reason, status = reason_for(outcome, tests, statuses, raw), "done"
        duration = round(time.time() - s.started, 1)
        self.db.finish_session(s.record_id, outcome, reason, duration, status)
        try:
            self.db.compute_verdict(s.record_id)
        except Exception as e:  # the record itself is already safe; the verdict can be recomputed on view
            log(f"Verdict not computed: {e}")
        with s.lock:
            s.outcome, s.reason, s.duration, s.done, s.current_step = outcome, reason, duration, True, None
        log(f"Result: {outcome}")
