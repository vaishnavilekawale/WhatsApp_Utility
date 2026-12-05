"""Read the input Excel file, write the result report and the sample template."""
from __future__ import annotations

import os
import re
from typing import Iterable, List, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from . import storage
from .config import ATTACH_DIR, IS_HOSTED
from .models import Record, SendResult

HEADERS = ["SerialNo", "MobileNumber", "TextToRespond", "FilePathToUpload"]

# Accepted header spellings (compared after lower-casing and removing spaces/_/-)
_ALIASES = {
    "serial_no": {"serialno", "srno", "sno", "serial", "serialnumber"},
    "mobile": {"mobilenumber", "mobile", "mobileno", "phone", "phonenumber", "number"},
    "text": {"texttorespond", "text", "message", "msg"},
    "file_path": {"filepathtoupload", "filepath", "file", "attachment"},
}


def _norm(header) -> str:
    return re.sub(r"[\s_\-]", "", str(header or "")).lower()


def normalize_mobile(value, default_country_code: str = "91") -> str:
    """Digits only, with country code. Handles floats such as 9.8765e9."""
    if value is None:
        return ""
    if isinstance(value, float):
        value = int(value)
    digits = re.sub(r"\D", "", str(value))
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:                       # local number -> add country code
        digits = default_country_code + digits
    return digits


def _inside(path: str, base: str) -> bool:
    """True when `path` really lies inside `base` (symlinks and ../ resolved)."""
    try:
        base_r = os.path.realpath(base)
        return os.path.commonpath([os.path.realpath(path), base_r]) == base_r
    except ValueError:
        return False


def _cell_str(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_rows(path: str, default_country_code: str = "91", attachments_dir: str = "",
              sheet: Optional[str] = None) -> List[Record]:
    """Parse the sheet. Invalid rows are returned too, with `.error` filled."""
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[sheet] if sheet else wb.active
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if header is None:
            raise ValueError("Excel file is empty.")

        col = {}
        for idx, h in enumerate(header):
            for key, names in _ALIASES.items():
                if _norm(h) in names and key not in col:
                    col[key] = idx
        missing = [k for k in ("serial_no", "mobile", "text") if k not in col]
        if missing:
            raise ValueError("Missing required column(s): %s. Expected headers: %s"
                             % (missing, ", ".join(HEADERS)))

        out: List[Record] = []
        for row in rows:
            if row is None or all(c is None or str(c).strip() == "" for c in row):
                continue  # blank line

            def get(k):
                return row[col[k]] if k in col and col[k] < len(row) else None

            serial = _cell_str(get("serial_no")) or str(len(out) + 1)
            mobile = normalize_mobile(get("mobile"), default_country_code)
            text = _cell_str(get("text"))
            fpath = _cell_str(get("file_path")).strip('"\'').strip() or None   # "Copy as path" adds quotes
            is_url = bool(fpath) and fpath.lower().startswith(("http://", "https://"))
            if fpath and not is_url and not os.path.isabs(fpath):
                # relative name: look in the configured base folder, then in the dashboard upload folder
                # on a hosted server ONLY the uploaded-attachments folder may be used
                for base in ((ATTACH_DIR,) if IS_HOSTED else (attachments_dir, ATTACH_DIR)):
                    if base and os.path.isfile(os.path.join(base, fpath)):
                        fpath = os.path.join(base, fpath)
                        break

            error = None
            if not (8 <= len(mobile) <= 15):
                error = f"Invalid mobile number: {_cell_str(get('mobile'))!r}"
            elif not text and not fpath:
                error = "Both TextToRespond and FilePathToUpload are empty"
            elif fpath and not is_url and IS_HOSTED and os.path.isabs(fpath) and not _inside(fpath, ATTACH_DIR):
                error = ("Server paths are not allowed. Upload the file under 'Attachments' and write only its "
                         "name in the Excel, or use an https:// link")
            elif fpath and not is_url and not os.path.isfile(fpath):
                error = f"File not found: {fpath} (upload it under 'Attachments' or use a full path)"
            out.append(Record(serial, mobile, text, fpath, error))
        return out
    finally:
        wb.close()


def write_report(results: Iterable[SendResult], out_path: str) -> str:
    """Result Excel: SerialNo, Mobile, Status, Details."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.append(["SerialNo", "MobileNumber", "Status", "Details", "GeneratedAt"])
    now = storage.now()          # honours APP_TZ (e.g. Asia/Kolkata) on a UTC server
    green = PatternFill("solid", fgColor="D9F2E3")
    red = PatternFill("solid", fgColor="FADBD8")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="128C7E")
    for r in results:
        ws.append([r.serial_no, r.mobile, "SENT" if r.success else "FAILED", r.message, now])
        ws.cell(ws.max_row, 3).fill = green if r.success else red
        ws.cell(ws.max_row, 2).number_format = "@"
    for letter, width in zip("ABCDE", (12, 18, 10, 70, 20)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = "A2"
    wb.save(out_path)
    return out_path


def write_template(out_path: str) -> str:
    """Sample input file users can download and fill in."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Contacts"
    ws.append(HEADERS)
    ws.append([1, "9876543210", "Namaskar! Tumcha order dispatch zala ahe.", ""])
    ws.append([2, "919876543211", "Please find the invoice attached.", ""])  # file column: full path, e.g. C:/Files/invoice.pdf
    ws.append([3, "9876543212", "Reminder: meeting tomorrow at 11 AM.", ""])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="128C7E")
        c.alignment = Alignment(horizontal="center")
    for letter, width in zip("ABCD", (10, 18, 55, 45)):
        ws.column_dimensions[letter].width = width
    for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
        row[0].number_format = "@"
    wb.save(out_path)
    return out_path
