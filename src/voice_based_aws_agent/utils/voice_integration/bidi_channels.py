"""WebSocket-to-BidiAgent I/O channel implementations.

Bridges the FastAPI/Starlette WebSocket connection to BidiAgent's
BidiInput/BidiOutput protocols.
"""

import asyncio
import json
import logging
from typing import TYPE_CHECKING

from starlette.websockets import WebSocketDisconnect, WebSocketState

from strands.experimental.bidi.types import (
    BidiAudioInputEvent,
    BidiAudioStreamEvent,
    BidiConnectionCloseEvent,
    BidiConnectionRestartEvent,
    BidiConnectionStartEvent,
    BidiErrorEvent,
    BidiInputEvent,
    BidiInterruptionEvent,
    BidiOutputEvent,
    BidiResponseCompleteEvent,
    BidiResponseStartEvent,
    BidiTextInputEvent,
    BidiTranscriptStreamEvent,
)
from strands.experimental.bidi import ToolStreamEvent, ToolResultEvent
from strands.experimental.hooks.events import BidiBeforeToolCallEvent, BidiAfterToolCallEvent
from strands.hooks import HookProvider, HookRegistry

if TYPE_CHECKING:
    from strands.experimental.bidi import BidiAgent

logger = logging.getLogger(__name__)


class WebSocketBidiInput:
    """Reads events from the Starlette WebSocket and yields BidiInputEvents."""

    def __init__(self, websocket):
        self._websocket = websocket
        self._queue: asyncio.Queue = asyncio.Queue()
        self._running = False
        self._reader_task = None
        self._agent = None

    async def start(self, agent: "BidiAgent") -> None:
        self._agent = agent
        self._running = True
        self._reader_task = asyncio.create_task(self._read_loop())

    async def __call__(self) -> BidiInputEvent:
        while True:
            try:
                return await asyncio.wait_for(self._queue.get(), timeout=3.0)
            except asyncio.TimeoutError:
                if not self._running:
                    if self._agent:
                        try:
                            await self._agent.stop()
                        except Exception as e:
                            logger.debug("Error during agent stop: %s", e)
                    raise StopAsyncIteration("input stream closed")

    async def stop(self) -> None:
        self._running = False
        if self._reader_task:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass

    async def _read_loop(self) -> None:
        try:
            while self._running:
                try:
                    raw_message = await self._websocket.receive_text()
                except WebSocketDisconnect:
                    logger.info("WebSocket disconnected, stopping input")
                    self._running = False
                    break

                try:
                    data = json.loads(raw_message)
                except json.JSONDecodeError:
                    logger.warning("Invalid JSON from WebSocket, skipping")
                    continue

                msg_type = data.get("type")

                if msg_type == "bidi_audio_input":
                    audio = data.get("data")
                    if audio is None:
                        logger.warning("bidi_audio_input missing 'data' field, skipping")
                        continue
                    event = BidiAudioInputEvent(
                        audio=audio,
                        format="pcm",
                        sample_rate=16000,
                        channels=1,
                    )
                    await self._queue.put(event)
                elif msg_type == "bidi_text_input":
                    text = data.get("text")
                    if text is None:
                        logger.warning("bidi_text_input missing 'text' field, skipping")
                        continue
                    event = BidiTextInputEvent(text=text)
                    await self._queue.put(event)
                elif msg_type == "close":
                    logger.info("Received close signal from frontend")
                    self._running = False
                    break
                elif msg_type == "heartbeat":
                    continue
                elif msg_type == "clear_history":
                    logger.info("Received clear_history signal")
                    try:
                        await self._websocket.send_json({"type": "history_cleared"})
                    except Exception:
                        pass
        except asyncio.CancelledError:
            logger.info("Reader task cancelled")
            raise


class WebSocketBidiOutput:
    """Receives BidiOutputEvents from BidiAgent and forwards them over WebSocket."""

    def __init__(self, websocket):
        self._websocket = websocket
        self._closed = False

    async def start(self, agent: "BidiAgent") -> None:
        pass

    async def __call__(self, event: BidiOutputEvent) -> None:
        if self._closed:
            return
        message = self._serialize_event(event)
        if message:
            try:
                await self._websocket.send_json(message)
            except WebSocketDisconnect:
                logger.warning("WebSocket closed while sending output")
            except Exception as e:
                logger.debug("Error sending output event: %s", e)

    async def stop(self) -> None:
        if not self._closed:
            try:
                if self._websocket.client_state == WebSocketState.CONNECTED:
                    await self._websocket.close(code=1000)
            except Exception:
                pass
        self._closed = True

    def _serialize_event(self, event: BidiOutputEvent) -> dict | None:
        if isinstance(event, BidiAudioStreamEvent):
            return {
                "type": "bidi_audio_stream",
                "data": event.audio,
                "format": event.format,
                "sample_rate": event.sample_rate,
                "channels": event.channels,
            }
        if isinstance(event, BidiTranscriptStreamEvent):
            return {
                "type": "bidi_transcript_stream",
                "role": event.role,
                "text": event.text,
                "is_final": event.is_final,
                "delta": event.text,
            }
        if isinstance(event, BidiConnectionStartEvent):
            return {
                "type": "bidi_connection_start",
                "connection_id": event.connection_id,
                "model": event.model,
            }
        if isinstance(event, BidiConnectionCloseEvent):
            return {
                "type": "bidi_connection_close",
                "connection_id": event.connection_id,
                "reason": event.reason,
            }
        if isinstance(event, BidiConnectionRestartEvent):
            return {"type": "bidi_connection_restart"}
        if isinstance(event, BidiInterruptionEvent):
            return {"type": "bidi_interruption", "reason": event.reason}
        if isinstance(event, BidiResponseStartEvent):
            return {"type": "bidi_response_start", "response_id": event.response_id}
        if isinstance(event, BidiResponseCompleteEvent):
            return {
                "type": "bidi_response_complete",
                "response_id": event.response_id,
                "stop_reason": event.stop_reason,
            }
        if isinstance(event, BidiErrorEvent):
            return {
                "type": "bidi_error",
                "message": event.message,
                "code": event.code,
                "details": event.details,
            }
        logger.debug("Skipping internal event: %s", type(event).__name__)
        return None


class ToolActivityHook(HookProvider):
    """Forwards tool use/result events to the frontend over WebSocket."""

    def __init__(self, websocket):
        self._websocket = websocket

    def register_hooks(self, registry: HookRegistry, **kwargs):
        registry.add_callback(BidiBeforeToolCallEvent, self._on_tool_use)
        registry.add_callback(BidiAfterToolCallEvent, self._on_tool_result)

    def _on_tool_use(self, event: BidiBeforeToolCallEvent, **kwargs):
        tool_use = event.tool_use
        msg = {
            "type": "bidi_tool_use",
            "tool_use_id": tool_use.get("toolUseId", ""),
            "name": tool_use.get("name", ""),
            "input": tool_use.get("input", {}),
        }
        try:
            asyncio.get_running_loop().create_task(self._websocket.send_json(msg))
        except Exception as e:
            logger.error("Failed to send tool_use over WebSocket: %s", e, exc_info=True)
        return event

    def _on_tool_result(self, event: BidiAfterToolCallEvent, **kwargs):
        result = event.result
        content = result.get("content", [])
        text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
        msg = {
            "type": "bidi_tool_result",
            "tool_use_id": result.get("toolUseId", ""),
            "status": result.get("status", "success"),
            "content": text[:2000],
        }
        try:
            asyncio.get_running_loop().create_task(self._websocket.send_json(msg))
        except Exception as e:
            logger.error("Failed to send tool_result over WebSocket: %s", e, exc_info=True)
        return event
