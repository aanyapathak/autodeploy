"""Server-side operator authentication, scrypt password hashing, expiring sessions, and CSRF checks."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from uuid import uuid4

VALID_ROLES = frozenset({"admin", "operator", "viewer"})
SESSION_TTL_HOURS = 12


class AuthError(RuntimeError):
    def __init__(self, code, message, status_code=401):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def hash_password(password, salt_hex=None):
    if not isinstance(password, str) or len(password) < 8:
        raise AuthError("weak_password", "Password must be at least 8 characters", 400)
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return derived.hex(), salt.hex()


def verify_password(password, expected_hash_hex, salt_hex):
    if not password or not expected_hash_hex or not salt_hex:
        return False
    salt = bytes.fromhex(salt_hex)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(derived.hex(), expected_hash_hex)


class AuthService:
    def __init__(self, store):
        self.store = store

    def needs_bootstrap(self):
        return self.store.count_users() == 0

    def bootstrap_admin(self, username, password):
        if self.store.count_users() > 0:
            raise AuthError("already_bootstrapped", "Initial admin account already exists", 409)
        return self._create_account(username, password, "admin")

    def create_user(self, actor_session, username, password, role):
        if not actor_session or actor_session["role"] != "admin":
            raise AuthError("forbidden", "Administrator role required to provision accounts", 403)
        return self._create_account(username, password, role)

    def _create_account(self, username, password, role):
        uname = (username or "").strip().lower()
        if not uname or len(uname) < 3 or len(uname) > 48:
            raise AuthError("invalid_username", "Username must be 3 to 48 characters", 400)
        if role not in VALID_ROLES:
            raise AuthError("invalid_role", f"Role must be one of {sorted(VALID_ROLES)}", 400)
        if self.store.get_user_by_username(uname):
            raise AuthError("user_exists", "Username already exists", 409)
        pw_hash, salt_hex = hash_password(password)
        user = self.store.create_user(
            user_id=f"usr-{uuid4().hex[:12]}",
            username=uname,
            role=role,
            password_hash=pw_hash,
            salt=salt_hex,
        )
        return {"user_id": user["user_id"], "username": user["username"], "role": user["role"]}

    def login(self, username, password):
        uname = (username or "").strip().lower()
        user = self.store.get_user_by_username(uname)
        if not user or not user["active"] or not verify_password(password, user["password_hash"], user["salt"]):
            raise AuthError("invalid_credentials", "Invalid username or password", 401)
        session_id = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
        session = self.store.create_session(
            session_id=session_id,
            user_id=user["user_id"],
            username=user["username"],
            role=user["role"],
            csrf_token=csrf_token,
            expires_at=expires_at,
        )
        return session

    def authenticate_session(self, session_id):
        if not session_id:
            return None
        sess = self.store.get_session(session_id)
        if not sess or sess["revoked_at"] is not None:
            return None
        if sess["expires_at"] <= datetime.now(timezone.utc).isoformat():
            return None
        return sess

    def logout(self, session_id):
        if session_id:
            self.store.revoke_session(session_id)

    def require_csrf(self, session, header_token):
        if not session or not header_token:
            raise AuthError("csrf_required", "Missing CSRF token", 403)
        if not hmac.compare_digest(session["csrf_token"], header_token):
            raise AuthError("csrf_invalid", "Invalid CSRF token", 403)
