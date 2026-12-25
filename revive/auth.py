"""Login, roles (admin / operator) and user management for the ReVIVE station.

- Passwords are stored only as salted scrypt hashes (werkzeug); nobody, not even an admin, can read one back.
- The first admin account is created on /setup, which only works on the station computer itself (localhost)
  while no account exists. A forgotten password is reset on the station with:  python run.py --reset-password NAME
- QR record pages stay public and read-only, so a phone that scans a chip label needs no login.
"""
import re
import secrets
import time
from datetime import timedelta
from pathlib import Path

from flask import abort, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

MIN_PASSWORD = 8
MAX_PASSWORD = 128
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
ROLES = ("admin", "operator")
LOCAL_ADDRS = {"127.0.0.1", "::1", "localhost"}
MAX_TRIES, LOCK_SECONDS = 5, 60

# pages anyone may open without logging in (read-only; what a phone needs after scanning a QR label)
PUBLIC = {"static", "login", "setup", "manifest", "record", "record_report", "record_image",
          "record_annotated", "qr_svg", "qr_png"}
# pages and actions only an admin may use
ADMIN_ONLY = {"settings", "toggle_golden", "apply_limits", "import_profile", "users", "user_add", "user_update",
              "recycle_bin", "records_trash", "records_restore", "records_purge"}

_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


def hash_password(pw):
    return generate_password_hash(pw)


def password_problem(pw, confirm=None):
    if len(pw or "") < MIN_PASSWORD:
        return f"The password must have at least {MIN_PASSWORD} characters."
    if len(pw) > MAX_PASSWORD:
        return f"The password can have at most {MAX_PASSWORD} characters."
    if confirm is not None and pw != confirm:
        return "The two passwords are not the same."
    return None


def username_problem(name):
    if not USERNAME_RE.match(name or ""):
        return "Username: 3–32 characters, letters, digits, dot, dash or underscore."
    return None


def _secret_key(data_dir):
    """Random key kept next to the database, so logins survive a restart but differ per station."""
    f = Path(data_dir) / "secret_key"
    if not f.exists():
        f.write_text(secrets.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


def _safe_next(target):
    """Only allow going back to a page on this station (no open redirect)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("dashboard")


def _is_local():
    return (request.remote_addr or "") in LOCAL_ADDRS


def _wants_json():
    return request.path.startswith("/api/")


def init(app, db, data_dir):
    app.secret_key = _secret_key(data_dir)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      PERMANENT_SESSION_LIFETIME=timedelta(days=7))
    failures = {}  # (ip, username) -> [wrong tries, locked until]

    def login_as(u):
        session.clear()  # new session id on login
        session["uid"] = u["user_id"]
        session["ver"] = u["session_ver"]
        db.touch_login(u["user_id"])

    @app.before_request
    def guard():
        g.user = None
        uid = session.get("uid")
        if uid:
            u = db.user(uid)
            # a disabled account, or a password changed elsewhere, ends this login at once
            if u and u["active"] and u["session_ver"] == session.get("ver"):
                g.user = u
            else:
                session.clear()
        ep = request.endpoint
        if ep is None:  # unknown URL: let the 404 page answer
            return None
        if db.user_count() == 0:
            if ep in ("setup", "static", "manifest"):
                return None
            if _wants_json():
                return jsonify(error="Create the admin account first (open /setup on the station)."), 401
            return redirect(url_for("setup"))
        if ep in PUBLIC:
            if ep == "record" and request.args.get("view") == "full" and not g.user:
                return redirect(url_for("login", next=request.full_path.rstrip("?")))
            return None
        if not g.user:
            if _wants_json():
                return jsonify(error="Log in first."), 401
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        if ep in ADMIN_ONLY and g.user["role"] != "admin":
            if _wants_json():
                return jsonify(error="Only an admin can do this."), 403
            abort(403)
        return None

    @app.context_processor
    def inject_user():
        return {"current_user": g.get("user"), "is_admin": bool(g.get("user") and g.user["role"] == "admin")}

    @app.errorhandler(403)
    def forbidden(_e):
        if _wants_json():
            return jsonify(error="Only an admin can do this."), 403
        return render_template("forbidden.html"), 403

    # ------------------------------------------------------------- first run
    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if db.user_count() > 0:
            return redirect(url_for("login"))
        error, form = None, {}
        if not _is_local():
            return render_template("setup.html", remote=True, error=None, form={}), 403
        if request.method == "POST":
            form = {k: (request.form.get(k) or "").strip() for k in ("username", "display_name")}
            pw, pw2 = request.form.get("password") or "", request.form.get("confirm") or ""
            error = (username_problem(form["username"])
                     or (None if 1 <= len(form["display_name"]) <= 60 else "Enter your name (up to 60 characters).")
                     or password_problem(pw, pw2))
            if not error and db.user_count() == 0:
                uid = db.create_user(form["username"], form["display_name"], hash_password(pw), "admin")
                login_as(db.user(uid))
                return redirect(url_for("dashboard"))
        return render_template("setup.html", remote=False, error=error, form=form), (400 if error else 200)

    # ------------------------------------------------------------- login / logout
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if db.user_count() == 0:
            return redirect(url_for("setup"))
        nxt = request.values.get("next") or ""
        if g.user:
            return redirect(_safe_next(nxt))
        error, name = None, ""
        if request.method == "POST":
            name = (request.form.get("username") or "").strip()
            pw = request.form.get("password") or ""
            key = (request.remote_addr, name.lower())
            f = failures.get(key)
            if f and f[1] > time.time():
                error = "Too many wrong tries. Wait a minute, then try again."
            else:
                row = db.user_login_row(name)
                ok = check_password_hash(row["password_hash"] if row else _DUMMY_HASH, pw) and bool(row and row["active"])
                if ok:
                    failures.pop(key, None)
                    login_as(row)
                    session.permanent = bool(request.form.get("remember"))
                    return redirect(_safe_next(nxt))
                n = (f[0] if f else 0) + 1
                failures[key] = [n, time.time() + LOCK_SECONDS if n >= MAX_TRIES else 0]
                error = "Wrong username or password, or the account is disabled."
        return render_template("login.html", error=error, username=name, next=nxt), (401 if error else 200)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ------------------------------------------------------------- own account
    @app.route("/account", methods=["GET", "POST"])
    def account():
        msg = error = None
        if request.method == "POST":
            u = db.user_login_row(g.user["username"])
            name = (request.form.get("display_name") or "").strip()
            new, new2 = request.form.get("password") or "", request.form.get("confirm") or ""
            if not 1 <= len(name) <= 60:
                error = "Enter your name (up to 60 characters)."
            elif new and not check_password_hash(u["password_hash"], request.form.get("current") or ""):
                error = "The current password is wrong."
            elif new and password_problem(new, new2):
                error = password_problem(new, new2)
            else:
                f = {"display_name": name}
                if new:
                    f["password_hash"] = hash_password(new)
                db.update_user(u["user_id"], **f)
                fresh = db.user(u["user_id"])
                session["ver"] = fresh["session_ver"]  # keep this login; other logins of this account end
                g.user = fresh
                msg = "Password changed. Other logins of this account were signed out." if new else "Saved."
        return render_template("account.html", msg=msg, error=error), (400 if error else 200)

    # ------------------------------------------------------------- admin: users
    @app.get("/admin/users")
    def users():
        return render_template("users.html", users=db.users(), roles=ROLES, msg=request.args.get("msg"),
                               error=request.args.get("error"), form={})

    @app.post("/admin/users")
    def user_add():
        form = {k: (request.form.get(k) or "").strip() for k in ("username", "display_name", "role")}
        pw, pw2 = request.form.get("password") or "", request.form.get("confirm") or ""
        error = (username_problem(form["username"])
                 or (None if 1 <= len(form["display_name"]) <= 60 else "Enter the person's name (up to 60 characters).")
                 or (None if form["role"] in ROLES else "Pick a role.")
                 or password_problem(pw, pw2)
                 or ("That username is already taken." if db.user_login_row(form["username"]) else None))
        if error:
            return render_template("users.html", users=db.users(), roles=ROLES, msg=None, error=error, form=form), 400
        db.create_user(form["username"], form["display_name"], hash_password(pw), form["role"])
        return redirect(url_for("users", msg=f"Account {form['username']} created. Give them the password in person."))

    @app.post("/admin/users/<int:uid>")
    def user_update(uid):
        u = db.user(uid) or abort(404)
        action = request.form.get("action")
        me = uid == g.user["user_id"]
        last_admin = u["role"] == "admin" and u["active"] and db.user_count(admins_only=True) <= 1

        def back(**kw):
            return redirect(url_for("users", **kw))

        if action == "password":
            p = password_problem(request.form.get("password") or "", request.form.get("confirm") or "")
            if p:
                return back(error=p)
            db.update_user(uid, password_hash=hash_password(request.form["password"]))
            if me:
                session["ver"] = db.user(uid)["session_ver"]
            return back(msg=f"New password set for {u['username']}. Their other logins were signed out.")
        if action == "role":
            role = request.form.get("role")
            if role not in ROLES:
                return back(error="Pick a role.")
            if role != u["role"] and (me or last_admin):
                return back(error="You cannot change your own role or remove the last admin.")
            db.update_user(uid, role=role)
            return back(msg=f"{u['username']} is now {role}.")
        if action == "toggle":
            if u["active"] and (me or last_admin):
                return back(error="You cannot disable your own account or the last admin.")
            db.update_user(uid, active=0 if u["active"] else 1)
            return back(msg=f"{u['username']} {'disabled' if u['active'] else 'enabled'}.")
        return back(error="Unknown action.")


def cli_reset_password(db, username):
    """Run on the station itself: set a new password for an account (creates it as admin if it is missing)."""
    import getpass
    p = username_problem(username)
    if p:
        raise SystemExit(p)
    pw = getpass.getpass(f"New password for {username}: ")
    p = password_problem(pw, getpass.getpass("Type it again: "))
    if p:
        raise SystemExit(p)
    row = db.user_login_row(username)
    if row:
        db.update_user(row["user_id"], password_hash=hash_password(pw), active=1)
        print(f"Password changed for {username}; the account is enabled. Other logins were signed out.")
    else:
        db.create_user(username, username, hash_password(pw), "admin")
        print(f"Admin account {username} created.")
