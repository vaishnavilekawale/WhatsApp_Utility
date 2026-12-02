"""Plain data objects shared by every module."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Record:
    """One row of the input Excel file (valid or invalid)."""
    serial_no: str
    mobile: str                       # digits only, with country code (919876543210)
    text: str                         # TextToRespond
    file_path: Optional[str] = None   # FilePathToUpload (optional)
    error: Optional[str] = None       # set when the row cannot be sent

    @property
    def valid(self) -> bool:
        return self.error is None


@dataclass
class SendResult:
    serial_no: str
    mobile: str
    success: bool
    message: str = ""                 # message id on success / error text on failure
