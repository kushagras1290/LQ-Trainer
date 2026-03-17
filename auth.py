"""
auth.py — Admin authentication and user-management Blueprint.
Imports only from config.py (no circular deps).
"""
from __future__ import annotations

import datetime
import hashlib

from flask import Blueprint, jsonify, request

from config import (
    ADMIN_HASH,
    AUDIT_LOG_FILE,
    MASTER_DEV_CREDENTIALS,
    load_users_db,
    save_users_db,
)

auth_bp = Blueprint("auth", __name__)

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

# Developer-key hash used by the audit-log endpoint.
# Fallback plaintext accepted for initial setup; replace hash in production.
_DEVELOPER_KEY_HASH: str = (
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
)
_DEVELOPER_KEY_FALLBACK: str = "gempundit_dev_2024"


def _log_admin_login(
    username: str,
    ip_address: str,
    user_agent: str,
    success: bool = True,
) -> None:
    """Append a timestamped entry to the admin audit log."""
    try:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        status = "SUCCESS" if success else "FAILED"
        entry = (
            f"[{timestamp}] {status} - User: {username} | "
            f"IP: {ip_address} | Agent: {user_agent}\n"
        )
        with open(AUDIT_LOG_FILE, "a") as fh:
            fh.write(entry)
        print(f"[AUDIT] Login {status}: {username} from {ip_address}")
    except Exception as exc:
        print(f"[ERROR] Failed to write audit log: {exc}")


def _find_username_case_insensitive(
    users_db: dict, username_lower: str
) -> str | None:
    """Return the canonical username key for a case-insensitive lookup."""
    for db_username in users_db:
        if db_username.lower() == username_lower:
            return db_username
    return None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@auth_bp.route("/api/admin/auth", methods=["POST"])
def admin_auth():
    """Authenticate admin user with username and password."""
    try:
        print("\n[ADMIN AUTH] === LOGIN ATTEMPT START ===")

        data = request.json
        username = data.get("username", "").strip()
        password = data.get("password", "").strip()

        print(f"[ADMIN AUTH] Username (original): {username}")
        print(f"[ADMIN AUTH] Password length: {len(password)}")

        ip_address = request.headers.get("X-Forwarded-For", request.remote_addr)
        user_agent = request.headers.get("User-Agent", "Unknown")

        if not username or not password:
            print("[ADMIN AUTH] Missing username or password")
            _log_admin_login(username or "unknown", ip_address, user_agent, success=False)
            return jsonify({"success": False, "error": "Username and password required"}), 400

        username_lower = username.lower()
        print(f"[ADMIN AUTH] Username (normalized): {username_lower}")

        password_hash = hashlib.sha256(password.encode()).hexdigest()
        print(f"[ADMIN AUTH] Provided password hash: {password_hash[:16]}...")

        # --- Master developer check ---
        is_master_dev = (
            username_lower == MASTER_DEV_CREDENTIALS["username"].lower()
            and password_hash == MASTER_DEV_CREDENTIALS["password_hash"]
        )
        print(f"[ADMIN AUTH] Is master dev: {is_master_dev}")

        if is_master_dev:
            print("[ADMIN AUTH] Master developer login SUCCESS")
            print("[ADMIN AUTH] === LOGIN ATTEMPT END ===\n")
            _log_admin_login(username, ip_address, user_agent, success=True)
            return jsonify(
                {
                    "success": True,
                    "admin_hash": ADMIN_HASH,
                    "username": MASTER_DEV_CREDENTIALS["username"],
                    "role": "developer",
                }
            )

        # --- Regular admin user check ---
        users_db = load_users_db()
        print(f"[ADMIN AUTH] Total users in database: {len(users_db)}")
        print(f"[ADMIN AUTH] Users in DB: {list(users_db.keys())}")

        actual_username = _find_username_case_insensitive(users_db, username_lower)
        print(f"[ADMIN AUTH] User '{username_lower}' found: {actual_username is not None}")

        if actual_username:
            stored_hash = users_db[actual_username]["password_hash"]
            user_role = users_db[actual_username].get("role", "admin")

            print(f"[ADMIN AUTH] Actual username in DB: {actual_username}")
            print(f"[ADMIN AUTH] Stored hash: {stored_hash[:16]}...")
            print(f"[ADMIN AUTH] Provided hash: {password_hash[:16]}...")
            print(f"[ADMIN AUTH] Hashes match: {stored_hash == password_hash}")
            print(f"[ADMIN AUTH] User role: {user_role}")

            if stored_hash == password_hash:
                print("[ADMIN AUTH] Regular admin login SUCCESS")
                print("[ADMIN AUTH] === LOGIN ATTEMPT END ===\n")
                _log_admin_login(actual_username, ip_address, user_agent, success=True)
                return jsonify(
                    {
                        "success": True,
                        "admin_hash": ADMIN_HASH,
                        "username": actual_username,
                        "role": user_role,
                    }
                )
            else:
                print("[ADMIN AUTH] Password hash MISMATCH")
        else:
            print("[ADMIN AUTH] User NOT FOUND in database")

        print("[ADMIN AUTH] Login FAILED")
        print("[ADMIN AUTH] === LOGIN ATTEMPT END ===\n")
        _log_admin_login(username, ip_address, user_agent, success=False)
        return jsonify({"success": False, "error": "Invalid credentials"}), 401

    except Exception as exc:
        print(f"[ADMIN AUTH] EXCEPTION: {exc}")
        print("[ADMIN AUTH] === LOGIN ATTEMPT END ===\n")
        return jsonify({"success": False, "error": str(exc)}), 500


@auth_bp.route("/api/admin/audit-logs")
def get_audit_logs():
    """Return admin login audit logs — DEVELOPER ONLY."""
    try:
        dev_password = request.args.get("dev_key", "")
        dev_hash = hashlib.sha256(dev_password.encode()).hexdigest()

        if dev_hash != _DEVELOPER_KEY_HASH and dev_password != _DEVELOPER_KEY_FALLBACK:
            return jsonify({"error": "Unauthorized"}), 403

        if not AUDIT_LOG_FILE.exists():
            return jsonify({"logs": [], "message": "No login attempts yet"})

        with open(AUDIT_LOG_FILE, "r") as fh:
            logs = fh.readlines()

        return jsonify({"total_logins": len(logs), "logs": logs[-100:]})

    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@auth_bp.route("/api/admin/users", methods=["GET", "POST"])
def manage_users():
    """List all admin users (GET) or create a new one (POST)."""
    try:
        # Support admin_hash from either query param or JSON body.
        if request.method == "POST":
            admin_hash = (request.json or {}).get("admin_hash", "")
        else:
            admin_hash = request.args.get("admin_hash", "")

        if admin_hash != ADMIN_HASH:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

        users_db = load_users_db()

        if request.method == "GET":
            # Omit password hashes and hide developer-role accounts.
            users_list = [
                {
                    "username": uname,
                    "role": udata.get("role", "admin"),
                    "created_at": udata.get("created_at", "Unknown"),
                    "created_by": udata.get("created_by", "Unknown"),
                }
                for uname, udata in users_db.items()
                if udata.get("role") != "developer"
            ]
            return jsonify({"success": True, "users": users_list})

        # POST: create new user
        data = request.json
        new_username = data.get("username", "").strip()
        new_password = data.get("password", "").strip()
        new_role = data.get("role", "admin").strip()
        created_by = data.get("requester_username") or data.get("created_by", "Unknown")

        if not new_username or not new_password:
            return jsonify({"success": False, "error": "Username and password required"}), 400

        if len(new_password) < 6:
            return jsonify({"success": False, "error": "Password must be at least 6 characters"}), 400

        # Case-insensitive duplicate check.
        new_username_lower = new_username.lower()
        existing_map = {uname.lower(): uname for uname in users_db}
        if new_username_lower in existing_map:
            existing = existing_map[new_username_lower]
            return jsonify(
                {
                    "success": False,
                    "error": f"Username already exists as '{existing}' (usernames are case-insensitive)",
                }
            ), 400

        if new_role not in ("admin", "viewer", "manager"):
            return jsonify({"success": False, "error": "Invalid role. Must be admin, viewer, or manager"}), 400

        if new_role == "developer":
            return jsonify({"success": False, "error": "Cannot create developer role users"}), 403

        password_hash = hashlib.sha256(new_password.encode()).hexdigest()
        users_db[new_username] = {
            "password_hash": password_hash,
            "role": new_role,
            "created_at": datetime.datetime.now().isoformat(),
            "created_by": created_by,
        }
        save_users_db(users_db)
        print(f"[USER CREATED] Username: {new_username}, Role: {new_role}, Hash: {password_hash[:16]}...")

        return jsonify(
            {
                "success": True,
                "message": f"User '{new_username}' created successfully",
                "user": {
                    "username": new_username,
                    "role": new_role,
                    "created_at": users_db[new_username]["created_at"],
                    "created_by": created_by,
                },
            }
        )

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@auth_bp.route("/api/admin/users/<username>", methods=["PUT", "DELETE"])
def modify_user(username: str):
    """Update (PUT) or delete (DELETE) a specific admin user."""
    try:
        print(f"\n[MODIFY USER] === REQUEST START ===")
        print(f"[MODIFY USER] Method: {request.method}")
        print(f"[MODIFY USER] Username: {username}")
        print(f"[MODIFY USER] Content-Type: {request.content_type}")

        data = request.json or {}
        admin_hash_query = request.args.get("admin_hash", "")
        admin_hash_body = data.get("admin_hash", "")
        admin_hash = admin_hash_query or admin_hash_body

        print(f"[MODIFY USER] Query params: {dict(request.args)}")
        print(f"[MODIFY USER] JSON body keys: {list(data.keys())}")
        print(f"[MODIFY USER] Hash from query: {admin_hash_query[:16] if admin_hash_query else 'None'}...")
        print(f"[MODIFY USER] Hash from body: {admin_hash_body[:16] if admin_hash_body else 'None'}...")
        print(f"[MODIFY USER] Final hash: {admin_hash[:16] if admin_hash else 'None'}...")
        print(f"[MODIFY USER] Expected hash: {ADMIN_HASH[:16]}...")
        print(f"[MODIFY USER] Hashes match: {admin_hash == ADMIN_HASH}")

        if admin_hash != ADMIN_HASH:
            print("[MODIFY USER] Authorization FAILED")
            print("[MODIFY USER] === REQUEST END ===\n")
            return jsonify({"success": False, "error": "Unauthorized"}), 403

        print("[MODIFY USER] Authorization SUCCESS")

        users_db = load_users_db()
        username_lower = username.lower()
        actual_username = _find_username_case_insensitive(users_db, username_lower)

        print(f"[MODIFY USER] Looking for username: {username}")
        print(f"[MODIFY USER] Found actual username: {actual_username}")

        if not actual_username:
            print("[MODIFY USER] User not found")
            return jsonify({"success": False, "error": "User not found"}), 404

        if users_db[actual_username].get("role") == "developer":
            print("[MODIFY USER] Cannot modify developer account")
            return jsonify({"success": False, "error": "Cannot modify developer accounts"}), 403

        # --- DELETE ---
        if request.method == "DELETE":
            print(f"[MODIFY USER] DELETE operation for user: {actual_username}")
            admin_count = sum(1 for u in users_db.values() if u.get("role") == "admin")
            print(f"[MODIFY USER] Total admin count: {admin_count}")

            if users_db[actual_username].get("role") == "admin" and admin_count <= 1:
                print("[MODIFY USER] Cannot delete last admin")
                return jsonify({"success": False, "error": "Cannot delete the last admin user"}), 400

            del users_db[actual_username]
            save_users_db(users_db)
            print(f"[MODIFY USER] Deleted user: {actual_username}")
            print("[MODIFY USER] === REQUEST END ===\n")
            return jsonify({"success": True, "message": f"User '{actual_username}' deleted successfully"})

        # --- PUT ---
        if request.method == "PUT":
            if "password" in data and data["password"].strip():
                new_password = data["password"].strip()
                users_db[actual_username]["password_hash"] = hashlib.sha256(
                    new_password.encode()
                ).hexdigest()

            if "role" in data:
                new_role = data["role"].strip()
                if new_role not in ("admin", "viewer", "manager"):
                    return jsonify({"success": False, "error": "Invalid role"}), 400

                if new_role == "developer":
                    return jsonify({"success": False, "error": "Cannot assign developer role"}), 403

                admin_count = sum(1 for u in users_db.values() if u.get("role") == "admin")
                if (
                    users_db[actual_username].get("role") == "admin"
                    and new_role != "admin"
                    and admin_count <= 1
                ):
                    return jsonify(
                        {"success": False, "error": "Cannot change the last admin user's role"}
                    ), 400

                users_db[actual_username]["role"] = new_role

            save_users_db(users_db)
            return jsonify(
                {
                    "success": True,
                    "message": f"User '{actual_username}' updated successfully",
                    "user": {
                        "username": actual_username,
                        "role": users_db[actual_username]["role"],
                        "created_at": users_db[actual_username].get("created_at", "Unknown"),
                        "created_by": users_db[actual_username].get("created_by", "Unknown"),
                    },
                }
            )

        # Should be unreachable given Flask method routing.
        return jsonify({"success": False, "error": "Method not allowed"}), 405

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@auth_bp.route("/api/admin/users/<username>/password", methods=["PUT"])
def change_user_password(username: str):
    """Change a user's password — DEVELOPER & ADMIN access (cannot change master dev)."""
    try:
        data = request.json
        requester_username = data.get("requester_username", "")
        admin_hash = data.get("admin_hash", "")
        new_password = data.get("new_password", "").strip()

        if admin_hash != ADMIN_HASH:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

        if len(new_password) < 6:
            return jsonify({"success": False, "error": "Password must be at least 6 characters"}), 400

        if username.lower() == MASTER_DEV_CREDENTIALS["username"].lower():
            return jsonify(
                {"success": False, "error": "Cannot change master developer password via API"}
            ), 400

        users_db = load_users_db()
        actual_username = _find_username_case_insensitive(users_db, username.lower())

        if not actual_username:
            return jsonify({"success": False, "error": "User not found"}), 404

        if users_db[actual_username].get("role") == "developer":
            return jsonify({"success": False, "error": "Cannot change developer role passwords"}), 400

        password_hash = hashlib.sha256(new_password.encode()).hexdigest()
        users_db[actual_username]["password_hash"] = password_hash
        users_db[actual_username]["password_changed_at"] = datetime.datetime.now().isoformat()
        users_db[actual_username]["password_changed_by"] = requester_username
        save_users_db(users_db)

        return jsonify({"success": True, "message": f"Password changed for user '{actual_username}'"})

    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500
