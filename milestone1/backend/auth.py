"""Firebase token verification and trusted user/role resolution."""

from __future__ import annotations

import logging
import os
import stat
from threading import Lock
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request

logger = logging.getLogger(__name__)

_firebase_app = None
_initialisation_error: str | None = None
_admin_uid: str | None = None
_firebase_init_lock = Lock()
RENDER_SECRETS_DIR = Path("/etc/secrets")


def _is_render_secret_file(path: Path) -> bool:
    """Return whether the resolved credential path is inside Render's secret mount."""
    try:
        path.relative_to(RENDER_SECRETS_DIR.resolve())
        return True
    except ValueError:
        return False


def _init_firebase() -> None:
    """Initialise the Firebase Admin SDK exactly once."""
    global _firebase_app, _initialisation_error, _admin_uid

    if _firebase_app is not None and _admin_uid is not None:
        return

    with _firebase_init_lock:
        if _firebase_app is not None and _admin_uid is not None:
            return

        admin_email = os.environ.get("FIREBASE_ADMIN_EMAIL", "").strip().lower()
        if not admin_email:
            _initialisation_error = (
                "FIREBASE_ADMIN_EMAIL environment variable is not set. Authentication is disabled."
            )
            logger.warning(_initialisation_error)
            return

        key_path = os.environ.get("FIREBASE_SA_KEY_PATH", "")
        if not key_path:
            _initialisation_error = (
                "FIREBASE_SA_KEY_PATH environment variable is not set. "
                "Authentication is disabled."
            )
            logger.warning(_initialisation_error)
            return

        try:
            resolved = Path(key_path).expanduser().resolve(strict=True)
            key_stat = resolved.stat()
        except (OSError, RuntimeError):
            _initialisation_error = (
                "Firebase service-account key is missing or unreadable. "
                "Authentication is disabled."
            )
            logger.warning(_initialisation_error)
            return

        if not stat.S_ISREG(key_stat.st_mode):
            _initialisation_error = "Firebase service-account key must be a regular file."
            logger.error(_initialisation_error)
            return
        if not os.access(resolved, os.R_OK):
            _initialisation_error = "Firebase service-account key is not readable."
            logger.error(_initialisation_error)
            return

        repository_root = Path(__file__).resolve().parents[2]
        try:
            resolved.relative_to(repository_root)
        except ValueError:
            pass
        else:
            _initialisation_error = "Firebase service-account key must be stored outside the repository."
            logger.error(_initialisation_error)
            return
        # Render mounts Secret Files with platform-managed permissions. Continue
        # enforcing owner-only access for credentials stored on local filesystems.
        if not _is_render_secret_file(resolved) and stat.S_IMODE(key_stat.st_mode) & 0o077:
            _initialisation_error = "Firebase service-account key permissions must be owner-only (for example, chmod 600)."
            logger.error(_initialisation_error)
            return

        try:
            import firebase_admin
            from firebase_admin import auth as fb_auth, credentials

            cred = credentials.Certificate(str(resolved))
            firebase_app = _firebase_app
            if firebase_app is None:
                try:
                    firebase_app = firebase_admin.get_app()
                except ValueError:
                    try:
                        firebase_app = firebase_admin.initialize_app(cred)
                    except ValueError:
                        firebase_app = firebase_admin.get_app()

            if firebase_app.project_id != cred.project_id:
                raise RuntimeError(
                    "Existing default Firebase app belongs to a different project."
                )

            _firebase_app = firebase_app
            admin_uid = fb_auth.get_user_by_email(admin_email, app=firebase_app).uid
            configured_uid = os.environ.get("FIREBASE_ADMIN_UID", "").strip()
            if configured_uid and configured_uid != admin_uid:
                raise RuntimeError("FIREBASE_ADMIN_UID does not match FIREBASE_ADMIN_EMAIL.")
            _admin_uid = admin_uid
            _initialisation_error = None
            logger.info("Firebase Admin SDK initialised successfully.")
        except Exception as exc:
            # SDK exceptions can include credential parsing context; never log
            # the exception message or traceback, which could expose key data.
            _initialisation_error = f"Firebase Admin SDK init failed ({type(exc).__name__})."
            logger.error(_initialisation_error)


def is_auth_enabled() -> bool:
    """Return True when Firebase is initialised and auth is active."""
    _init_firebase()
    return _firebase_app is not None and _admin_uid is not None


def get_admin_uid() -> str | None:
    """Return the configured Admin account UID, if Firebase is available."""
    _init_firebase()
    return _admin_uid


def verify_id_token(id_token: str) -> dict[str, Any]:
    """Verify a Firebase ID token and return the decoded claims.

    Raises ``HTTPException(401)`` on invalid / expired tokens.
    """
    _init_firebase()
    if _firebase_app is None:
        raise HTTPException(
            status_code=503,
            detail="Authentication service is not available.",
        )

    try:
        from firebase_admin import auth as fb_auth

        decoded = fb_auth.verify_id_token(id_token, app=_firebase_app)
        return decoded
    except fb_auth.ExpiredIdTokenError:
        raise HTTPException(status_code=401, detail="Token has expired. Please sign in again.")
    except fb_auth.RevokedIdTokenError:
        raise HTTPException(status_code=401, detail="Token has been revoked. Please sign in again.")
    except fb_auth.InvalidIdTokenError:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    except Exception as exc:
        logger.warning("Token verification failed: %s", exc)
        raise HTTPException(status_code=401, detail="Authentication failed.")


def _extract_bearer_token(request: Request) -> str | None:
    """Extract a Bearer token from the Authorization header."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer ") and len(auth_header) > 7:
        return auth_header[7:]
    return None


def get_current_user(request: Request) -> dict[str, Any]:
    """FastAPI dependency – returns the verified Firebase user dict.

    The returned dict contains at least:
      - uid: str          (Firebase user ID)
      - email: str | None
      - name: str | None
      - picture: str | None

    Raises 401 if no valid token is present.
    """
    token = _extract_bearer_token(request)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Missing authentication token. Please sign in.",
        )

    claims = verify_id_token(token)
    uid = claims.get("uid")
    if not uid:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    return {
        "uid": uid,
        "email": claims.get("email"),
        "name": claims.get("name"),
        "picture": claims.get("picture"),
        "role": "admin" if uid == get_admin_uid() else "user",
    }


def get_optional_user(request: Request) -> dict[str, Any] | None:
    """FastAPI dependency – returns the user dict *or None* if auth is
    disabled or no token is provided.

    Use this for endpoints that should work both with and without auth.
    """
    if not is_auth_enabled():
        return None

    token = _extract_bearer_token(request)
    if not token:
        return None

    try:
        claims = verify_id_token(token)
        uid = claims.get("uid")
        if not uid:
            return None
        return {
            "uid": uid,
            "email": claims.get("email"),
            "name": claims.get("name"),
            "picture": claims.get("picture"),
            "role": "admin" if uid == get_admin_uid() else "user",
        }
    except HTTPException:
        return None
