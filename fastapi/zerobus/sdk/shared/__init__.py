
# IMPORTANT: Do NOT import generated protobuf modules here (zerobus_service_pb2, zerobus_service_pb2_grpc)
# Importing them at package init time creates circular imports in strict runtimes (like Databricks Apps).

# Safe re-exports from local modules so existing imports keep working
from .definitions import (
    NOT_RETRIABLE_GRPC_CODES,
    NonRetriableException,
    RecordType,
    StreamConfigurationOptions,
    StreamState,
    TableProperties,
    ZerobusException,
    _StreamFailureInfo,
    _StreamFailureType,
    get_zerobus_token,
    log_and_get_exception,
)
from .headers_provider import HeadersProvider, OAuthHeadersProvider

# Keep submodules addressable as package attributes (imported lazily by consumers)
__all__ = [
    # submodules (do not import them here)
    "definitions",
    "headers_provider",
    "zerobus_service_pb2",
    "zerobus_service_pb2_grpc",

    # backwards-compatible re-exports
    "TableProperties",
    "StreamConfigurationOptions",
    "RecordType",
    "ZerobusException",
    "StreamState",
    "_StreamFailureType",
    "_StreamFailureInfo",
    "NonRetriableException",
    "NOT_RETRIABLE_GRPC_CODES",
    "log_and_get_exception",
    "get_zerobus_token",
    "OAuthHeadersProvider",
    "HeadersProvider",
]
