from __future__ import annotations

import asyncio

from fusion_core import get_logger

log = get_logger("os_agent.interrupt")

# Duplex compensation without a duplex model: barge-in is a state machine, not
# a model capability. A CancelToken per dispatch generation + a pending action
# queue gives the same user-facing behavior as full-duplex voice (talk over it
# and it stops): cancel the active generation, drop undrained actions, start a
# fresh generation for the new instruction.


class CancelToken:
    def __init__(self, generation: int = 0) -> None:
        self._cancelled = False
        self._reason: str | None = None
        self.generation = generation

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def reason(self) -> str | None:
        return self._reason

    def cancel(self, reason: str) -> None:
        # First reason wins — later cancels must not rewrite why we stopped.
        if not self._cancelled:
            self._cancelled = True
            self._reason = reason
            log.info("cancel token generation=%d reason=%s", self.generation, reason)


class InterruptController:
    def __init__(self) -> None:
        self._generation = 0
        self._active = CancelToken(self._generation)
        self._queue: asyncio.Queue[str] = asyncio.Queue()

    @property
    def active_token(self) -> CancelToken:
        return self._active

    def barge_in(self, reason: str) -> CancelToken:
        self._generation += 1
        self._active.cancel(reason)
        self._active = CancelToken(self._generation)
        log.info("barge-in generation=%d reason=%s", self._generation, reason)
        return self._active

    async def enqueue(self, action: str) -> None:
        if self._active.cancelled:
            log.info("enqueue dropped, generation %d already cancelled", self._generation)
            return
        await self._queue.put(action)

    async def drain(self) -> list[str]:
        if self._active.cancelled:
            dropped = 0
            while not self._queue.empty():
                self._queue.get_nowait()
                dropped += 1
            if dropped:
                log.warning("drain dropped %d pending action(s) after cancel", dropped)
            return []
        items: list[str] = []
        while not self._queue.empty():
            items.append(self._queue.get_nowait())
        return items
