"""Start the ReVIVE station web app.

    python run.py                 # http://localhost:5000
    python run.py --host 0.0.0.0  # reachable from phones on the same network (for QR scanning)
    python run.py --reset-password NAME   # forgotten password: set a new one on the station
"""
import argparse

from revive import create_app

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--data", default=None, help="folder for the SQLite database and images")
    ap.add_argument("--reset-password", metavar="USERNAME",
                    help="set a new password for an account (creates it as admin if missing), then exit")
    a = ap.parse_args()
    app = create_app(data_dir=a.data)
    if a.reset_password:
        from revive.auth import cli_reset_password
        cli_reset_password(app.extensions["revive_db"], a.reset_password)
        raise SystemExit(0)
    print(f"ReVIVE station running on http://{a.host}:{a.port}")
    app.run(host=a.host, port=a.port, threaded=True, debug=False)
