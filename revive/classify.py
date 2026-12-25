"""Evaluation of single test results and the overall PASS / FAIL / UNABLE classification (report Section 6.7)."""
import math
import statistics

PASS, FAIL, NOT_RUN, ERROR = "PASS", "FAIL", "NOT_RUN", "ERROR"
OUT_PASS, OUT_FAIL, OUT_UNABLE = "PASS", "FAIL", "UNABLE"


def to_number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def evaluate(test, value):
    """Return (status, numeric_value) for one measured value against its profile limits."""
    if value is None:
        return NOT_RUN, None
    s = str(value).strip()
    if s.upper() in ("ERROR", "NORESP", "TIMEOUT", "NACK_BUS", "NA"):
        return ERROR, None
    if test.get("type") == "range":
        x = to_number(s)
        if x is None:
            return ERROR, None
        lo, hi = test.get("lower"), test.get("upper")
        ok = (lo is None or x >= lo - 1e-9) and (hi is None or x <= hi + 1e-9)
        return (PASS if ok else FAIL), x
    # equals
    expected = str(test.get("expected", "")).strip()
    if expected.lower().startswith("0x") or s.lower().startswith("0x"):
        try:
            return (PASS if int(s, 16) == int(expected, 16) else FAIL), None
        except ValueError:
            return FAIL, None
    x = to_number(s)
    return (PASS if s.upper() == expected.upper() else FAIL), x


def gate(test, status):
    """Decide whether the sequence must stop after this result. Returns None or the stop outcome."""
    if status == ERROR:
        # a required step could not run: the chip cannot be qualified
        return OUT_UNABLE
    if status == FAIL:
        if test.get("on_fail") == "stop_fail":
            return OUT_FAIL
        if test.get("on_fail") == "stop_unable":
            return OUT_UNABLE
    return None


def classify(tests, statuses):
    """Overall outcome from the required tests and the per-test statuses.

    FAIL   - any executed test is outside its limits (except identity checks, which give UNABLE)
    PASS   - every required test was executed and passed
    UNABLE - otherwise (a required check could not run or identity did not match)
    """
    names = [t.get("name") for t in tests or []]
    if not names or None in names or len(set(names)) != len(names):
        return OUT_UNABLE  # an empty or malformed test list can never qualify a chip
    by_name = {t["name"]: t for t in tests}
    for name, st in statuses.items():
        if st == FAIL and by_name.get(name, {}).get("on_fail") != "stop_unable":
            return OUT_FAIL
    if any(st == FAIL for st in statuses.values()):
        return OUT_UNABLE
    if all(statuses.get(t["name"]) == PASS for t in tests):
        return OUT_PASS
    return OUT_UNABLE


def reason_for(outcome, tests, statuses, results):
    labels = {t["name"]: t.get("label", t["name"]) for t in tests}
    if outcome == OUT_PASS:
        return f"All {len(tests)} required checks ran and met their limits."
    failed = [n for n, s in statuses.items() if s == FAIL]
    errored = [n for n, s in statuses.items() if s == ERROR]
    if outcome == OUT_FAIL:
        parts = [f"{labels[n]} = {results.get(n)}" for n in failed]
        return "Out of limits: " + "; ".join(parts)
    if failed:
        return "Identity check did not match the profile: " + "; ".join(f"{labels[n]} = {results.get(n)}" for n in failed)
    if errored:
        return "Required check could not run: " + ", ".join(labels[n] for n in errored)
    return "Not all required checks were executed."


def suggest_limits(values, k):
    """Golden-sample limits L = mu - k*sigma, U = mu + k*sigma (report Eq. 6.1)."""
    if len(values) < 3:
        return None
    mu = statistics.mean(values)
    sd = statistics.stdev(values)
    cv = 100 * sd / mu if mu else math.nan
    return {"n": len(values), "mean": mu, "sd": sd, "cv": cv, "lower": max(0.0, mu - k * sd), "upper": mu + k * sd}
