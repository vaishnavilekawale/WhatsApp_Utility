"""Start the dashboard:   python run.py        ->  http://127.0.0.1:5000"""
import argparse
import logging
import threading
import webbrowser

from wa_sender.config import ensure_dirs
from wa_sender.web import create_app


def main() -> None:
    p = argparse.ArgumentParser(description="WhatsApp Excel Sender dashboard")
    p.add_argument("--host", default="127.0.0.1",
                   help="keep 127.0.0.1 (this computer only). The dashboard has no login screen.")
    p.add_argument("--port", type=int, default=5000)
    p.add_argument("--no-browser", action="store_true", help="do not open the dashboard automatically")
    a = p.parse_args()

    ensure_dirs()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler("data/wa_sender.log", encoding="utf-8")])
    url = f"http://{a.host}:{a.port}"
    if not a.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f"\n  WhatsApp Sender dashboard: {url}   (press Ctrl+C to stop)\n")
    create_app().run(host=a.host, port=a.port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
