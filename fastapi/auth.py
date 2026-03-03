# auth.py
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Awaitable, Optional, List, Dict

import httpx
import logging
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import jwt
from jose.exceptions import ExpiredSignatureError, JWTClaimsError, JWTError

from settings_auth import auth_settings

# FastAPI's bearer dependency (no auto 401 so we can craft our own message)
bearer_scheme = HTTPBearer(auto_error=False)

logger = logging.getLogger(__name__)

@dataclass
class Principal:
    sub: Optional[str]
    supplier_id: str
    permissions: List[str]
    raw_token: str

# --- JWKS cache (simple in-memory with lazy refresh) ---
_JWKS_CACHE: Optional[Dict] = None

async def _get_jwks() -> Dict:
    """Fetch and cache JWKS keys from the configured JWKS_URL."""
    global _JWKS_CACHE
    if _JWKS_CACHE:
        return _JWKS_CACHE
    if not auth_settings.JWKS_URL:
        raise RuntimeError("JWKS_URL not configured for RS256")
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(auth_settings.JWKS_URL)
        r.raise_for_status()
        _JWKS_CACHE = r.json()
        return _JWKS_CACHE

def _verify_hs256(token: str) -> Dict:
    """Verify HS256 token using shared secret."""
    if not auth_settings.JWT_SECRET:
        raise RuntimeError("JWT_SECRET missing for HS256")
    try:
        return jwt.decode(
            token,
            auth_settings.JWT_SECRET,
            algorithms=["HS256"],
            audience=auth_settings.JWT_AUDIENCE,
            issuer=auth_settings.JWT_ISSUER,
            options={"leeway": auth_settings.LEEWAY},
        )
    except ExpiredSignatureError:
        # More specific & helpful
        raise HTTPException(status_code=401, detail="Token expired")
    except JWTClaimsError as e:
        # Covers issuer/audience/nbf/iat issues
        raise HTTPException(status_code=401, detail=f"Claims error: {str(e)}")
    except JWTError as e:
        # Signature/format errors
        raise HTTPException(status_code=401, detail=f"Signature/format error: {str(e)}")

async def _verify_rs256(token: str) -> Dict:
    """Verify RS256 token using JWKS; refresh cache on unknown kid."""
    jwks = await _get_jwks()
    headers = jwt.get_unverified_header(token)
    kid = headers.get("kid")
    if not kid:
        raise HTTPException(status_code=401, detail="Invalid token header (no kid)")

    key = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
    if not key:
        # refresh once on kid miss
        global _JWKS_CACHE
        _JWKS_CACHE = None
        jwks = await _get_jwks()
        key = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
        if not key:
            raise HTTPException(status_code=401, detail="Unknown signing key (kid)")

    return jwt.decode(
        token,
        key,
        algorithms=["RS256"],
        audience=auth_settings.JWT_AUDIENCE,
        issuer=auth_settings.JWT_ISSUER,
        options={"leeway": auth_settings.LEEWAY},
    )

async def verify_jwt_and_get_principal(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> Principal:
    """FastAPI dependency that validates JWT and returns a Principal."""
    if creds is None or (creds.scheme or "").lower() != "bearer":
        raise HTTPException(status_code=401, detail="Missing bearer token")

    token = creds.credentials

    # ======== TEMP DIAGNOSTICS: begin (remove after fix) ========
    try:
        hdr = jwt.get_unverified_header(token)
    except Exception as e:
        # If this fails, token is malformed. Log and bail early.
        logger.info(f"[auth] Failed to parse JWT header: {e}")
        raise HTTPException(status_code=401, detail=f"Invalid token: malformed header ({e})")

    alg_setting_raw = auth_settings.JWT_ALG
    alg_setting_norm = (alg_setting_raw or "RS256").strip().upper()
    logger.info(f"[auth] JWT_ALG setting (raw): {repr(alg_setting_raw)}")
    logger.info(f"[auth] JWT_ALG setting (norm): {alg_setting_norm}")
    logger.info(f"[auth] Token header alg: {hdr.get('alg')}")
    logger.info(f"[auth] Issuer setting: {repr(auth_settings.JWT_ISSUER)}")
    logger.info(f"[auth] Audience setting: {repr(auth_settings.JWT_AUDIENCE)}")
    secret_repr = repr(auth_settings.JWT_SECRET)
    logger.info(f"[auth] Secret length: {len(auth_settings.JWT_SECRET or '')}")
    logger.info(f"[auth] Secret repr: {secret_repr}")
    # ======== TEMP DIAGNOSTICS: end ========

    try:
        # Use normalized algorithm selection to avoid whitespace/case pitfalls
        if alg_setting_norm == "HS256":
            claims = _verify_hs256(token)
        else:
            claims = await _verify_rs256(token)
    except HTTPException:
        # Already has appropriate status/detail
        raise
    except Exception as e:
        # Hide internals but keep useful reason
        raise HTTPException(status_code=401, detail=f"Invalid token: {str(e)}")

    supplier_id = claims.get("supplier_id")
    perms = claims.get("permissions", [])
    sub = claims.get("sub")

    if not supplier_id or not isinstance(perms, list):
        raise HTTPException(status_code=403, detail="Missing supplier_id or permissions in token")

    # Normalize permissions to strings
    perms = [str(p) for p in perms]

    return Principal(sub=sub, supplier_id=supplier_id, permissions=perms, raw_token=token)

def require_permissions(*required: str) -> Callable[..., Awaitable[Principal]]:
    """
    Factory that returns a dependency enforcing the given permissions.
    Usage in routes:
        principal: Principal = Depends(require_permissions("material.write"))
    """
    async def _dep(principal: Principal = Depends(verify_jwt_and_get_principal)) -> Principal:
        missing = [p for p in required if p not in principal.permissions]
        if missing:
            raise HTTPException(status_code=403, detail=f"Missing permissions: {missing}")
        return principal

    # Important: return type matches async inner function (Awaitable[Principal])
    return _dep