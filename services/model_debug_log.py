from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from threading import Lock
from typing import Any

from services.log_service import LOG_TYPE_CALL, LogService, log_service
from services.model_events import ModelEvent
from utils.log import logger


class ModelDebugLogCollector:
    def __init__(
        self,
        identity: dict[str, object],
        *,
        log_service: LogService = log_service,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._identity = dict(identity)
        self._log_service = log_service
        self._clock = clock
        self._started = clock()
        self._events: list[ModelEvent] = []
        self._lock = Lock()

    def capture(self, event: ModelEvent) -> None:
        sanitized = logger.sanitize(event)
        if not isinstance(sanitized, dict):
            return
        with self._lock:
            self._events.append(sanitized)

    def flush(self, *, status: str) -> None:
        ended = self._clock()
        with self._lock:
            events = self._events
            self._events = []
        for event in events:
            event_name = str(event.get("event") or "models_unknown")
            detail: dict[str, Any] = {
                **event,
                "key_id": self._identity.get("id"),
                "key_name": self._identity.get("name"),
                "role": self._identity.get("role"),
                "endpoint": "/v1/models",
                "started_at": datetime.fromtimestamp(self._started).strftime("%Y-%m-%d %H:%M:%S"),
                "ended_at": datetime.fromtimestamp(ended).strftime("%Y-%m-%d %H:%M:%S"),
                "duration_ms": int((ended - self._started) * 1000),
                "status": status,
            }
            try:
                self._log_service.add(
                    LOG_TYPE_CALL,
                    f"模型目录调试：{event_name}",
                    detail,
                )
            except Exception as exc:  # noqa: BLE001 - logging must not change the API response
                logger.error({
                    "event": "model_debug_log_persist_failed",
                    "model_event": event_name,
                    "error_type": type(exc).__name__,
                })
