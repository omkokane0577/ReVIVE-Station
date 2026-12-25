"""ReVIVE station web application (Flask)."""
import csv
import io
import json
import os
import shutil
import uuid
from pathlib import Path

from flask import Flask, jsonify, render_template, request, redirect, url_for, abort, Response, send_file, g, flash

from .db import Database
from .runner import Runner
from .classify import suggest_limits, NOT_RUN
from .hw.simulator import SimulatedStation, SCENARIOS
from .hw.serial_link import SerialStation
from . import vision, qr, inspection, rings as ring_data, pinmap, auth
from .verdict import VERDICT_TEXT, VERDICT_SHORT, VERDICT_CLASS

ROOT = Path(__file__).resolve().parent.parent


def create_app(data_dir=None, profiles_dir=None):
    app = Flask(__name__)
    data_dir = Path(data_dir or os.environ.get("REVIVE_DATA", ROOT / "data"))
    profiles_dir = Path(profiles_dir or ROOT / "profiles")
    (data_dir / "images").mkdir(parents=True, exist_ok=True)
    app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024

    app.jinja_env.globals.update(VERDICT_TEXT=VERDICT_TEXT, VERDICT_SHORT=VERDICT_SHORT, VERDICT_CLASS=VERDICT_CLASS)
    db = Database(data_dir / "revive.db")
    for f in sorted(profiles_dir.glob("*.json")):
        db.upsert_profile(json.loads(f.read_text(encoding="utf-8")))
    try:
        db.backfill_verdicts()  # older records get a reuse verdict; nothing else about them changes
    except Exception as e:  # never block start-up on this
        app.logger.warning("verdict backfill skipped: %s", e)
    runner = Runner(db)
    app.extensions["revive_db"] = db
    app.extensions["revive_runner"] = runner
    auth.init(app, db, data_dir)  # login, admin/operator roles; QR record pages stay public

    def operator_name():
        return (g.user or {}).get("display_name") or "operator"

    def base_url():
        b = db.settings().get("base_url", "").strip()
        return b if b else request.host_url.rstrip("/")

    def image_path(name):
        return data_dir / "images" / name

    def alarms():
        rows, _ = db.sessions(limit=8)
        return [r for r in rows if r["outcome"] in ("FAIL", "UNABLE") and r["status"] != "running"]

    @app.context_processor
    def inject():
        s = db.settings()
        return {"station_mode": s.get("station_mode"), "serial_port": s.get("serial_port"),
                "camera_index": s.get("camera_index"), "nav": request.endpoint,
                "alarm_count": db.dashboard(days=1)["alarms"] if request.endpoint not in ("static",) else 0,
                "trash_count": db.trash_count() if g.get("user") and g.user["role"] == "admin" else 0,
                "alarm_list": alarms if request.endpoint not in ("static",) else (lambda: [])}

    def get_session(rid):
        """The record, or 404. A record in the recycle bin can only be opened by an admin, and not changed."""
        sess = db.session(rid) or abort(404)
        if sess["deleted_at"] and (request.method != "GET" or not g.user or g.user["role"] != "admin"):
            abort(404)
        return sess

    def check_image(rid):
        """Photos follow their record, but stay visible while a kept electrical record uses them."""
        sess = db.session(rid) or abort(404)
        if sess["deleted_at"] and not db.linked_from(rid):
            get_session(rid)

    def is_phone():
        ua = request.headers.get("User-Agent", "")
        return any(k in ua for k in ("Mobi", "Android", "iPhone", "iPod"))

    def record_context(rid):
        sess = get_session(rid)
        s = db.settings()
        results = db.results(rid)
        vi = db.inspection(rid)
        linked_vi = None
        if sess.get("linked_record"):
            ls = db.session(sess["linked_record"])
            if ls and ls.get("mode") == "visual":
                linked_vi = db.inspection(ls["record_id"])
        profile = db.profile(sess["profile_id"])
        rg = ring_data.for_record(sess, results, vi, s, linked_vi)
        url = qr.record_url(base_url(), rid)
        return dict(s=sess, results=results, profile=profile, vi=vi, linked_vi=linked_vi, url=url,
                    verdict=db.verdict(rid) if sess["status"] != "running" else None, rings=rg,
                    score=ring_data.check_score(rg), ring_th=ring_data.thresholds(s),
                    pins=pinmap.pins(profile, results) if pinmap.supported(profile) else None,
                    linked_from=db.linked_from(rid),
                    has_img=image_path(f"{rid}.jpg").exists(),
                    has_annot=image_path(f"{rid}_annotated.jpg").exists())

    @app.template_filter("dt")
    def fmt_dt(v):
        return (v or "").replace("T", " ")[:16]

    # ------------------------------------------------------------------ pages
    @app.get("/")
    def dashboard():
        s = db.settings()
        rows, _ = db.sessions(limit=30)
        history = []
        for r in [r for r in rows if r["status"] != "running"][:10]:
            m = ring_data.mini(r, db.results(r["record_id"]), db.inspection(r["record_id"]) if r["mode"] == "visual" else None, s)
            history.append(dict(m, rid=r["record_id"], ts=r["timestamp"], outcome=r["outcome"], mode=r["mode"]))
        profiles = db.profiles()
        return render_template("dashboard.html", stats=db.stats(), recent=rows, busy=runner.busy(),
                               dash=db.dashboard(), history=history[::-1], profile=profiles[0] if profiles else None,
                               last_operator=next((r["operator"] for r in rows if r.get("operator")), ""))

    @app.get("/analytics")
    def analytics():
        return render_template("analytics.html", stats=db.stats(), dash=db.dashboard(days=120))

    @app.get("/help")
    def help_page():
        return render_template("help.html")

    @app.get("/report")
    def station_report():
        f = {k: request.args.get(k) or None for k in ("date_from", "date_to")}
        rows, total = db.sessions(limit=500, **f)
        return render_template("report.html", rows=rows, total=total, f=f, stats=db.stats())

    @app.get("/manifest.webmanifest")
    def manifest():
        return Response(json.dumps({
            "name": "ReVIVE Station", "short_name": "ReVIVE", "start_url": "/", "display": "standalone",
            "background_color": "#F4F5FA", "theme_color": "#3B21C9",
            "icons": [{"src": url_for("static", filename="icon.svg"), "sizes": "any", "type": "image/svg+xml"}]}),
            mimetype="application/manifest+json")

    @app.get("/test/new")
    def new_test():
        s = db.settings()
        return render_template("new_test.html", profiles=db.profiles(), scenarios=SCENARIOS,
                               ocr=vision.available(), vis=inspection.available(), settings=s, busy=runner.busy())

    @app.get("/test/<rid>/live")
    def live(rid):
        sess = get_session(rid)
        if sess["status"] != "running" and not runner.get(rid):
            return redirect(url_for("record", rid=rid))
        return render_template("live.html", s=sess, profile=db.profile(sess["profile_id"]))

    @app.get("/r/<rid>")
    def record(rid):
        """Same URL for the QR code: phones get the mobile page, ?view=full forces the desktop page."""
        ctx = record_context(rid)
        view = request.args.get("view")
        if view != "full" and (request.args.get("m") == "1" or is_phone() or not g.user):
            return render_template("record_mobile.html", **ctx)
        return render_template("record.html", qr_svg=qr.svg(ctx["url"]), **ctx)

    @app.get("/r/<rid>/report")
    def record_report(rid):
        ctx = record_context(rid)
        return render_template("record_report.html", qr_svg=qr.svg(ctx["url"]), **ctx)

    def send_image(p, w):
        """Original JPEG, or a cached thumbnail at width w (phones load the small one first)."""
        if not p.exists():
            abort(404)
        try:
            w = int(w) if w else 0
        except ValueError:
            w = 0
        if w <= 0:
            return send_file(p, mimetype="image/jpeg")
        w = max(160, min(1600, w))
        thumb = data_dir / "images" / "thumbs" / f"{p.stem}_w{w}.jpg"
        if not thumb.exists() or thumb.stat().st_mtime < p.stat().st_mtime:
            try:
                import cv2
                img = cv2.imread(str(p))
                h0, w0 = img.shape[:2]
                if w0 > w:
                    img = cv2.resize(img, (w, round(h0 * w / w0)), interpolation=cv2.INTER_AREA)
                thumb.parent.mkdir(exist_ok=True)
                thumb.write_bytes(inspection.to_jpeg(img, 80))
            except Exception:
                return send_file(p, mimetype="image/jpeg")
        return send_file(thumb, mimetype="image/jpeg")

    @app.get("/r/<rid>/annotated")
    def record_annotated(rid):
        check_image(rid)
        return send_image(image_path(f"{os.path.basename(rid)}_annotated.jpg"), request.args.get("w"))

    @app.get("/r/<rid>/label")
    def label(rid):
        sess = get_session(rid)
        url = qr.record_url(base_url(), rid)
        return render_template("label.html", s=sess, qr_svg=qr.svg(url, box_size=6), url=url,
                               verdict=db.verdict(rid) if sess["status"] != "running" else None)

    @app.get("/r/<rid>/qr.svg")
    def qr_svg(rid):
        get_session(rid)
        return Response(qr.svg(qr.record_url(base_url(), rid)), mimetype="image/svg+xml")

    @app.get("/r/<rid>/qr.png")
    def qr_png(rid):
        get_session(rid)
        return Response(qr.png(qr.record_url(base_url(), rid)), mimetype="image/png",
                        headers={"Content-Disposition": f"attachment; filename={rid}.png"})

    @app.get("/r/<rid>/image")
    def record_image(rid):
        check_image(rid)
        return send_image(image_path(f"{os.path.basename(rid)}.jpg"), request.args.get("w"))

    @app.post("/r/<rid>/golden")
    def toggle_golden(rid):
        sess = get_session(rid)
        db.set_golden(rid, not sess["golden"])
        return redirect(url_for("record", rid=rid))

    @app.post("/r/<rid>/notes")
    def save_notes(rid):
        get_session(rid)
        db.set_notes(rid, request.form.get("notes", "")[:2000])
        return redirect(url_for("record", rid=rid))

    @app.get("/history")
    def history():
        page = max(1, int(request.args.get("page", 1)))
        per = 25
        f = {k: request.args.get(k) or None for k in ("outcome", "q", "date_from", "date_to", "verdict", "mode")}
        rows, total = db.sessions(limit=per, offset=(page - 1) * per, **f)
        return render_template("history.html", rows=rows, total=total, page=page, pages=max(1, -(-total // per)), f=f)

    # ------------------------------------------------------------------ recycle bin (admin only)
    def plural(n):
        return f"{n} record{'' if n == 1 else 's'}"

    @app.post("/records/trash")
    def records_trash():
        ids = list(dict.fromkeys(request.form.getlist("rid")))
        running = {r for r in ids if runner.get(r) and not runner.get(r).done}
        n = db.trash([r for r in ids if r not in running], operator_name())
        if n:
            flash(f"{plural(n)} moved to the recycle bin.", "trashed")
        if running:
            flash("A running test cannot be deleted. Stop it first.", "bad")
        if not n and not running:
            flash("Nothing was deleted: select at least one record.", "bad")
        return redirect(url_for("history"))

    @app.get("/recycle-bin")
    def recycle_bin():
        return render_template("recycle_bin.html", rows=db.trashed())

    @app.post("/records/restore")
    def records_restore():
        n = db.restore(request.form.getlist("rid"))
        flash(f"{plural(n)} restored." if n else "Nothing was restored: select at least one record.", "good" if n else "bad")
        return redirect(url_for("recycle_bin"))

    @app.post("/records/purge")
    def records_purge():
        """Permanent: the rows and the photos are erased."""
        done, skipped = db.purge(request.form.getlist("rid"))
        for rid in done:
            for f in (image_path(f"{rid}.jpg"), image_path(f"{rid}_annotated.jpg"),
                      *(data_dir / "images" / "thumbs").glob(f"{rid}_*.jpg")):
                try:
                    f.unlink(missing_ok=True)
                except OSError as e:
                    app.logger.warning("photo not removed: %s", e)
        if done:
            flash(f"{plural(len(done))} deleted permanently.", "good")
        if skipped:
            flash(f"Kept {', '.join(skipped)}: an electrical test record still uses its photo.", "bad")
        if not done and not skipped:
            flash("Nothing was deleted: select at least one record.", "bad")
        return redirect(url_for("recycle_bin"))

    @app.get("/profiles")
    def profiles():
        k = float(db.settings().get("calibration_k", 4))
        out = []
        for p in db.profiles():
            cal = {}
            for t in p["tests"]:
                if t.get("type") == "range" and t.get("lower") != t.get("upper"):
                    cal[t["name"]] = suggest_limits(db.golden_values(p["profile_id"], t["name"]), k)
            out.append((p, cal))
        return render_template("profiles.html", items=out, k=k)

    @app.post("/profiles/<pid>/apply-limits")
    def apply_limits(pid):
        p = db.profile(pid) or abort(404)
        name = request.form["test"]
        k = float(db.settings().get("calibration_k", 4))
        sug = suggest_limits(db.golden_values(pid, name), k)
        if sug:
            for t in p["tests"]:
                if t["name"] == name:
                    t["lower"], t["upper"] = round(sug["lower"], 2), round(sug["upper"], 2)
            db.upsert_profile(p)
        return redirect(url_for("profiles"))

    @app.post("/profiles/import")
    def import_profile():
        f = request.files.get("file")
        try:
            p = json.loads(f.read().decode())
            assert p["profile_id"] and p["part_number"] and isinstance(p["tests"], list)
        except Exception:
            return redirect(url_for("profiles", error="Invalid profile JSON"))
        db.upsert_profile(p)
        return redirect(url_for("profiles"))

    @app.get("/profiles/<pid>.json")
    def profile_json(pid):
        p = db.profile(pid) or abort(404)
        return Response(json.dumps(p, indent=2, ensure_ascii=False), mimetype="application/json",
                        headers={"Content-Disposition": f"attachment; filename={pid}.json"})

    @app.route("/settings", methods=["GET", "POST"])
    def settings():
        saved = False
        if request.method == "POST":
            vals = {k: request.form.get(k, "").strip() for k in request.form if k != "allow_simulator_on"}
            if "station_mode" in vals:  # the full settings form was sent
                vals["allow_simulator"] = "1" if request.form.get("allow_simulator_on") else "0"
                if vals["allow_simulator"] == "0" and vals["station_mode"] == "simulator":
                    vals["station_mode"] = "hardware"
            for k in ("ring_green_min", "ring_amber_min"):
                if k in vals:
                    try:
                        vals[k] = f"{min(100.0, max(0.0, float(vals[k]))):g}"
                    except ValueError:
                        vals.pop(k)
            if "visual_conf" in vals:
                try:
                    vals["visual_conf"] = str(min(0.95, max(0.05, float(vals["visual_conf"]))))
                except ValueError:
                    vals.pop("visual_conf")
            db.set_settings(vals)
            saved = True
        return render_template("settings.html", s=db.settings(), saved=saved, ocr=vision.available(),
                               vis=inspection.available())

    # ------------------------------------------------------------------ API
    @app.post("/api/identify")
    def api_identify():
        s = db.settings()
        try:
            if request.files.get("image"):
                data = request.files["image"].read()
            elif (request.get_json(silent=True) or {}).get("camera"):
                data = vision.capture(s.get("camera_index", 0))
            else:
                return jsonify(error="send an image file or {camera: true}"), 400
            # decode before saving: only real images are stored, always re-encoded as JPEG
            try:
                data = inspection.to_jpeg(inspection.decode(data))
            except ValueError as e:
                return jsonify(error=f"Invalid image: {e}"), 400
            token = uuid.uuid4().hex + ".jpg"
            image_path("tmp_" + token).write_bytes(data)
            res = vision.identify(data, db.profiles())
            res["image_token"] = token
            return jsonify(res)
        except Exception as e:
            return jsonify(error=str(e)), 500

    @app.post("/api/inspect")
    def api_inspect():
        """Visual inspection of the photo uploaded in step 1. Creates a record; no power is applied."""
        body = request.get_json(force=True)
        token = os.path.basename(body.get("image_token") or "")
        src = image_path("tmp_" + token) if token else None
        if not src or not src.exists():
            return jsonify(error="Upload a photo first."), 400
        p = db.profile(body.get("profile_id"))
        if not p:
            return jsonify(error="Select the part profile first."), 400
        if body.get("confirmed") is not True:
            return jsonify(error="Confirm the part number before inspecting."), 400
        try:
            conf = float(db.settings().get("visual_conf", inspection.DEFAULT_CONF))
        except ValueError:
            conf = inspection.DEFAULT_CONF
        res = inspection.inspect(src.read_bytes(), conf)
        rid = db.create_session(profile_id=p["profile_id"], part_number=p["part_number"],
                                operator=operator_name(),
                                outcome=res["outcome"], status="done", mode="visual", reason=res["reason"],
                                ocr_text=body.get("ocr_text"), ocr_confidence=body.get("ocr_confidence"))
        db.finish_session(rid, res["outcome"], res["reason"], round(res["total_ms"] / 1000, 2))
        shutil.move(str(src), str(image_path(f"{rid}.jpg")))
        if res["annotated"] is not None:
            image_path(f"{rid}_annotated.jpg").write_bytes(inspection.to_jpeg(res["annotated"], 90))
        db.save_inspection(rid, res, conf, res["annotated"] is not None)
        v = db.compute_verdict(rid)
        return jsonify(record_id=rid, url=url_for("record", rid=rid), outcome=res["outcome"], reason=res["reason"],
                       annotated=url_for("record_annotated", rid=rid, w=900) if res["annotated"] is not None else None,
                       detections=[{"label": d["label"], "confidence": round(d["confidence"], 2)} for d in res["detections"]],
                       verdict={k: v[k] for k in ("verdict", "text", "short", "css", "confidence", "simulated",
                                                  "based_on", "missing", "reasons", "faults")})

    @app.get("/api/identify/preview/<token>")
    def identify_preview(token):
        p = image_path("tmp_" + os.path.basename(token))
        if not p.exists():
            abort(404)
        return send_file(p, mimetype="image/jpeg")

    @app.post("/api/sessions")
    def api_start():
        body = request.get_json(force=True)
        s = db.settings()
        operator = operator_name()  # from the login, never typed in
        token = os.path.basename(body.get("image_token") or "")

        def keep_image(rid):
            src = image_path("tmp_" + token) if token else None
            if src and src.exists():
                shutil.move(str(src), str(image_path(f"{rid}.jpg")))

        if body.get("unable"):
            p = db.profile(body.get("profile_id")) if body.get("profile_id") else None
            rid = db.create_session(profile_id=p and p["profile_id"], part_number=p and p["part_number"],
                                    operator=operator, outcome="UNABLE", status="done", mode="none",
                                    reason="Part could not be identified from its marking; no power was applied.",
                                    ocr_text=body.get("ocr_text"), ocr_confidence=body.get("ocr_confidence"))
            db.finish_session(rid, "UNABLE", "Part could not be identified from its marking; no power was applied.", 0)
            if p:
                for i, t in enumerate(p["tests"], 1):
                    db.add_result(rid, i, t, NOT_RUN, None, None)
            keep_image(rid)
            return jsonify(record_id=rid, url=url_for("record", rid=rid))

        p = db.profile(body.get("profile_id"))
        if not p:
            return jsonify(error="Unknown part profile."), 400
        if body.get("confirmed") is not True:
            # the chip is only powered after the operator has confirmed the part number
            return jsonify(error="Confirm the part number before powering the chip."), 400
        if runner.busy():
            return jsonify(error="A test is already running on this station."), 409
        mode = body.get("mode") or s.get("station_mode", "hardware")
        if mode == "simulator" and s.get("allow_simulator") != "1":
            return jsonify(error="The simulator is turned off in Settings: it creates simulated data, "
                                 "not measurements of a real chip."), 400
        scenario = body.get("scenario") or "random"
        if mode == "hardware":
            station = SerialStation(s.get("serial_port"), s.get("serial_baud", 115200))
        else:
            station = SimulatedStation(scenario, speed=float(s.get("sim_speed", 1.0)))
        # optional link to the photo inspection this chip was given first (only a visual record of the same part)
        linked = None
        vr = db.session(str(body.get("visual_record_id") or "")) if body.get("visual_record_id") else None
        if vr and not vr["deleted_at"] and vr.get("mode") == "visual" and vr.get("profile_id") == p["profile_id"]:
            linked = vr["record_id"]
        rid = db.create_session(profile_id=p["profile_id"], part_number=p["part_number"], operator=operator,
                                mode=mode, scenario=getattr(station, "scenario", None),
                                ocr_text=body.get("ocr_text"), ocr_confidence=body.get("ocr_confidence"),
                                linked_record=linked)
        if not linked:
            keep_image(rid)
        runner.start(rid, p, station)
        return jsonify(record_id=rid, url=url_for("live", rid=rid))

    @app.get("/api/sessions/<rid>")
    def api_session(rid):
        live = runner.get(rid)
        if live:
            return jsonify(live.snapshot())
        sess = get_session(rid)
        return jsonify(record_id=rid, done=sess["status"] != "running", outcome=sess["outcome"], reason=sess["reason"],
                       steps=[{"name": r["test_name"], "label": r["label"], "status": r["status"],
                               "value": r["measured_value"], "unit": r["unit"]} for r in db.results(rid)])

    @app.post("/api/sessions/<rid>/abort")
    def api_abort(rid):
        return jsonify(ok=runner.abort(rid))

    @app.post("/api/station/ping")
    def api_ping():
        s = db.settings()
        try:
            reply = SerialStation(s.get("serial_port"), s.get("serial_baud", 115200)).ping()
            return jsonify(ok=bool(reply), reply=reply or "no reply")
        except Exception as e:
            return jsonify(ok=False, reply=str(e))

    @app.get("/api/stats")
    def api_stats():
        return jsonify(db.stats())

    @app.get("/api/dashboard")
    def api_dashboard():
        try:
            days = max(7, min(366, int(request.args.get("days", 56))))
        except ValueError:
            days = 56
        return jsonify(db.dashboard(days=days))

    @app.get("/api/records/<rid>/verdict")
    def api_verdict(rid):
        get_session(rid)
        return jsonify(db.verdict(rid))

    @app.errorhandler(404)
    def not_found(e):
        on_record = request.path.startswith("/r/")
        if request.path.startswith("/api/"):
            return jsonify(error="not found"), 404
        return render_template("error.html", on_record=on_record), 404

    # ------------------------------------------------------------------ export
    def csv_response(rows, name):
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})

    @app.get("/export/sessions.csv")
    def export_sessions():
        return csv_response(db.all_sessions(), "revive_sessions.csv")

    @app.get("/export/results.csv")
    def export_results():
        return csv_response(db.all_results(), "revive_results.csv")

    return app
