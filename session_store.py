"""
session_store.py — In-memory session dict + pickle persistence helpers.
Imports only from config.py (no circular deps).
"""
from __future__ import annotations

import pickle
from pathlib import Path

from config import SESSIONS_DIR

# ---------------------------------------------------------------------------
# In-memory store — shared across all modules via import
# ---------------------------------------------------------------------------
sessions: dict = {}


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def save_session(session_id: str) -> None:
    """Pickle a session to disk so it survives worker restarts."""
    try:
        session_file: Path = SESSIONS_DIR / f"{session_id}.pkl"
        with open(session_file, "wb") as fh:
            pickle.dump(sessions[session_id], fh)
        print(f"[DEBUG] Saved session {session_id} to disk")
    except Exception as exc:
        print(f"[ERROR] Failed to save session {session_id}: {exc}")


def load_session(session_id: str) -> dict | None:
    """Load a single session from disk into memory if not already present."""
    if session_id in sessions:
        return sessions[session_id]

    session_file: Path = SESSIONS_DIR / f"{session_id}.pkl"
    if not session_file.exists():
        return None

    try:
        with open(session_file, "rb") as fh:
            session_data: dict = pickle.load(fh)
        sessions[session_id] = session_data
        print(f"[DEBUG] Loaded session {session_id} from disk")
        return session_data
    except Exception as exc:
        print(f"[ERROR] Failed to load session {session_id}: {exc}")
        return None


def load_all_sessions() -> None:
    """Bulk-load every session pickle on worker startup."""
    count = 0
    for session_file in SESSIONS_DIR.glob("*.pkl"):
        session_id = session_file.stem
        if session_id in sessions:
            continue
        try:
            with open(session_file, "rb") as fh:
                sessions[session_id] = pickle.load(fh)
            count += 1
        except Exception as exc:
            print(f"[ERROR] Failed to load {session_file}: {exc}")

    if count > 0:
        print(f"[INFO] Loaded {count} sessions from disk on startup")


# Eagerly load all sessions when this module is first imported.
load_all_sessions()
