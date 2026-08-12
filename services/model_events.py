from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeAlias

from utils.log import logger

ModelEvent: TypeAlias = dict[str, Any]
ModelEventSink: TypeAlias = Callable[[ModelEvent], None]


def emit_model_event(event: ModelEvent, event_sink: ModelEventSink | None = None) -> None:
    logger.debug(event)
    if event_sink is not None:
        event_sink(event)
