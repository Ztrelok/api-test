from __future__ import annotations

from datetime import datetime, date
from typing import Any, Dict, Union

from fastapi import HTTPException
from fastapi.responses import JSONResponse

import state  # shared runtime state (set during app lifespan)


# ---- Conversion helpers for ZeroBus-compatible types ----
def to_days_since_epoch(value: Union[str, int]) -> int:
    """
    Accepts:
      - int: days since 1970-01-01 UTC (returned as-is)
      - str: "YYYY-MM-DD" or an ISO datetime string; converts to days since epoch.
    Returns:
      int: days since epoch
    """
    if value is None:
        raise ValueError("order_*_date is required")

    if isinstance(value, int):
        # Already in days since epoch
        return value

    if isinstance(value, str):
        # Support either plain date or ISO datetime; normalize to a date
        # e.g. "2026-01-01" or "2026-01-01T00:00:00Z"
        if "T" in value or " " in value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            d = dt.date()
        else:
            d = date.fromisoformat(value)
        return (d - date(1970, 1, 1)).days

    raise TypeError("order_*_date must be int (days since epoch) or ISO date string")


def to_micros_since_epoch(value: Union[str, int]) -> int:
    """
    Accepts:
      - int: microseconds since epoch (returned as-is)
      - str: ISO-8601 timestamp (RFC3339) -> converts to microseconds since epoch.
    Returns:
      int: microseconds since epoch
    """
    if value is None:
        raise ValueError("_submitted_at is required")

    if isinstance(value, int):
        # Already microseconds since epoch
        return value

    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(dt.timestamp() * 1_000_000)

    raise TypeError("_submitted_at must be int (micros since epoch) or ISO timestamp string")


# ---- Sanitization helper to remove unknown fields based on Protobuf descriptor ----
def sanitize_payload_for_proto(payload: Dict[str, Any], message_class) -> Dict[str, Any]:
    """
    Removes any keys from `payload` that do not exist in the Protobuf `message_class`.
    Also sanitizes nested repeated messages (e.g., parts[]).
    """
    # Some codegens expose DESCRIPTOR on the class; if not, try instance
    descriptor = getattr(message_class, "DESCRIPTOR", None)
    if descriptor is None:
        try:
            descriptor = message_class().DESCRIPTOR  # fallback if class attr not present
        except Exception:
            # If we cannot access the descriptor, return payload as-is
            return payload

    allowed = {f.name for f in descriptor.fields}
    cleaned = {k: v for k, v in payload.items() if k in allowed}

    # Handle nested 'parts' if present and is a list of dicts
    if "parts" in cleaned and isinstance(cleaned["parts"], list):
        parts_field = descriptor.fields_by_name.get("parts")
        if parts_field is not None and getattr(parts_field, "message_type", None) is not None:
            part_desc = parts_field.message_type
            part_allowed = {f.name for f in part_desc.fields}
            new_parts = []
            for item in cleaned["parts"]:
                if isinstance(item, dict):
                    new_item = {k: v for k, v in item.items() if k in part_allowed}
                    new_parts.append(new_item)
                else:
                    # If generator/client sends an already-typed object, keep it
                    new_parts.append(item)
            cleaned["parts"] = new_parts

    return cleaned


# ---------------------- Handlers -------------------------

async def health():
    """Global health check."""
    return {
        "status": "healthy",
        "active_streams": state.stream_manager.get_active_tables() if state.stream_manager else [],
    }


async def table_health(table_key: str):
    """Health check for a specific table."""
    if not state.config or table_key not in state.config["tables"]:
        raise HTTPException(status_code=404, detail=f"Table {table_key} not found")

    is_active = table_key in (state.stream_manager.get_active_tables() if state.stream_manager else [])
    return {
        "table": table_key,
        "table_name": state.config["tables"][table_key]["table_name"],
        "stream_active": is_active,
        "status": "healthy",
    }


async def ingest_record(table_key: str, body: Dict[str, Any], wait_for_ack: bool = False):
    """Ingest a record into the specified table."""

    print("DEBUG table_key:", table_key)
    print("DEBUG configured table:", (state.config or {}).get("tables", {}).get(table_key, {}))

    if not state.config or table_key not in state.config["tables"]:
        raise HTTPException(status_code=404, detail=f"Table {table_key} not found")

    table_config = state.config["tables"][table_key]

    try:
        # --- Optional one-time debug (uncomment to inspect payload types) ---
        # print("Incoming keys & types:", {k: type(v).__name__ for k, v in body.items()})

        # Legacy pydantic-validation mode
        if table_key in state.table_models and state.table_models[table_key]:
            model = state.table_models[table_key]
            validated = model(**body)
            record_dict = validated.model_dump()

            message_class = state.protobuf_registry.get(table_key)
            if message_class:
                # Sanitize against the proto descriptor to drop unknown fields (e.g., supplier_id)
                record_dict = sanitize_payload_for_proto(record_dict, message_class)
                record = message_class(**record_dict)
            else:
                record = record_dict

        # Protobuf mode
        elif table_key in state.protobuf_registry:
            message_class = state.protobuf_registry[table_key]
            payload = dict(body)

            # Convert date fields (accept int days since epoch OR ISO date string)
            if "order_start_date" in payload:
                payload["order_start_date"] = to_days_since_epoch(payload["order_start_date"])
            if "order_end_date" in payload:
                payload["order_end_date"] = to_days_since_epoch(payload["order_end_date"])

            # Convert timestamp field (accept int micros since epoch OR ISO datetime string)
            if "_submitted_at" in payload:
                payload["_submitted_at"] = to_micros_since_epoch(payload["_submitted_at"])

            # Add _insert_ts for lineage (microseconds since epoch)
            payload["_insert_ts"] = int(datetime.utcnow().timestamp() * 1_000_000)

            # Sanitize payload before constructing the protobuf message
            payload = sanitize_payload_for_proto(payload, message_class)

            try:
                record = message_class(**payload)
            except Exception as e:
                # This will catch unknown-field errors like: has no "supplier_id" field
                raise HTTPException(status_code=400, detail=f"Protobuf validation error: {str(e)}")
        else:
            raise HTTPException(status_code=500, detail="No schema found for table")

        # Get or create stream and ingest
        await state.stream_manager.get_stream(
            table_key=table_key,
            table_name=table_config["table_name"],
            proto_module=table_config.get("proto_module"),
            message_name=table_config.get("message_name"),
        )
        future = await state.stream_manager.ingest_record(table_key, record)

        if wait_for_ack:
            await future

        return {
            "status": "success",
            "table": table_key,
            "message": "Record ingested successfully",
            "wait_for_ack": wait_for_ack,
        }

    except HTTPException:
        # Bubble up structured errors
        raise
    except Exception as e:
        # NOTE: Replace with your logger of choice if available
        raise HTTPException(status_code=500, detail=f"Failed to ingest record: {str(e)}")


async def flush_table(table_key: str):
    """Flush pending records for a specific table."""
    if not state.config or table_key not in state.config["tables"]:
        raise HTTPException(status_code=404, detail=f"Table {table_key} not found")

    if not state.stream_manager or table_key not in state.stream_manager.streams:
        return {"status": "no_active_stream", "table": table_key, "message": "No active stream to flush"}

    try:
        stream = state.stream_manager.streams[table_key]
        await stream.flush()
        return {"status": "success", "table": table_key, "message": "Stream flushed successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to flush stream: {str(e)}")


# --------------- Exception helpers (optional) ------------

def http_exception_response(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": detail, "status_code": status_code})


def general_exception_response(detail: str) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": "Internal server error", "detail": detail})
