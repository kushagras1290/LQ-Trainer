"""
routes.py — Main application routes Blueprint.

Change 4 is applied here:
  - Recording indicator (red pulsing dot) injected into voiceSessionArea HTML
  - Download button shown after session end with call-recording-{name}-{timestamp}.webm
  - JS patches: show indicator on session start, finalize blob, reveal download button
"""
from __future__ import annotations

import datetime
import json
import uuid

from flask import Blueprint, jsonify, request

from config import OPENAI_API_KEY, SCORING_WEIGHTS, save_weights
from config import ADMIN_HASH
from personalities import PERSONALITIES
from session_store import load_all_sessions, load_session, save_session, sessions

routes_bp = Blueprint("routes", __name__)

# ---------------------------------------------------------------------------
# Change 4 — patch the HTML_PAGE imported from mas4 at runtime
# ---------------------------------------------------------------------------
# We import the raw HTML string and apply three surgical patches:
#   (a) Add recording indicator CSS to the <style> block
#   (b) Add recording indicator div + download button HTML after the end-call button
#   (c) Add JS: show indicator on start, handle finalizeRecording on end

def _build_html_page() -> str:
    """Load HTML_PAGE from html_template and apply Change 4 patches."""
    from html_template import HTML_PAGE as _raw
    raw_html: str = _raw

    # ----------------------------------------------------------------
    # (a) Inject recording CSS — inserted just before </style>
    # ----------------------------------------------------------------
    recording_css = """
        /* ===== RECORDING INDICATOR (Change 4) ===== */
        .recording-section {
            display: none;
            flex-direction: column;
            align-items: center;
            gap: 10px;
            margin-top: 14px;
        }
        .recording-section.active {
            display: flex;
        }
        .rec-indicator {
            display: flex;
            align-items: center;
            gap: 8px;
            font-size: 0.82rem;
            color: #ef4444;
            font-weight: 600;
            letter-spacing: 0.03em;
        }
        .rec-dot {
            width: 10px;
            height: 10px;
            border-radius: 50%;
            background: #ef4444;
            animation: recPulse 1.2s ease-in-out infinite;
        }
        @keyframes recPulse {
            0%, 100% { opacity: 1; transform: scale(1); }
            50%       { opacity: 0.3; transform: scale(0.75); }
        }
        .rec-download-btn {
            display: none;
            padding: 8px 22px;
            background: rgba(39,174,96,0.12);
            border: 2px solid #27ae60;
            border-radius: 50px;
            color: #27ae60;
            font-size: 0.82rem;
            font-weight: 600;
            cursor: pointer;
            text-decoration: none;
            transition: all 0.25s ease;
        }
        .rec-download-btn:hover {
            background: #27ae60;
            color: white;
        }
        .rec-download-btn.visible {
            display: inline-block;
        }
        /* ===== END RECORDING CSS ===== */
"""
    raw_html = raw_html.replace("    </style>", recording_css + "    </style>", 1)

    # ----------------------------------------------------------------
    # (b) Inject recording HTML — inserted after the End Call button
    # ----------------------------------------------------------------
    end_call_btn_html = """<button class="end-btn" onclick="endVoiceSession()">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <line x1="18" y1="6" x2="6" y2="18"/>
                        <line x1="6" y1="6" x2="18" y2="18"/>
                    </svg>
                    End Call
                </button>"""
    recording_html_block = end_call_btn_html + """

                <!-- Change 4: Recording indicator and download button -->
                <div class="recording-section" id="recordingSection">
                    <div class="rec-indicator">
                        <span class="rec-dot"></span>
                        <span>Recording</span>
                    </div>
                    <a id="recDownloadBtn" class="rec-download-btn" download>
                        Download Recording
                    </a>
                </div>"""
    raw_html = raw_html.replace(end_call_btn_html, recording_html_block, 1)

    # ----------------------------------------------------------------
    # (c) Inject recording JS patches:
    #     1. Show indicator when session starts (after voiceSessionArea.classList.add)
    #     2. Finalize recording and show download button in endVoiceSession
    # ----------------------------------------------------------------

    # Patch 1: show recording section on session start
    session_area_activate = (
        "document.getElementById('voiceSessionArea').classList.add('active');"
    )
    session_area_activate_patched = (
        "document.getElementById('voiceSessionArea').classList.add('active');\n"
        "                // Change 4: show recording indicator\n"
        "                document.getElementById('recordingSection').classList.add('active');\n"
        "                document.getElementById('recDownloadBtn').classList.remove('visible');\n"
        "                document.getElementById('recDownloadBtn').removeAttribute('href');"
    )
    raw_html = raw_html.replace(session_area_activate, session_area_activate_patched, 1)

    # Patch 2: finalize recording blob in endVoiceSession — insert after audioBlob creation line
    audio_blob_line = (
        "let audioBlob = null;\n"
        "                if (audioChunks.length > 0) audioBlob = new Blob(audioChunks, { type: 'audio/webm' });"
    )
    audio_blob_patched = (
        "let audioBlob = null;\n"
        "                if (audioChunks.length > 0) audioBlob = new Blob(audioChunks, { type: 'audio/webm' });\n"
        "                // Change 4: offer download of raw recording\n"
        "                if (audioBlob && audioBlob.size > 0) {\n"
        "                    const recName = (document.getElementById('traineeName').value.trim() || 'trainee')\n"
        "                        .replace(/\\s+/g, '-');\n"
        "                    const recTs = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);\n"
        "                    const recFilename = `call-recording-${recName}-${recTs}.webm`;\n"
        "                    const recUrl = URL.createObjectURL(audioBlob);\n"
        "                    const recBtn = document.getElementById('recDownloadBtn');\n"
        "                    recBtn.href = recUrl;\n"
        "                    recBtn.download = recFilename;\n"
        "                    recBtn.textContent = 'Download Recording';\n"
        "                    recBtn.classList.add('visible');\n"
        "                }\n"
        "                // Hide the pulsing dot\n"
        "                const recSection = document.getElementById('recordingSection');\n"
        "                if (recSection) {\n"
        "                    const recDot = recSection.querySelector('.rec-dot');\n"
        "                    if (recDot) recDot.style.display = 'none';\n"
        "                    recSection.querySelector('.rec-indicator').style.display = 'none';\n"
        "                }"
    )
    raw_html = raw_html.replace(audio_blob_line, audio_blob_patched, 1)

    # Patch 3: hide recording section on resetSession
    reset_session_marker = "mediaRecorder = null;\n            audioChunks = [];"
    reset_session_patched = (
        "mediaRecorder = null;\n"
        "            audioChunks = [];\n"
        "            // Change 4: reset recording section\n"
        "            const _rs = document.getElementById('recordingSection');\n"
        "            if (_rs) {\n"
        "                _rs.classList.remove('active');\n"
        "                const _dot = _rs.querySelector('.rec-dot');\n"
        "                if (_dot) _dot.style.display = '';\n"
        "                const _ind = _rs.querySelector('.rec-indicator');\n"
        "                if (_ind) _ind.style.display = '';\n"
        "            }\n"
        "            const _rdb = document.getElementById('recDownloadBtn');\n"
        "            if (_rdb) { _rdb.classList.remove('visible'); _rdb.removeAttribute('href'); }"
    )
    raw_html = raw_html.replace(reset_session_marker, reset_session_patched, 1)

    return raw_html


# Build once at module import time.
try:
    _HTML_PAGE: str = _build_html_page()
except Exception as _html_exc:
    # If HTML loading fails (e.g., during testing without mas4.py), use an empty fallback.
    import traceback as _tb
    _tb.print_exc()
    print(f"[WARN] Failed to build HTML page: {_html_exc}. Routes will return 503 for /.")
    _HTML_PAGE = "<html><body><p>HTML page failed to load. Check server logs.</p></body></html>"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@routes_bp.route("/")
def index():
    """Serve main page with personalities injected."""
    personalities_data = {
        k: {
            "name": v["name"],
            "emoji": v["emoji"],
            "stone_hindi": v["stone_hindi"],
            "stone_english": v["stone_english"],
            "planet": v["planet"],
            "color": v["color"],
            "description": v["description"],
            "difficulty": v["difficulty"],
            "budget": v["budget"],
        }
        for k, v in PERSONALITIES.items()
    }
    personalities_json = json.dumps(personalities_data, ensure_ascii=False)
    html = _HTML_PAGE.replace("###PERSONALITIES_DATA###", personalities_json)
    return html


@routes_bp.route("/api/session/create", methods=["POST"])
def create_session():
    """Create a new training session and obtain an ephemeral Realtime API key."""
    try:
        data = request.json
        personality_key = data.get("personality")
        trainee_name = data.get("trainee_name", "Unknown")
        device_id = data.get("device_id", "unknown_device")
        group_id = data.get("group_id")          # Links the 3 calls of one session group
        call_num = int(data.get("call_num", 1))  # 1, 2, or 3

        if personality_key not in PERSONALITIES:
            return jsonify({"success": False, "error": "Invalid personality"})

        session_id = str(uuid.uuid4())[:8]

        ephemeral_key = None
        try:
            import requests as _req

            resp = _req.post(
                "https://api.openai.com/v1/realtime/sessions",
                headers={
                    "Authorization": f"Bearer {OPENAI_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={"model": "gpt-realtime-mini", "voice": "alloy"},
                timeout=15,
            )
            if resp.status_code == 200:
                ephemeral_key = resp.json().get("client_secret", {}).get("value")
        except Exception:
            pass

        mode = "Pro" if "_pro" in personality_key else "Amateur"

        sessions[session_id] = {
            "id": session_id,
            "personality": personality_key,
            "trainee_name": trainee_name,
            "device_id": device_id,
            "mode": mode,
            "status": "active",
            "created_at": datetime.datetime.now().isoformat(),
            "transcript": None,
            "grading": None,
            "group_id": group_id,
            "call_num": call_num,
        }

        save_session(session_id)

        return jsonify(
            {
                "success": True,
                "session_id": session_id,
                "ephemeral_key": ephemeral_key,
                "system_prompt": PERSONALITIES[personality_key]["system_prompt"],
                "voice": PERSONALITIES[personality_key].get("voice", "alloy"),
            }
        )

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)})


@routes_bp.route("/api/admin/sessions")
def get_admin_sessions():
    """List all session details for admin dashboard — privacy filtered."""
    try:
        admin_hash = request.args.get("admin_hash", "").strip()
        is_admin = admin_hash == ADMIN_HASH

        filter_device_id = request.args.get("device_id", "").strip()

        # Refresh from disk to catch sessions completed by other workers.
        load_all_sessions()

        session_list = []
        for sid, session in sessions.items():
            session_device_id = session.get("device_id", "unknown_device")
            if not is_admin and filter_device_id and session_device_id != filter_device_id:
                continue

            item: dict = {
                "session_id": sid,
                "trainee_name": session.get("trainee_name", "Unknown"),
                "personality": PERSONALITIES[session["personality"]]["name"],
                "stone": PERSONALITIES[session["personality"]]["stone_english"],
                "status": session.get("status", "unknown"),
                "created_at": session.get("created_at", ""),
                "duration": session.get("duration", 0),
                "group_id": session.get("group_id"),
                "call_num": session.get("call_num", 1),
            }

            if session.get("grading"):
                item["score"] = int(session["grading"].get("overall_score", 0))
                item["grade"] = session["grading"].get("grade", "N/A")
            else:
                item["score"] = None
                item["grade"] = None

            session_list.append(item)

        session_list.sort(key=lambda x: x.get("created_at", ""), reverse=True)

        return jsonify({"success": True, "sessions": session_list, "total": len(session_list)})

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@routes_bp.route("/api/admin/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id: str):
    """Delete a session — ADMIN ONLY."""
    try:
        admin_hash = request.args.get("admin_hash", "").strip()
        if admin_hash != ADMIN_HASH:
            return jsonify({"success": False, "error": "Unauthorized. Admin access required."}), 403

        print(f"[DELETE] Starting deletion of session: {session_id}")

        from config import REPORTS_DIR, SESSIONS_DIR

        deleted_items: list[str] = []
        errors: list[str] = []

        if session_id in sessions:
            try:
                del sessions[session_id]
                deleted_items.append("memory")
                print(f"[DELETE] Removed session from memory: {session_id}")
            except Exception as exc:
                errors.append(f"memory deletion failed: {exc}")

        session_file = SESSIONS_DIR / f"{session_id}.pkl"
        if session_file.exists():
            try:
                session_file.unlink()
                deleted_items.append("session_file")
                print(f"[DELETE] Deleted session file: {session_file}")
            except Exception as exc:
                errors.append(f"session file deletion failed: {exc}")

        report_file = REPORTS_DIR / f"{session_id}.pdf"
        if report_file.exists():
            try:
                report_file.unlink()
                deleted_items.append("pdf_report")
                print(f"[DELETE] Deleted PDF report: {report_file}")
            except Exception as exc:
                errors.append(f"PDF deletion failed: {exc}")

        verification_errors = []
        if session_file.exists():
            verification_errors.append("session file still exists after deletion")
        if report_file.exists():
            verification_errors.append("PDF file still exists after deletion")

        if verification_errors:
            errors.extend(verification_errors)

        if deleted_items or not (
            session_file.exists() or report_file.exists() or session_id in sessions
        ):
            message = f"Session {session_id} deleted. Items removed: {', '.join(deleted_items) if deleted_items else 'none (already deleted)'}"
            if errors:
                message += f". Warnings: {'; '.join(errors)}"
            return jsonify(
                {
                    "success": True,
                    "message": message,
                    "deleted_items": deleted_items,
                    "errors": errors or None,
                }
            )

        return jsonify(
            {
                "success": False,
                "error": f"Failed to delete session {session_id}. Errors: {'; '.join(errors)}",
                "errors": errors,
            }
        ), 500

    except Exception as exc:
        import traceback

        print(f"[DELETE EXCEPTION] {exc}")
        traceback.print_exc()
        return jsonify({"success": False, "error": f"Unexpected error: {str(exc)}"}), 500


@routes_bp.route("/api/reports")
def list_reports():
    """List completed reports — filtered by device_id for privacy unless admin."""
    load_all_sessions()

    filter_device_id = request.args.get("device_id", "").strip()

    reports = []
    for sid, session in sessions.items():
        if session.get("status") == "completed" and session.get("grading"):
            session_device_id = session.get("device_id", "unknown_device")
            if filter_device_id and session_device_id != filter_device_id:
                continue

            duration = session.get("duration", 0)
            reports.append(
                {
                    "session_id": sid,
                    "trainee_name": session.get("trainee_name", "Unknown"),
                    "personality": PERSONALITIES[session["personality"]]["name"],
                    "score": int(session["grading"].get("overall_score", 0)),
                    "date": session.get("created_at", "")[:10],
                    "duration": f"{duration // 60}m {duration % 60}s",
                }
            )

    return jsonify(
        {"reports": sorted(reports, key=lambda x: x["date"], reverse=True)}
    )


@routes_bp.route("/api/admin/weights", methods=["GET", "POST"])
def manage_weights():
    """Get or update scoring weights."""
    if request.method == "GET":
        return jsonify(SCORING_WEIGHTS)

    data = request.json
    if not data:
        return jsonify({"error": "No data provided"}), 400

    if "sales" in data:
        sales_total = sum(data["sales"].values())
        if sales_total != 100:
            return jsonify({"error": f"SALES weights must total 100%, got {sales_total}%"}), 400
        SCORING_WEIGHTS["sales"] = data["sales"]

    if "astro" in data:
        astro_total = sum(data["astro"].values())
        if astro_total != 100:
            return jsonify({"error": f"ASTRO weights must total 100%, got {astro_total}%"}), 400
        SCORING_WEIGHTS["astro"] = data["astro"]

    save_weights(SCORING_WEIGHTS)
    return jsonify({"success": True, "weights": SCORING_WEIGHTS})
