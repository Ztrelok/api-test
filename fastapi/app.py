import json
import logging
import os
from contextlib import asynccontextmanager
from importlib import import_module
from pathlib import Path
from typing import Any, Dict

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import create_model

import state  # <- shared state
from stream_manager import StreamManager

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

def load_config() -> Dict:
    config_path = Path(__file__).parent / "config.json"
    with open(config_path, "r") as f:
        return json.load(f)

def create_pydantic_model(table_key: str, fields: list):
    field_definitions = {}
    type_map = {
        "string": (str, ...),
        "int32": (int, ...),
        "int64": (int, ...),
        "float": (float, ...),
        "double": (float, ...),
        "bool": (bool, ...),
    }
    for field in fields:
        field_name = field["name"]
        field_type = field["type"]
        field_definitions[field_name] = type_map.get(field_type, (str, ...))

    model_name = f"{table_key.title().replace('_', '')}Record"
    return create_model(model_name, **field_definitions)

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting Zerobus Station service...")

    state.config = load_config()
    logger.info(f"Loaded configuration with {len(state.config['tables'])} tables")

    client_id = os.getenv("DATABRICKS_CLIENT_ID")
    client_secret = os.getenv("DATABRICKS_CLIENT_SECRET")
    if not client_id or not client_secret:
        logger.error("DATABRICKS_CLIENT_ID and DATABRICKS_CLIENT_SECRET must be set")
        raise ValueError("Missing required environment variables")

    state.stream_manager = StreamManager(
        server_endpoint=state.config["databricks"]["server_endpoint"],
        workspace_id=state.config["databricks"]["workspace_id"],
        workspace_url=state.config["databricks"]["workspace_url"],
        client_id=client_id,
        client_secret=client_secret,
    )
    logger.info("✓ Stream manager initialized")

    # Build validation models or protobuf registry
    state.table_models.clear()
    state.protobuf_registry.clear()

    for table_key, table_config in state.config["tables"].items():
        if "fields" in table_config:
            state.table_models[table_key] = create_pydantic_model(table_key, table_config["fields"])
            logger.info(f"✓ Created validation model for {table_key} (fields-based)")
        elif table_config.get("encoding") == "protobuf":
            proto_module = table_config["proto_module"]
            message_name = table_config["message_name"]
            try:
                pb_module = import_module(proto_module)
                message_class = getattr(pb_module, message_name)
                state.protobuf_registry[table_key] = message_class
                logger.info(f"✓ Registered protobuf table {table_key}")
            except Exception as e:
                logger.error(f"Failed to load protobuf module for {table_key}: {e}")
                raise
        else:
            raise ValueError(f"Unsupported table config for {table_key}")

    logger.info("=" * 60)
    logger.info("Zerobus Station is ready!")
    for table_key in state.config["tables"].keys():
        logger.info(f"  POST /ingest/{table_key}")
        logger.info(f"  GET  /health/{table_key}")
    logger.info("=" * 60)

    try:
        yield
    finally:
        logger.info("Shutting down Zerobus Station...")
        if state.stream_manager:
            await state.stream_manager.close_all()
        logger.info("✓ Shutdown complete")

app = FastAPI(
    title="Zerobus Station",
    description="Configuration-driven Databricks ingestion service using Zerobus",
    version="1.0.0",
    lifespan=lifespan,
)

@app.get("/")
async def root():
    return {
        "service": "Zerobus Station",
        "version": "1.0.0",
        "tables": list(state.config["tables"].keys()) if state.config else [],
        "endpoints": {
            table_key: {
                "ingest": f"/ingest/{table_key}",
                "health": f"/health/{table_key}",
            }
            for table_key in (state.config["tables"].keys() if state.config else [])
        },
    }

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail, "status_code": exc.status_code})

@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(status_code=500, content={"error": "Internal server error", "detail": str(exc)})

# Import *after* app is created to include the router (no circular import)
from routes_api import api
app.include_router(api)
