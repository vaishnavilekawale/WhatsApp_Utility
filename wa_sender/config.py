"""Configuration loading / saving (config.yaml) and project paths."""
from __future__ import annotations

import copy
import os
import threading
from typing import Any, Dict

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_dotenv(path: str) -> int:
    """Read KEY=VALUE lines from a .env file into os.environ (existing variables always win).
    Lets you set DASHBOARD_PASSWORD etc. on your own PC without touching Windows settings."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return 0
    n = 0
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            n += 1
    return n


load_dotenv(os.path.join(ROOT, ".env"))
CONFIG_PATH = os.environ.get("WA_CONFIG") or os.path.join(ROOT, "config.yaml")
DATA_DIR = os.environ.get("WA_DATA_DIR") or os.path.join(ROOT, "data")  # env overrides are used by tests
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
REPORT_DIR = os.path.join(DATA_DIR, "reports")
ATTACH_DIR = os.path.join(DATA_DIR, "attachments")   # files uploaded from the dashboard
DB_PATH = os.path.join(DATA_DIR, "wa_sender.db")
USE_DB = bool((os.environ.get("DATABASE_URL") or "").strip())          # Neon / Postgres in use
IS_HOSTED = bool(os.environ.get("RENDER") or os.environ.get("WA_HOSTED"))  # running on a web host

DEFAULTS: Dict[str, Any] = {
    "default_country_code": "91",
    "attachments_dir": "",            # base folder for relative FilePathToUpload values
    "personal": {
        "profile_dir": "data/wa_profile",
        "headless": True,
        "browser_channel": "chrome",  # "" = bundled Chromium
        "min_delay_sec": 4,
        "max_delay_sec": 8,
        "debug_screenshots": False,   # save a screenshot after every file send (data/debug)
        "page_load_timeout_sec": 60,
    },
    "cloud_api": {
        "access_token": "",
        "phone_number_id": "",
        "api_version": "v21.0",
        "base_url": "https://graph.facebook.com",
        "use_template": False,
        "template_name": "hello_world",
        "template_language": "en",
        "retries": 3,
        "timeout_sec": 60,
    },
}

# keys the dashboard is allowed to change
EDITABLE = {
    "default_country_code": str,
    "attachments_dir": str,
    "personal": {"headless": bool, "browser_channel": str, "min_delay_sec": float,
                 "max_delay_sec": float},
    "cloud_api": {"access_token": str, "phone_number_id": str, "api_version": str,
                  "use_template": bool, "template_name": str, "template_language": str},
}

_lock = threading.Lock()


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def resolve(path: str) -> str:
    """Relative paths are relative to the project folder."""
    if not path:
        return path
    return path if os.path.isabs(path) else os.path.normpath(os.path.join(ROOT, path))


def load_raw() -> dict:
    if USE_DB:                       # settings live in the database on a hosted server
        from . import storage
        return storage.load_settings()
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except FileNotFoundError:
        return {}


def load_config() -> dict:
    """Defaults + config.yaml (+ env var WA_CLOUD_TOKEN), with absolute paths."""
    cfg = _merge(DEFAULTS, load_raw())
    cfg["personal"]["profile_dir"] = resolve(cfg["personal"]["profile_dir"])
    if os.environ.get("WA_CLOUD_TOKEN"):            # environment variables win over saved settings
        cfg["cloud_api"]["access_token"] = os.environ["WA_CLOUD_TOKEN"]
    if os.environ.get("WA_PHONE_NUMBER_ID"):
        cfg["cloud_api"]["phone_number_id"] = os.environ["WA_PHONE_NUMBER_ID"]
    return cfg


def _coerce(value, typ):
    if typ is bool:
        return value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
    if typ is float:
        return float(value)
    return str(value).strip()


def save_settings(changes: dict) -> None:
    """Merge whitelisted changes into config.yaml."""
    with _lock:
        raw = _merge(DEFAULTS, load_raw())

        def apply(schema: dict, src: dict, dst: dict):
            for key, typ in schema.items():
                if key not in src:
                    continue
                if isinstance(typ, dict):
                    apply(typ, src[key] or {}, dst.setdefault(key, {}))
                else:
                    dst[key] = _coerce(src[key], typ)

        apply(EDITABLE, changes, raw)
        p = raw["personal"]
        if p["min_delay_sec"] < 0 or p["max_delay_sec"] < p["min_delay_sec"]:
            raise ValueError("Delay values are invalid (max must be >= min >= 0).")
        if USE_DB:
            from . import storage
            storage.save_settings_json(raw)
        else:
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                yaml.safe_dump(raw, fh, sort_keys=False, allow_unicode=True)


def ensure_dirs() -> None:
    example = os.path.join(ROOT, "config.example.yaml")
    if CONFIG_PATH == os.path.join(ROOT, "config.yaml") and not os.path.exists(CONFIG_PATH) \
            and os.path.exists(example):
        import shutil
        shutil.copyfile(example, CONFIG_PATH)       # first run: create config.yaml from the template
    for d in (DATA_DIR, UPLOAD_DIR, REPORT_DIR, ATTACH_DIR):
        os.makedirs(d, exist_ok=True)
