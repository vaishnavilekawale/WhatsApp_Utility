"""Chooses the sender implementation. Add new providers here."""
from __future__ import annotations

from .base import WhatsAppSender

MODES = {
    "personal": "Own WhatsApp number (free, browser automation)",
    "cloud": "Company number (official WhatsApp Business Cloud API)",
    "dry": "Dry run (simulation, sends nothing)",
}


def create_sender(mode: str, cfg: dict, login_mode: bool = False) -> WhatsAppSender:
    mode = mode.lower()
    if mode in ("personal", "own"):
        from .providers.personal import PersonalNumberSender
        return PersonalNumberSender(cfg, login_mode=login_mode)
    if mode in ("cloud", "company"):
        from .providers.cloud_api import CloudApiSender
        return CloudApiSender(cfg)
    if mode == "dry":
        from .providers.dry_run import DryRunSender
        return DryRunSender(cfg)
    raise ValueError(f"Unknown mode '{mode}'. Use: personal | cloud | dry")
