# routes_api.py
from __future__ import annotations
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

from handlers import health, table_health, ingest_record, flush_table
from auth import Principal, require_permissions
from settings_auth import auth_settings

api = APIRouter(prefix="/api")

@api.get("/health")
async def api_health():
    return await health()

@api.get("/health/{table_key}")
async def api_table_health(table_key: str):
    return await table_health(table_key)

@api.get("/auth-config")
async def auth_config():
    return {
        "alg": auth_settings.JWT_ALG,
        "issuer": auth_settings.JWT_ISSUER,
        "audience": auth_settings.JWT_AUDIENCE,
        "secret_present": bool(auth_settings.JWT_SECRET),
    }

@api.get("/whoami")
async def api_whoami(principal: Principal = Depends(require_permissions("material.write"))):
    return {
        "sub": principal.sub,
        "supplier_id": principal.supplier_id,
        "permissions": principal.permissions,
    }

@api.post("/ingest/{table_key}")
async def api_ingest(
    table_key: str,
    body: Dict[str, Any],
    wait_for_ack: bool = False,
    principal: Principal = Depends(require_permissions("material.write")),
):
    # Optional: strict consistency check if client includes supplier_id in body
    payload_supplier = body.get("supplier_id") or body.get("_supplier_id")
    if payload_supplier and payload_supplier != principal.supplier_id:
        raise HTTPException(status_code=400, detail="Supplier mismatch between JWT and payload")

    # If schema expects supplier field, inject from JWT when absent
    if "supplier_id" not in body and "_supplier_id" not in body:
        body["supplier_id"] = principal.supplier_id

    return await ingest_record(table_key, body, wait_for_ack)

@api.post("/flush/{table_key}")
async def api_flush(
    table_key: str,
    principal: Principal = Depends(require_permissions("material.write")),
):
    # You may choose to require stronger perms (e.g., "material.admin") for flush:
    # principal = Depends(require_permissions("material.admin"))
    return await flush_table(table_key)