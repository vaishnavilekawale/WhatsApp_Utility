"""Command-line runner (no dashboard): read Excel -> send each row -> write report."""
from __future__ import annotations

import logging
import os
from datetime import datetime

from .excel_io import read_rows, write_report
from .factory import create_sender
from .models import SendResult

log = logging.getLogger(__name__)


def run(input_file: str, mode: str, cfg: dict, report_dir: str = ".") -> str:
    rows = read_rows(input_file, str(cfg.get("default_country_code", "91")),
                     cfg.get("attachments_dir", ""))
    results = [SendResult(r.serial_no, r.mobile, False, r.error) for r in rows if not r.valid]
    for bad in results:
        log.warning("Row %s skipped: %s", bad.serial_no, bad.message)
    valid = [r for r in rows if r.valid]
    log.info("%d valid rows, %d invalid rows", len(valid), len(results))

    if valid:
        with create_sender(mode, cfg) as sender:
            for rec in valid:
                res = sender.send(rec)
                results.append(res)
                log.info("Row %s -> %s : %s", rec.serial_no, "SENT" if res.success else "FAILED", res.message)

    results.sort(key=lambda r: (len(r.serial_no), r.serial_no))
    os.makedirs(report_dir, exist_ok=True)
    out = os.path.join(report_dir, f"report_{datetime.now():%Y%m%d_%H%M%S}.xlsx")
    write_report(results, out)
    log.info("Done. Sent %d / %d. Report: %s", sum(r.success for r in results), len(results), out)
    return out
