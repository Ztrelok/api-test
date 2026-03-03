from typing import Any, Dict, Optional
from stream_manager import StreamManager

stream_manager: Optional[StreamManager] = None
config: Optional[Dict[str, Any]] = None
table_models: Dict[str, Any] = {}        # for legacy (pydantic) validation
protobuf_registry: Dict[str, Any] = {}   # for protobuf message classes
