"""Start the dashboard.

  Local PC :  python run.py              ->  http://127.0.0.1:5000   (this computer only)
  Hosted   :  gunicorn wsgi:app ...      (see render.yaml / README)
"""
import argparse
import logging
import os
import sys
import threading
import webbrowser

from wa_sender.config import DATA_DIR, IS_HOSTED, ensure_dirs
from wa_sender.web import create_app


def main() -> None:
    hosted = IS_HOSTED or bool(os.environ.get("PORT"))
    p = argparse.ArgumentParser(description="WhatsApp Excel Sender dashboard")
    p.add_argument("--host", default=os.environ.get("HOST") or ("0.0.0.0" if hosted else "127.0.0.1"),
                   help="127.0.0.1 = this computer only (default). 0.0.0.0 = reachable from the network "
                        "and then DASHBOARD_PASSWORD is mandatory.")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", 5000)))
    p.add_argument("--no-browser", action="store_true", help="do not open the dashboard automatically")
    a = p.parse_args()

    if a.host not in ("127.0.0.1", "localhost") and not (
            os.environ.get("DASHBOARD_PASSWORD") or os.environ.get("APP_PASSWORD")):
        sys.exit("Refusing to start: the dashboard would be reachable from the network without a password.\n"
                 "Set the DASHBOARD_PASSWORD environment variable (or use --host 127.0.0.1).")

    ensure_dirs()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(os.path.join(DATA_DIR, "wa_sender.log"), encoding="utf-8")])
    url = f"http://{'127.0.0.1' if a.host == '0.0.0.0' else a.host}:{a.port}"
    if not a.no_browser and not hosted:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f"\n  WhatsApp Sender dashboard: {url}   (press Ctrl+C to stop)\n")
    create_app().run(host=a.host, port=a.port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
