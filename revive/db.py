"""SQLite storage for profiles, test sessions and test results (schema from report Table 6.3)."""
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS mcu_profiles (
    profile_id      TEXT PRIMARY KEY,
    part_number     TEXT NOT NULL,
    package         TEXT,
    vdd             REAL,
    current_limit   REAL,
    tests           TEXT NOT NULL,      -- JSON list of test definitions
    data            TEXT NOT NULL       -- full profile JSON
);
CREATE TABLE IF NOT EXISTS test_sessions (
    record_id       TEXT PRIMARY KEY,
    profile_id      TEXT,
    part_number     TEXT,
    timestamp       TEXT NOT NULL,
    finished_at     TEXT,
    operator        TEXT,
    outcome         TEXT,               -- PASS / FAIL / UNABLE
    status          TEXT NOT NULL,      -- running / done / aborted
    reason          TEXT,
    duration_s      REAL,
    mode            TEXT,               -- simulator / hardware / none
    scenario        TEXT,
    ocr_text        TEXT,
    ocr_confidence  REAL,
    golden          INTEGER DEFAULT 0,
    notes           TEXT
);
CREATE TABLE IF NOT EXISTS test_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id       TEXT NOT NULL REFERENCES test_sessions(record_id),
    seq             INTEGER,
    test_name       TEXT NOT NULL,
    label           TEXT,
    status          TEXT NOT NULL,      -- PASS / FAIL / NOT_RUN / ERROR
    measured_value  TEXT,
    numeric_value   REAL,
    unit            TEXT,
    lower_limit     REAL,
    upper_limit     REAL,
    expected        TEXT,
    timestamp       TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS visual_inspections (
    record_id       TEXT PRIMARY KEY REFERENCES test_sessions(record_id),
    outcome         TEXT NOT NULL,      -- PASS / FAIL / UNABLE (visual only)
    reason          TEXT,
    model           TEXT,
    model_version   TEXT,
    confidence_min  REAL,
    image_width     INTEGER,
    image_height    INTEGER,
    sharpness       REAL,
    brightness      REAL,
    inference_ms    REAL,
    total_ms        REAL,
    annotated       INTEGER DEFAULT 0,
    timestamp       TEXT
);
CREATE TABLE IF NOT EXISTS visual_findings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id       TEXT NOT NULL REFERENCES test_sessions(record_id),
    kind            TEXT NOT NULL,      -- check / detection
    name            TEXT NOT NULL,      -- check name or detected class
    label           TEXT,
    status          TEXT,               -- PASS / FAIL / NOT_RUN / ERROR (checks only)
    confidence      REAL,
    x1 INTEGER, y1 INTEGER, x2 INTEGER, y2 INTEGER,
    detail          TEXT
);
CREATE TABLE IF NOT EXISTS reuse_verdicts (
    record_id       TEXT PRIMARY KEY REFERENCES test_sessions(record_id),
    verdict         TEXT NOT NULL,      -- RECOMMENDED / REWORK / REJECT / UNDECIDED
    confidence      TEXT NOT NULL,      -- High / Medium / Low (amount of evidence, not a probability)
    simulated       INTEGER DEFAULT 0,
    based_on        TEXT,               -- JSON list
    missing         TEXT,               -- JSON list
    reasons         TEXT,               -- JSON list
    faults          TEXT,               -- JSON list of explained faults
    computed_at     TEXT
);
CREATE TABLE IF NOT EXISTS users (
    user_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name    TEXT NOT NULL,
    password_hash   TEXT NOT NULL,      -- werkzeug scrypt hash, never the password itself
    role            TEXT NOT NULL DEFAULT 'operator',   -- admin / operator
    active          INTEGER NOT NULL DEFAULT 1,
    session_ver     INTEGER NOT NULL DEFAULT 1,         -- bumped on password reset / disable: old logins end
    created_at      TEXT,
    last_login      TEXT
);
CREATE INDEX IF NOT EXISTS idx_results_record ON test_results(record_id);
CREATE INDEX IF NOT EXISTS idx_findings_record ON visual_findings(record_id);
CREATE INDEX IF NOT EXISTS idx_sessions_time ON test_sessions(timestamp);
"""

DEFAULT_SETTINGS = {
    "station_mode": "hardware",       # simulator | hardware
    "allow_simulator": "0",           # 1 = simulator may be used for demos (creates SIMULATED records)
    "serial_port": "/dev/ttyACM0",
    "serial_baud": "115200",
    "camera_index": "0",
    "base_url": "",                   # e.g. http://revive.local:5000 ; empty = use request host
    "calibration_k": "4",
    "sim_speed": "1.0",
    "visual_conf": "0.25",            # minimum detector confidence for a visual defect
    "ring_green_min": "100",          # health ring is green at or above this % working
    "ring_amber_min": "70",           # amber at or above this %, red below
}


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self.connect() as c:
            c.executescript(SCHEMA)
            cols = {r["name"] for r in c.execute("PRAGMA table_info(test_sessions)")}
            if "linked_record" not in cols:  # additive migration: electrical test -> visual record it came from
                c.execute("ALTER TABLE test_sessions ADD COLUMN linked_record TEXT")
            for col in ("deleted_at", "deleted_by"):  # recycle bin: a deleted record keeps all its data until purged
                if col not in cols:
                    c.execute(f"ALTER TABLE test_sessions ADD COLUMN {col} TEXT")
            for k, v in DEFAULT_SETTINGS.items():
                c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    # ---------- users ----------
    USER_COLS = "user_id, username, display_name, role, active, session_ver, created_at, last_login"

    def user_count(self, admins_only=False):
        with self.connect() as c:
            q = "SELECT COUNT(*) FROM users" + (" WHERE role='admin' AND active=1" if admins_only else "")
            return c.execute(q).fetchone()[0]

    def users(self):
        with self.connect() as c:
            return [dict(r) for r in c.execute(f"SELECT {self.USER_COLS} FROM users ORDER BY role, username")]

    def user(self, uid):
        with self.connect() as c:
            r = c.execute(f"SELECT {self.USER_COLS} FROM users WHERE user_id=?", (uid,)).fetchone()
            return dict(r) if r else None

    def user_login_row(self, username):
        """Full row including the password hash: only for checking a login."""
        with self.connect() as c:
            r = c.execute("SELECT * FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
            return dict(r) if r else None

    def create_user(self, username, display_name, password_hash, role="operator"):
        with self.connect() as c:
            cur = c.execute("INSERT INTO users(username, display_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
                            (username.strip(), display_name.strip(), password_hash, role, now_iso()))
            return cur.lastrowid

    def update_user(self, uid, **f):
        allowed = {"display_name", "password_hash", "role", "active"}
        f = {k: v for k, v in f.items() if k in allowed}
        if not f:
            return
        sets = ", ".join(f"{k}=?" for k in f)
        bump = ", session_ver=session_ver+1" if ("password_hash" in f or f.get("active") == 0 or "role" in f) else ""
        with self.connect() as c:
            c.execute(f"UPDATE users SET {sets}{bump} WHERE user_id=?", (*f.values(), uid))

    def touch_login(self, uid):
        with self.connect() as c:
            c.execute("UPDATE users SET last_login=? WHERE user_id=?", (now_iso(), uid))

    # ---------- settings ----------
    def settings(self):
        with self.connect() as c:
            return {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM settings")}

    def set_settings(self, values):
        with self.connect() as c:
            for k, v in values.items():
                if k in DEFAULT_SETTINGS:
                    c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (k, str(v)))

    # ---------- profiles ----------
    def upsert_profile(self, p):
        with self.connect() as c:
            c.execute(
                "INSERT OR REPLACE INTO mcu_profiles VALUES (?, ?, ?, ?, ?, ?, ?)",
                (p["profile_id"], p["part_number"], p.get("package"), p.get("vdd"),
                 p.get("current_limit_ma"), json.dumps(p["tests"]), json.dumps(p)),
            )

    def profiles(self):
        with self.connect() as c:
            return [json.loads(r["data"]) for r in c.execute("SELECT data FROM mcu_profiles ORDER BY part_number")]

    def profile(self, profile_id):
        with self.connect() as c:
            r = c.execute("SELECT data FROM mcu_profiles WHERE profile_id = ?", (profile_id,)).fetchone()
            return json.loads(r["data"]) if r else None

    # ---------- sessions ----------
    def next_record_id(self):
        year = datetime.now().year
        prefix = f"RV-{year}-"
        with self._lock, self.connect() as c:
            r = c.execute("SELECT record_id FROM test_sessions WHERE record_id LIKE ? ORDER BY record_id DESC LIMIT 1",
                          (prefix + "%",)).fetchone()
            # numbers of permanently deleted records are never used again: their QR labels may still be on a chip
            used = c.execute("SELECT value FROM settings WHERE key=?", (f"last_record_no_{year}",)).fetchone()
            n = max(int(r["record_id"].split("-")[-1]) if r else 0, int(used["value"]) if used else 0) + 1
            return f"{prefix}{n:06d}"

    def create_session(self, **f):
        rid = self.next_record_id()
        with self.connect() as c:
            c.execute(
                """INSERT INTO test_sessions(record_id, profile_id, part_number, timestamp, operator, outcome, status,
                       reason, mode, scenario, ocr_text, ocr_confidence, notes, linked_record)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rid, f.get("profile_id"), f.get("part_number"), now_iso(), f.get("operator"), f.get("outcome"),
                 f.get("status", "running"), f.get("reason"), f.get("mode"), f.get("scenario"),
                 f.get("ocr_text"), f.get("ocr_confidence"), f.get("notes"), f.get("linked_record")),
            )
        return rid

    def add_result(self, record_id, seq, test, status, value, numeric):
        with self.connect() as c:
            c.execute(
                """INSERT INTO test_results(record_id, seq, test_name, label, status, measured_value, numeric_value,
                       unit, lower_limit, upper_limit, expected, timestamp) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (record_id, seq, test["name"], test.get("label"), status, None if value is None else str(value), numeric,
                 test.get("unit"), test.get("lower"), test.get("upper"), test.get("expected"), now_iso()),
            )

    def finish_session(self, record_id, outcome, reason, duration_s, status="done"):
        with self.connect() as c:
            c.execute("UPDATE test_sessions SET outcome=?, reason=?, duration_s=?, status=?, finished_at=? WHERE record_id=?",
                      (outcome, reason, duration_s, status, now_iso(), record_id))

    def set_golden(self, record_id, golden):
        with self.connect() as c:
            c.execute("UPDATE test_sessions SET golden=? WHERE record_id=?", (1 if golden else 0, record_id))

    def set_notes(self, record_id, notes):
        with self.connect() as c:
            c.execute("UPDATE test_sessions SET notes=? WHERE record_id=?", (notes, record_id))

    def session(self, record_id):
        with self.connect() as c:
            r = c.execute("SELECT * FROM test_sessions WHERE record_id=?", (record_id,)).fetchone()
            return dict(r) if r else None

    def results(self, record_id):
        with self.connect() as c:
            return [dict(r) for r in c.execute("SELECT * FROM test_results WHERE record_id=? ORDER BY seq", (record_id,))]

    def sessions(self, outcome=None, q=None, date_from=None, date_to=None, limit=50, offset=0, verdict=None, mode=None):
        sql = ("SELECT s.*, v.verdict AS verdict, v.confidence AS verdict_confidence FROM test_sessions s "
               "LEFT JOIN reuse_verdicts v ON v.record_id = s.record_id WHERE s.deleted_at IS NULL")
        args = []
        if outcome:
            sql += " AND s.outcome = ?"; args.append(outcome)
        if verdict:
            sql += " AND v.verdict = ?"; args.append(verdict)
        if mode:
            sql += " AND s.mode = ?"; args.append(mode)
        if q:
            sql += " AND (s.record_id LIKE ? OR s.part_number LIKE ? OR s.operator LIKE ?)"; args += [f"%{q}%"] * 3
        if date_from:
            sql += " AND s.timestamp >= ?"; args.append(date_from)
        if date_to:
            sql += " AND s.timestamp < ?"; args.append(date_to + "T99")
        count_sql = "SELECT COUNT(*) AS n FROM (" + sql + ")"
        sql += " ORDER BY s.timestamp DESC, s.record_id DESC LIMIT ? OFFSET ?"
        with self.connect() as c:
            total = c.execute(count_sql, args).fetchone()["n"]
            rows = [dict(r) for r in c.execute(sql, args + [limit, offset])]
        return rows, total

    # ---------- recycle bin ----------
    def trash(self, record_ids, by):
        """Move records to the recycle bin. Nothing is erased. Returns how many were moved."""
        with self.connect() as c:
            return sum(c.execute("UPDATE test_sessions SET deleted_at=?, deleted_by=? WHERE record_id=? AND deleted_at IS NULL",
                                 (now_iso(), by, rid)).rowcount for rid in record_ids)

    def restore(self, record_ids):
        with self.connect() as c:
            return sum(c.execute("UPDATE test_sessions SET deleted_at=NULL, deleted_by=NULL "
                                 "WHERE record_id=? AND deleted_at IS NOT NULL", (rid,)).rowcount for rid in record_ids)

    def trashed(self):
        with self.connect() as c:
            return [dict(r) for r in c.execute(
                """SELECT s.*, v.verdict AS verdict, v.confidence AS verdict_confidence FROM test_sessions s
                   LEFT JOIN reuse_verdicts v ON v.record_id = s.record_id
                   WHERE s.deleted_at IS NOT NULL ORDER BY s.deleted_at DESC, s.record_id DESC""")]

    def trash_count(self):
        with self.connect() as c:
            return c.execute("SELECT COUNT(*) FROM test_sessions WHERE deleted_at IS NOT NULL").fetchone()[0]

    def purge(self, record_ids):
        """Erase records for good; only records already in the recycle bin. A photo record that another kept record
        relies on is skipped. Returns (purged ids, skipped ids)."""
        with self.connect() as c:
            ids = {rid for rid in record_ids
                   if c.execute("SELECT 1 FROM test_sessions WHERE record_id=? AND deleted_at IS NOT NULL", (rid,)).fetchone()}
            # skipping one record can make another one needed, so repeat until nothing changes
            skipped = set()
            while True:
                held = {rid for rid in ids if any(r["record_id"] not in ids for r in c.execute(
                    "SELECT record_id FROM test_sessions WHERE linked_record=?", (rid,)))}
                if not held:
                    break
                ids -= held
                skipped |= held
            for rid in ids:
                _, year, n = rid.split("-")
                key = f"last_record_no_{year}"
                old = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
                          (key, str(max(int(n), int(old["value"]) if old else 0))))
                for table in ("test_results", "visual_findings", "visual_inspections", "reuse_verdicts"):
                    c.execute(f"DELETE FROM {table} WHERE record_id=?", (rid,))
            for rid in ids:
                c.execute("DELETE FROM test_sessions WHERE record_id=?", (rid,))
        return sorted(ids), sorted(skipped)

    def stats(self):
        with self.connect() as c:
            r = c.execute("""SELECT COUNT(*) AS total,
                    SUM(outcome='PASS') AS pass, SUM(outcome='FAIL') AS fail, SUM(outcome='UNABLE') AS unable,
                    AVG(CASE WHEN outcome IS NOT NULL AND mode != 'none' THEN duration_s END) AS avg_time
                FROM test_sessions WHERE status != 'running' AND deleted_at IS NULL""").fetchone()
            d = {k: (r[k] or 0) for k in r.keys()}
            # electrical tests that failed, plus photo defects and unusable photos (counted once per record)
            fails = [dict(x, source="electrical") for x in c.execute("""SELECT r.test_name, r.label, COUNT(*) AS n
                    FROM test_results r JOIN test_sessions s ON s.record_id = r.record_id
                    WHERE r.status='FAIL' AND s.deleted_at IS NULL GROUP BY r.test_name""")]
            fails += [dict(x, source="visual") for x in c.execute("""SELECT f.name AS test_name, MAX(f.label) AS label,
                    COUNT(DISTINCT f.record_id) AS n FROM visual_findings f JOIN test_sessions s ON s.record_id = f.record_id
                    WHERE s.deleted_at IS NULL
                      AND (f.kind='detection' OR (f.kind='check' AND f.status='FAIL' AND f.name != 'solder_defects'))
                    GROUP BY f.name""")]
            fails = sorted(fails, key=lambda f: -f["n"])[:5]
            today = c.execute("SELECT COUNT(*) AS n FROM test_sessions WHERE deleted_at IS NULL AND substr(timestamp,1,10)=?",
                              (now_iso()[:10],)).fetchone()["n"]
        d["pass_rate"] = round(100 * d["pass"] / d["total"], 1) if d["total"] else 0
        d["top_failures"] = fails
        d["today"] = today
        return d

    def golden_values(self, profile_id, test_name):
        """Golden samples set the current limits, so only real hardware PASS records may be used."""
        with self.connect() as c:
            return [r["numeric_value"] for r in c.execute(
                """SELECT r.numeric_value FROM test_results r JOIN test_sessions s ON s.record_id = r.record_id
                   WHERE s.golden=1 AND s.mode='hardware' AND s.outcome='PASS' AND s.profile_id=? AND r.test_name=?
                     AND r.numeric_value IS NOT NULL AND s.deleted_at IS NULL""",
                (profile_id, test_name))]

    # ---------- visual inspection ----------
    def save_inspection(self, record_id, res, conf, annotated):
        q = next((f for f in res["findings"] if f["check"] == "image_quality"), {})
        m = q.get("metrics", {})
        with self.connect() as c:
            c.execute(
                """INSERT OR REPLACE INTO visual_inspections(record_id, outcome, reason, model, model_version,
                       confidence_min, image_width, image_height, sharpness, brightness, inference_ms, total_ms,
                       annotated, timestamp) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (record_id, res["outcome"], res["reason"], res.get("model"), res.get("model_version"), conf,
                 m.get("width"), m.get("height"), m.get("sharpness"), m.get("brightness"), res.get("inference_ms"),
                 res.get("total_ms"), 1 if annotated else 0, now_iso()))
            for f in res["findings"]:
                c.execute("INSERT INTO visual_findings(record_id, kind, name, label, status, detail) VALUES (?,?,?,?,?,?)",
                          (record_id, "check", f["check"], f["label"], f["status"], f.get("detail")))
            for d in res["detections"]:
                x1, y1, x2, y2 = d["box"]
                c.execute("""INSERT INTO visual_findings(record_id, kind, name, label, confidence, x1, y1, x2, y2)
                             VALUES (?,?,?,?,?,?,?,?,?)""",
                          (record_id, "detection", d["class"], d["label"], d["confidence"], x1, y1, x2, y2))

    # ---------- reuse verdict ----------
    def compute_verdict(self, record_id):
        """(Re)compute and store the reuse verdict of one finished record. Returns it, or None if still running."""
        from . import verdict as V
        sess = self.session(record_id)
        if not sess or sess["status"] == "running":
            return None
        linked = None
        if sess.get("linked_record"):
            ls = self.session(sess["linked_record"])
            if ls and ls.get("mode") == "visual":
                linked = (ls, self.inspection(ls["record_id"]))
        v = V.compute(sess, self.results(record_id), self.inspection(record_id), linked)
        with self.connect() as c:
            c.execute("""INSERT OR REPLACE INTO reuse_verdicts(record_id, verdict, confidence, simulated, based_on,
                         missing, reasons, faults, computed_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                      (record_id, v["verdict"], v["confidence"], 1 if v["simulated"] else 0, json.dumps(v["based_on"]),
                       json.dumps(v["missing"]), json.dumps(v["reasons"]), json.dumps(v["faults"]), now_iso()))
        return v

    def verdict(self, record_id):
        from . import verdict as V
        with self.connect() as c:
            r = c.execute("SELECT * FROM reuse_verdicts WHERE record_id=?", (record_id,)).fetchone()
        if not r:
            return self.compute_verdict(record_id)
        d = dict(r)
        for k in ("based_on", "missing", "reasons", "faults"):
            d[k] = json.loads(d[k] or "[]")
        d["simulated"] = bool(d["simulated"])
        d.update(text=V.VERDICT_TEXT[d["verdict"]], short=V.VERDICT_SHORT[d["verdict"]], css=V.VERDICT_CLASS[d["verdict"]])
        return d

    def linked_from(self, record_id):
        """Electrical records that were started from this visual-inspection record."""
        with self.connect() as c:
            return [dict(r) for r in c.execute(
                "SELECT record_id, outcome, mode, timestamp FROM test_sessions WHERE linked_record=? AND deleted_at IS NULL "
                "ORDER BY timestamp",
                (record_id,))]

    def backfill_verdicts(self):
        """Give older records a verdict (they keep every other field unchanged). When the verdict rules changed
        since the verdicts were stored, all of them are recomputed."""
        from .verdict import RULES_VERSION
        with self.connect() as c:
            row = c.execute("SELECT value FROM settings WHERE key='verdict_rules'").fetchone()
            if not row or row["value"] != RULES_VERSION:
                c.execute("DELETE FROM reuse_verdicts")
                c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('verdict_rules', ?)", (RULES_VERSION,))
        with self.connect() as c:
            todo = [r["record_id"] for r in c.execute(
                """SELECT s.record_id FROM test_sessions s LEFT JOIN reuse_verdicts v ON v.record_id = s.record_id
                   WHERE v.record_id IS NULL AND s.status != 'running'""")]
        for rid in todo:
            self.compute_verdict(rid)
        return len(todo)

    # ---------- dashboard ----------
    def dashboard(self, days=56):
        """Counts per day for the charts, last-7-day trends, verdict split and golden-sample progress."""
        from datetime import timedelta
        today = datetime.now().date()
        start = today - timedelta(days=days - 1)
        with self.connect() as c:
            per_day = {r["d"]: dict(r) for r in c.execute(
                """SELECT substr(timestamp,1,10) AS d, SUM(outcome='PASS') AS pass, SUM(outcome='FAIL') AS fail,
                          SUM(outcome='UNABLE') AS unable, COUNT(*) AS total
                   FROM test_sessions WHERE status != 'running' AND deleted_at IS NULL AND timestamp >= ? GROUP BY d""", (start.isoformat(),))}

            def window(a, b):
                r = c.execute("""SELECT COUNT(*) AS total, SUM(outcome='PASS') AS pass, SUM(outcome='FAIL') AS fail,
                                 SUM(outcome='UNABLE') AS unable FROM test_sessions
                                 WHERE status != 'running' AND deleted_at IS NULL AND timestamp >= ? AND timestamp < ?""",
                              (a.isoformat(), b.isoformat())).fetchone()
                return {k: r[k] or 0 for k in r.keys()}
            this_week = window(today - timedelta(days=6), today + timedelta(days=1))
            last_week = window(today - timedelta(days=13), today - timedelta(days=6))
            verdicts = {r["verdict"]: r["n"] for r in c.execute(
                "SELECT v.verdict, COUNT(*) AS n FROM reuse_verdicts v JOIN test_sessions s ON s.record_id = v.record_id "
                "WHERE s.deleted_at IS NULL GROUP BY v.verdict")}
            modes = {r["mode"] or "none": r["n"] for r in c.execute(
                "SELECT mode, COUNT(*) AS n FROM test_sessions WHERE status != 'running' AND deleted_at IS NULL GROUP BY mode")}
            alarms = c.execute("""SELECT COUNT(*) AS n FROM test_sessions WHERE outcome IN ('FAIL','UNABLE')
                                  AND deleted_at IS NULL AND timestamp >= ?""", ((today - timedelta(days=1)).isoformat(),)).fetchone()["n"]
            golden = c.execute("""SELECT COUNT(*) AS n FROM test_sessions WHERE golden=1 AND mode='hardware'
                                  AND outcome='PASS' AND deleted_at IS NULL""").fetchone()["n"]
        series = []
        for i in range(days):
            d = (start + timedelta(days=i)).isoformat()
            row = per_day.get(d, {})
            series.append({"date": d, "pass": row.get("pass") or 0, "fail": row.get("fail") or 0,
                           "unable": row.get("unable") or 0})

        def trend(k):
            a, b = this_week[k], last_week[k]
            return None if not b else round(100 * (a - b) / b)
        return {"series": series, "this_week": this_week, "last_week": last_week,
                "trend": {k: trend(k) for k in ("total", "pass", "fail", "unable")},
                "verdicts": verdicts, "modes": modes, "alarms": alarms, "golden": golden}

    def inspection(self, record_id):
        with self.connect() as c:
            r = c.execute("SELECT * FROM visual_inspections WHERE record_id=?", (record_id,)).fetchone()
            if not r:
                return None
            d = dict(r)
            rows = [dict(x) for x in c.execute("SELECT * FROM visual_findings WHERE record_id=? ORDER BY id", (record_id,))]
        d["checks"] = [x for x in rows if x["kind"] == "check"]
        d["detections"] = [x for x in rows if x["kind"] == "detection"]
        return d

    def all_results(self):
        with self.connect() as c:
            return [dict(r) for r in c.execute("SELECT r.* FROM test_results r JOIN test_sessions s ON s.record_id = r.record_id "
                                              "WHERE s.deleted_at IS NULL ORDER BY r.record_id, r.seq")]

    def all_sessions(self):
        with self.connect() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM test_sessions WHERE deleted_at IS NULL ORDER BY timestamp")]
        for r in rows:
            del r["deleted_at"], r["deleted_by"]
        return rows
