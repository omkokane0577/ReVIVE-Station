"""Rule-based reuse verdict. Combines the visual inspection and the electrical tests of one record.

Verdicts (no probabilities: nothing here is a measured likelihood)
  RECOMMENDED  "Reuse recommended"   every check that ran passed, and the electrical tests passed
  REWORK       "Reuse after rework"  only repairable visual faults, no electrical fault
  REJECT       "Do not reuse"        burn / damage, failed electrical test, over-current or identity mismatch
  UNDECIDED    "Cannot decide"       photo unusable, checks not run, or electrical tests not done

Confidence = how much evidence the verdict rests on, not a probability:
  High    real hardware electrical tests completed AND a usable photo inspected
  Medium  real hardware electrical tests only, or a hardware FAIL
  Low     visual inspection only, or anything SIMULATED (simulated results never give more than Low)
"""
from . import fault_info

RULES_VERSION = "3"  # bump when the rules or texts change: stored verdicts are recomputed at start-up

VERDICT_TEXT = {"RECOMMENDED": "Reuse recommended", "REWORK": "Reuse after rework",
                "REJECT": "Do not reuse", "UNDECIDED": "Cannot decide"}
VERDICT_SHORT = {"RECOMMENDED": "REUSE OK", "REWORK": "REWORK", "REJECT": "DO NOT REUSE", "UNDECIDED": "UNDECIDED"}
VERDICT_CLASS = {"RECOMMENDED": "pass", "REWORK": "rework", "REJECT": "fail", "UNDECIDED": "unable"}


def _fault(source, key, info, status, where="", detail="", count=1):
    return {"source": source, "key": key, "title": info["title"], "status": status, "where": where,
            "detail": detail, "count": count, "meaning": info["meaning"], "cause": info["cause"],
            "affects": info["affects"], "action": info["action"], "severity": info["severity"]}


def visual_faults(vi):
    out = []
    if not vi:
        return out
    by_cls = {}
    for d in vi.get("detections", []):
        by_cls.setdefault(d["name"], []).append(d)
    for cls, ds in sorted(by_cls.items(), key=lambda kv: -max(d["confidence"] or 0 for d in kv[1])):
        boxes = "; ".join(f"({d['x1']},{d['y1']})-({d['x2']},{d['y2']})" for d in ds[:4])
        conf = ", ".join(f"{d['confidence']:.2f}" for d in ds[:6])
        out.append(_fault("visual", cls, fault_info.visual(cls), "FAIL",
                          where=f"Annotated photo, {len(ds)} box{'es' if len(ds) > 1 else ''}: {boxes}",
                          detail=f"Model confidence {conf}", count=len(ds)))
    for c in vi.get("checks", []):
        if c["status"] in ("NOT_RUN", "ERROR") or (c["name"] == "image_quality" and c["status"] == "FAIL"):
            out.append(_fault("visual", c["name"], fault_info.check(c["name"]), c["status"],
                              where=c.get("label") or c["name"], detail=c.get("detail") or ""))
    return out


def electrical_faults(sess, results):
    out = []
    if sess.get("reason", "") and str(sess.get("reason")).startswith("Over-current"):
        out.append(_fault("electrical", "_overcurrent", fault_info.ELECTRICAL["_overcurrent"], "FAIL",
                          where="Supply (VDD pins 9, 24, 36, 48)", detail=sess["reason"]))
    first_bad = None
    for r in results:
        st = r["status"]
        if st == "PASS":
            continue
        if st == "NOT_RUN" and first_bad is None and sess.get("mode") == "none":
            continue  # part never powered (identity not confirmed); reported once by the verdict reasons
        lim = ""
        if r.get("expected"):
            lim = f"expected {r['expected']}{' ' + r['unit'] if r.get('unit') else ''}"
        elif r.get("lower_limit") is not None and r["lower_limit"] == r.get("upper_limit"):
            lim = f"expected {r['lower_limit']:g} {r.get('unit') or ''}".strip()
        elif r.get("lower_limit") is not None:
            lim = f"limit {r['lower_limit']:g}–{r['upper_limit']:g} {r.get('unit') or ''}".strip()
        val = r.get("measured_value")
        detail = (f"Measured {val}{' ' + r['unit'] if r.get('unit') and val is not None else ''}" if val is not None
                  else "Not measured") + (f", {lim}" if lim else "")
        info = fault_info.electrical(r["test_name"], st)
        if r["test_name"] == "swd_device_id" and st == "ERROR":
            info = dict(info, severity="retest")
        f = _fault("electrical", r["test_name"], info, st, where=r.get("label") or r["test_name"], detail=detail)
        if st in ("FAIL", "ERROR") and first_bad is None:
            first_bad = r["test_name"]
        out.append(f)
    return out


def compute(sess, results, vi, linked=None):
    """sess: test_sessions row; results: test_results rows; vi: this record's inspection; linked: (sess, vi) of the
    visual record an electrical test was started from, or None."""
    mode = sess.get("mode")
    if mode == "visual":
        vis = vi
    elif linked:
        vis = linked[1]
    else:
        vis = None
    electrical = mode in ("simulator", "hardware")
    simulated = mode == "simulator"

    faults = visual_faults(vis) + (electrical_faults(sess, results) if electrical else [])
    based_on, missing, reasons = ["Operator-confirmed part number"] if mode != "none" else [], [], []

    vis_out = vis.get("outcome") if vis else None
    if vis:
        based_on.append(f"Visual inspection of one photo ({vis.get('model') or 'no model'})")
    else:
        missing.append("Visual inspection")
    elec_out = sess.get("outcome") if electrical else None
    if electrical:
        based_on.append("Electrical tests – SIMULATED, not a real measurement" if simulated
                        else "Electrical tests on the hardware station")
    else:
        missing.append("Electrical tests")

    rejects = [f for f in faults if f["severity"] == "reject" and f["status"] == "FAIL"]
    reworks = [f for f in faults if f["severity"] == "rework" and f["status"] == "FAIL"]
    no_answer = [f for f in faults if f["source"] == "electrical" and f["status"] == "ERROR"]

    if mode == "none":
        verdict = "UNDECIDED"
        reasons.append("The part could not be identified, so it was never powered or inspected.")
    elif rejects:
        verdict = "REJECT"
        reasons += [f"{f['title']}" + (f" ({f['detail']})" if f["source"] == "electrical" and f["key"] != "_overcurrent" else "")
                    for f in rejects]
    elif no_answer or (electrical and elec_out == "UNABLE"):
        verdict = "UNDECIDED"
        reasons.append("An electrical check could not be completed: " +
                       (", ".join(f["where"] for f in no_answer) or (sess.get("reason") or "test incomplete")))
    elif reworks:
        verdict = "REWORK"
        reasons += [f"{f['title']} ×{f['count']} (repairable)" for f in reworks]
        reasons.append("Re-inspect and run the electrical tests after the repair." if not electrical
                       else "Re-inspect after the repair.")
    elif electrical and elec_out == "PASS" and vis_out in (None, "PASS"):
        verdict = "RECOMMENDED"
        reasons.append("All electrical checks ran and met their limits" +
                       (" and no visible defect was found." if vis_out == "PASS" else "."))
    else:
        verdict = "UNDECIDED"
        if vis_out == "UNABLE":
            reasons.append("The photo could not be inspected.")
        if vis_out == "PASS" and not electrical:
            reasons.append("No visible defect, but a photo cannot show internal damage: the electrical tests have not been run.")
        if not vis and not electrical:
            reasons.append("No check has been run.")
        if not reasons:
            reasons.append("Not all required checks ran.")

    hw_complete = electrical and not simulated and elec_out in ("PASS", "FAIL")
    if simulated or not electrical:
        confidence = "Low"
    elif hw_complete and vis_out in ("PASS", "FAIL"):
        confidence = "High"
    else:
        confidence = "Medium"
    if verdict == "UNDECIDED":
        confidence = "Low"

    return {"record_id": sess["record_id"], "verdict": verdict, "text": VERDICT_TEXT[verdict],
            "short": VERDICT_SHORT[verdict], "css": VERDICT_CLASS[verdict], "confidence": confidence,
            "simulated": simulated, "based_on": based_on, "missing": missing, "reasons": reasons, "faults": faults}
