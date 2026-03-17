"""
config.py — Application constants, OpenAI client, and scoring-weight persistence.
No local imports. Import this module everywhere else.
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

from dotenv import load_dotenv
import openai

load_dotenv()

# ---------------------------------------------------------------------------
# Security constants
# ---------------------------------------------------------------------------
ADMIN_HASH: str = "4937c60064b2f2bc7357f6cb89796d30203e1f26e764d192f5642ce17d55502d"

MASTER_DEV_CREDENTIALS: dict[str, str] = {
    "username": "sinku",
    # SHA-256("$inKu_94")
    "password_hash": "3dba197ce0f7f956bc35563ee09b720b7ae22474754e91c13c08672ebe547a49",
}

# ---------------------------------------------------------------------------
# Persistent file paths
# ---------------------------------------------------------------------------
USERS_DB_FILE = Path("/var/data/admin_users.json")
AUDIT_LOG_FILE = Path("/var/data/admin_login_audit.log")
WEIGHTS_FILE = Path("/var/data/scoring_weights.json")
REPORTS_DIR = Path("/var/data/reports")
SESSIONS_DIR = Path("/var/data/sessions_data")

# Ensure directories exist at import time so callers never have to worry.
REPORTS_DIR.mkdir(exist_ok=True, parents=True)
SESSIONS_DIR.mkdir(exist_ok=True, parents=True)

# ---------------------------------------------------------------------------
# OpenAI
# ---------------------------------------------------------------------------
OPENAI_API_KEY: str | None = os.getenv("OPENAI_API_KEY")
openai_client = openai.OpenAI(api_key=OPENAI_API_KEY)

# ---------------------------------------------------------------------------
# User-DB helpers (here to keep config self-contained)
# ---------------------------------------------------------------------------

def load_users_db() -> dict:
    """Load admin users from JSON file, creating defaults on first run."""
    if not USERS_DB_FILE.exists():
        default_users: dict = {
            "admin": {
                # SHA-256("gempundit123")
                "password_hash": "a665a45920422f9d417e4867efdc4fb8a04a1f3fff1fa07e998e86f7f7a27ae3",
                "role": "admin",
                "created_at": datetime.datetime.now().isoformat(),
                "created_by": "system",
            }
        }
        save_users_db(default_users)
        return default_users

    try:
        with open(USERS_DB_FILE, "r") as fh:
            return json.load(fh)
    except Exception as exc:
        print(f"[ERROR] Failed to load users database: {exc}")
        return {}


def save_users_db(users: dict) -> None:
    """Persist admin users to JSON file."""
    try:
        USERS_DB_FILE.parent.mkdir(exist_ok=True, parents=True)
        with open(USERS_DB_FILE, "w") as fh:
            json.dump(users, fh, indent=2)
        print("[INFO] Users database saved")
    except Exception as exc:
        print(f"[ERROR] Failed to save users database: {exc}")


# ---------------------------------------------------------------------------
# Scoring-weight helpers
# ---------------------------------------------------------------------------

def _default_weights() -> dict:
    """Return factory-default scoring weights.

    Change 3: Updated weights now include agentApproach as a 10th scored category.
    Sales total  = 9+9+13+10+9+9+9+9+13+10 = 100
    Astro total  = 9+5+13+13+7+9+7+7+10+10+10 = 100
    """
    return {
        "sales": {
            "gemstone": 9,
            "caratWeight": 9,
            "budget": 13,
            "objectionHandling": 10,
            "whatsappNumber": 9,
            "professionalism": 9,
            "opening": 9,
            "closing": 9,
            "accuracy": 13,
            "agentApproach": 10,
        },
        "astro": {
            "gemstone": 9,
            "caratWeight": 5,
            "budget": 13,
            "objectionHandling": 13,
            "whatsappNumber": 7,
            "professionalism": 9,
            "opening": 7,
            "closing": 7,
            "astroDetailing": 10,
            "accuracy": 10,
            "agentApproach": 10,
        },
    }


def load_weights() -> dict:
    """Load scoring weights from disk, falling back to defaults."""
    if not WEIGHTS_FILE.exists():
        return _default_weights()

    try:
        with open(WEIGHTS_FILE, "r") as fh:
            weights = json.load(fh)
        print("[INFO] Loaded scoring weights from disk")
        return weights
    except Exception as exc:
        print(f"[ERROR] Failed to load weights file: {exc}")
        return _default_weights()


def save_weights(weights: dict) -> None:
    """Persist scoring weights to disk."""
    try:
        WEIGHTS_FILE.parent.mkdir(exist_ok=True, parents=True)
        with open(WEIGHTS_FILE, "w") as fh:
            json.dump(weights, fh, indent=2)
        print("[INFO] Scoring weights saved to disk")
    except Exception as exc:
        print(f"[ERROR] Failed to save weights file: {exc}")


# ---------------------------------------------------------------------------
# Module-level scoring weights (single source of truth)
# ---------------------------------------------------------------------------
SCORING_WEIGHTS: dict = load_weights()
