"""UDS NDJSON transport for the voice control plane (review-1230 Phase 2/3).

Wraps a VoiceConsumer: one local unix-domain socket, newline-delimited JSON
in (os.action / os.overlay / control.preempt / ... unified contract events),
newline-delimited JSON out (consumer-published control.preempt /
vla.correction_captured). fusion-desk-web is the intended client; the same
feed is reusable by local diagnostics. A malformed line is logged and
dropped — it must never kill the accept loop or other clients.
"""

from __future__ import annotations

import asyncio
import os
import pathlib

from fusion_core import get_logger

from os_agent.voice_consumer import VoiceConsumer

log = get_logger("os_agent.voice_server")


class VoiceServer:
    def __init__(self, path: str, consumer: VoiceConsumer) -> None:
        self.path = path
        self._consumer = consumer
        self._server: asyncio.Server | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._consumer._publish_bus = self._publish

    async def start(self) -> None:
        self._consumer._ensure_worker()
        sock = pathlib.Path(self.path)
        sock.parent.mkdir(parents=True, exist_ok=True)
        # A stale socket file (crashed previous daemon) blocks bind.
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        self._server = await asyncio.start_unix_server(self._on_client, path=self.path)
        os.chmod(self.path, 0o600)
        log.info("voice server listening path=%s", self.path)

    async def close(self) -> None:
        # Abort clients first: Server.wait_closed() waits for open
        # connections, so the accept side must be drained before it.
        for w in list(self._clients):
            w.close()
        await asyncio.gather(*(w.wait_closed() for w in list(self._clients)), return_exceptions=True)
        self._clients.clear()
        await self._consumer.close()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        log.info("voice server closed")

    async def _publish(self, event) -> None:
        # Consumer outbound path: fan out to every connected client.
        if not self._clients:
            return
        import json

        line = (json.dumps(event.model_dump(), ensure_ascii=False) + "\n").encode()
        for w in list(self._clients):
            try:
                w.write(line)
                await w.drain()
            except (ConnectionError, RuntimeError) as e:
                log.info("voice server client write failed, dropping: %s", e)
                self._clients.discard(w)

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._clients.add(writer)
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                await self._consumer.handle_raw_line(line.strip())
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        except Exception:
            log.exception("voice server client loop error")
        finally:
            self._clients.discard(writer)
            writer.close()
            log.info("voice server client disconnected (clients=%d)", len(self._clients))
