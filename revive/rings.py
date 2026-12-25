"""Health rings: 'working vs not working' figures computed from a record's stored data (nothing new is measured).

Every ring is a dict: key, label, num, den, center, unit, breakdown, state (ok / warn / bad / nodata), details.
Tests that did not run (NOT_RUN) are 'No data' – they are never counted as failed.
"""
PERIPHERALS = [("usart1_loopback", "USART1"), ("spi1_transfer", "SPI1"), ("i2c1_ack", "I²C1")]


def thresholds(settings):
    def f(k, d):
        try:
            return float(settings.get(k, d))
        except (TypeError, ValueError):
            return d
    return f("ring_green_min", 100.0), f("ring_amber_min", 70.0)


def state_for(pct, th):
    if pct is None:
        return "nodata"
    green, amber = th
    return "ok" if pct >= green - 1e-9 else ("warn" if pct >= amber else "bad")


def _limit(r):
    if r.get("expected"):
        return f"= {r['expected']}{' ' + r['unit'] if r.get('unit') else ''}"
    if r.get("lower_limit") is not None:
        lo, hi = r["lower_limit"], r["upper_limit"]
        return (f"= {lo:g}" if lo == hi else f"{lo:g}–{hi:g}") + (f" {r['unit']}" if r.get("unit") else "")
    return "—"


def _row(r):
    v = r.get("measured_value")
    return {"name": r.get("label") or r["test_name"], "value": (f"{v} {r.get('unit') or ''}".strip() if v is not None else "—"),
            "limit": _limit(r), "status": r["status"]}


def _ring(key, label, num, den, th, breakdown, details, center=None, unit=""):
    pct = None if not den else 100.0 * num / den
    return {"key": key, "label": label, "num": num, "den": den, "pct": pct,
            "center": center if center is not None else (f"{num}/{den}" if den else "No data"), "unit": unit,
            "breakdown": breakdown, "state": state_for(pct, th), "details": details}


def for_record(sess, results, vi, settings, linked_vi=None):
    th = thresholds(settings)
    rings = []
    by = {r["test_name"]: r for r in results}
    electrical = sess.get("mode") in ("simulator", "hardware") and results
    sim = " · simulated" if sess.get("mode") == "simulator" else ""

    # 1. tests passed (executed tests only)
    if electrical:
        ran = [r for r in results if r["status"] != "NOT_RUN"]
        ok = sum(r["status"] == "PASS" for r in ran)
        skipped = len(results) - len(ran)
        bd = f"{(100 * ok / len(ran)):.0f}% passed · {len(ran) - ok} failed" if ran else "No test ran"
        if skipped:
            bd += f" · {skipped} not run (no data)"
        rings.append(_ring("tests", "Tests passed", ok, len(ran), th, bd + sim, [_row(r) for r in results]))
    else:
        rings.append(_ring("tests", "Tests passed", 0, 0, th, "No electrical test on this record", []))

    # 2. GPIO pins (the controller reports a count, not per-pin results)
    g = by.get("gpio_readback")
    if g and g["status"] in ("PASS", "FAIL") and g.get("numeric_value") is not None:
        total = int(g.get("upper_limit") or 16)
        n = max(0, min(total, int(g["numeric_value"])))
        bd = f"{100 * n / total:.1f}% working · {total - n} faulty"
        if total - n:
            bd += " (pin names not reported by the controller)"
        rings.append(_ring("gpio", "GPIO pins working", n, total, th, bd + sim, [_row(g)]))
    else:
        why = "Not run – the sequence stopped earlier" if g and g["status"] == "NOT_RUN" else (
            "No response from the station" if g and g["status"] == "ERROR" else "No GPIO test on this record")
        rings.append(_ring("gpio", "GPIO pins working", 0, 0, th, why, [_row(g)] if g else []))

    # 3. peripherals
    ran = [(k, n) for k, n in PERIPHERALS if k in by and by[k]["status"] in ("PASS", "FAIL")]
    ok = [n for k, n in ran if by[k]["status"] == "PASS"]
    bad = [n for k, n in ran if by[k]["status"] == "FAIL"]
    if ran:
        bd = ("All working" if not bad else "Failed: " + ", ".join(bad))
        nd = [n for k, n in PERIPHERALS if k in by and by[k]["status"] not in ("PASS", "FAIL")]
        if nd:
            bd += " · no data: " + ", ".join(nd)
        rings.append(_ring("periph", "Peripherals working", len(ok), len(ran), th, bd + sim,
                           [_row(by[k]) for k, _ in PERIPHERALS if k in by]))
    else:
        rings.append(_ring("periph", "Peripherals working", 0, 0, th,
                           "Not run" if any(k in by for k, _ in PERIPHERALS) else "No peripheral test on this record",
                           [_row(by[k]) for k, _ in PERIPHERALS if k in by]))

    # 4. visual inspection
    v = vi if sess.get("mode") == "visual" else linked_vi
    if v and v.get("outcome") in ("PASS", "FAIL"):
        dets = v.get("detections", [])
        top = max((d["confidence"] or 0 for d in dets), default=None)
        r = {"key": "visual", "label": "Visual defects", "num": 0 if dets else 1, "den": 1, "pct": 0.0 if dets else 100.0,
             "center": str(len(dets)), "unit": "defect" if len(dets) == 1 else "defects",
             "breakdown": ("No visible defect detected" if not dets else
                           f"{len(dets)} found · highest confidence {top:.2f}"),
             "state": "bad" if dets else "ok",
             "details": [{"name": d["label"], "value": f"confidence {d['confidence']:.2f}",
                          "limit": f"box {d['x1']},{d['y1']}–{d['x2']},{d['y2']}", "status": "FAIL"} for d in dets]
                        or [{"name": c["label"], "value": c.get("detail") or "", "limit": "", "status": c["status"]}
                            for c in v.get("checks", [])]}
        rings.append(r)
    else:
        bd = "Photo could not be inspected" if v else "No photo inspected for this record"
        rings.append({"key": "visual", "label": "Visual defects", "num": 0, "den": 0, "pct": None, "center": "No data",
                      "unit": "", "breakdown": bd, "state": "nodata",
                      "details": [{"name": c["label"], "value": c.get("detail") or "", "limit": "", "status": c["status"]}
                                  for c in (v or {}).get("checks", [])]})
    return rings


def check_score(rings):
    """Share of executed checks that passed, 0–100 (tests + visual). Not a probability of reuse."""
    num = den = 0
    for r in rings:
        if r["key"] == "tests" and r["den"]:
            num += r["num"]; den += r["den"]
        if r["key"] == "visual" and r["den"]:
            num += r["num"]; den += 1
    return None if not den else round(100 * num / den)


def mini(sess, results, vi, settings):
    """One small ring per record for the dashboard history row."""
    th = thresholds(settings)
    if sess.get("mode") == "visual":
        if vi and vi.get("outcome") in ("PASS", "FAIL"):
            n = len(vi.get("detections", []))
            return {"center": "OK" if not n else str(n), "pct": 0.0 if n else 100.0, "state": "bad" if n else "ok",
                    "aria": "visual: no defect" if not n else f"visual: {n} defects"}
        return {"center": "—", "pct": None, "state": "nodata", "aria": "visual: no data"}
    ran = [r for r in results if r["status"] != "NOT_RUN"]
    if not ran:
        return {"center": "—", "pct": None, "state": "nodata", "aria": "no test ran"}
    ok = sum(r["status"] == "PASS" for r in ran)
    pct = 100.0 * ok / len(ran)
    return {"center": f"{ok}/{len(ran)}", "pct": pct, "state": state_for(pct, th), "aria": f"{ok} of {len(ran)} tests passed"}
