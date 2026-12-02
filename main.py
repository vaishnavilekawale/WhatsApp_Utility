"""Command line (no dashboard).

  python main.py --mode dry      --input sample_input.xlsx     # test, sends nothing
  python main.py --mode personal --login                       # one-time QR scan
  python main.py --mode personal --input contacts.xlsx         # own number, hidden browser
  python main.py --mode cloud    --input contacts.xlsx         # company number (API)
"""
import argparse
import logging
import os
import sys

from wa_sender.config import DATA_DIR, ensure_dirs, load_config
from wa_sender.factory import create_sender
from wa_sender.runner import run


def main() -> int:
    p = argparse.ArgumentParser(description="Send WhatsApp messages from an Excel file")
    p.add_argument("--mode", choices=["personal", "cloud", "dry"], required=True)
    p.add_argument("--input", help="Excel file: SerialNo, MobileNumber, TextToRespond, FilePathToUpload")
    p.add_argument("--login", action="store_true", help="personal mode: scan the QR code once")
    p.add_argument("--report-dir", default=os.path.join(DATA_DIR, "reports"))
    args = p.parse_args()

    ensure_dirs()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(os.path.join(DATA_DIR, "wa_sender.log"), encoding="utf-8")])
    cfg = load_config()

    if args.login:
        if args.mode != "personal":
            print("--login only applies to --mode personal")
            return 2
        with create_sender("personal", cfg, login_mode=True):
            print("Login saved. You can now run without --login (hidden browser).")
        return 0
    if not args.input:
        print("--input is required")
        return 2
    run(args.input, args.mode, cfg, report_dir=args.report_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
