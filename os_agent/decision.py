from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from fusion_core import get_logger

log = get_logger("os_agent.decision")

# Bounded decision protocol (freefall-aligned): the decision model answers four
# typed questions, never free-form reasoning. Local heuristics cover the
# no-model path; a VLM backend is pluggable behind the same protocol.
RISKY_KEYWORDS = (
    "delete",
    "remove",
    "send",
    "pay",
    "purchase",
    "buy",
    "quit",
    "close",
    "format",
    "empty trash",
    "rm ",
)

QUESTIONS = ("for_me", "done", "risky", "stale")


class DecisionAction(Enum):
    PROCEED = "proceed"
    CONFIRM = "confirm"
    STOP = "stop"
    CANCEL = "cancel"


@dataclass(frozen=True)
class DecisionContext:
    task_text: str
    screen_fingerprint: str
    previous_fingerprint: str
    elapsed_ms: int
    matched_task: bool = True


@dataclass(frozen=True)
class DecisionVerdict:
    for_me: bool = True
    done: bool = False
    risky: bool = False
    stale: bool = False
    action: DecisionAction = DecisionAction.PROCEED
    source: str = "local"
    detail: dict[str, Any] = field(default_factory=dict)


class DecisionBackend(Protocol):
    async def decide(self, ctx: DecisionContext) -> DecisionVerdict: ...


def _derive_action(for_me: bool, done: bool, risky: bool, stale: bool) -> DecisionAction:
    if not for_me:
        return DecisionAction.STOP
    if stale:
        return DecisionAction.CANCEL
    if done:
        return DecisionAction.STOP
    if risky:
        return DecisionAction.CONFIRM
    return DecisionAction.PROCEED


class LocalHeuristicDecisionBackend:
    # Code-decided, zero-model default. Risky keyword -> CONFIRM (never silent
    # actuation of destructive verbs); unchanged screen fingerprint across a
    # dispatch window -> the screen stopped reacting, CANCEL as stale.
    def __init__(self, risky_keywords: tuple[str, ...] = RISKY_KEYWORDS) -> None:
        self.risky_keywords = risky_keywords

    async def decide(self, ctx: DecisionContext) -> DecisionVerdict:
        lowered = ctx.task_text.lower()
        risky = any(keyword in lowered for keyword in self.risky_keywords)
        stale = bool(ctx.screen_fingerprint) and ctx.screen_fingerprint == ctx.previous_fingerprint
        done = False
        action = _derive_action(ctx.matched_task, done, risky, stale)
        log.info(
            "local decision action=%s risky=%s stale=%s matched=%s",
            action.value,
            risky,
            stale,
            ctx.matched_task,
        )
        return DecisionVerdict(
            for_me=ctx.matched_task,
            done=done,
            risky=risky,
            stale=stale,
            action=action,
            source="local",
        )


class ModelDecisionBackend:
    # VLM backend: one structured prompt, four boolean answers. A missing
    # question is a protocol violation and raises — partial judgments must not
    # silently pass as full ones (same fail-closed direction as #69 verdicts).
    def __init__(self, mlx: Any, model: str) -> None:
        self.mlx = mlx
        self.model = model

    def _prompt(self, ctx: DecisionContext) -> str:
        return (
            "Answer exactly four questions about the current screen as JSON "
            'with keys "for_me", "done", "risky", "stale" (booleans, no extra keys).\n'
            f'Task: "{ctx.task_text}"\n'
            f"Seconds since dispatch: {ctx.elapsed_ms / 1000.0:.1f}\n"
            "for_me: is the screen currently showing the task this agent was asked to do?\n"
            "done: has the task already been completed?\n"
            "risky: would the next action be destructive or irreversible without confirmation?\n"
            "stale: is the screen unchanged since the previous check, meaning the task "
            "context has moved on and this instruction is outdated?"
        )

    async def decide(self, ctx: DecisionContext) -> DecisionVerdict:
        data = await self.mlx.chat_json(self._prompt(ctx), None, model=self.model)
        if not isinstance(data, dict):
            raise ValueError("decision backend returned non-object payload")
        missing = [question for question in QUESTIONS if not isinstance(data.get(question), bool)]
        if missing:
            raise ValueError(f"decision payload missing boolean question(s): {missing}")
        for_me, done, risky, stale = (data[question] for question in QUESTIONS)
        action = _derive_action(for_me, done, risky, stale)
        log.info("model decision action=%s source=model:%s", action.value, self.model)
        return DecisionVerdict(
            for_me=for_me,
            done=done,
            risky=risky,
            stale=stale,
            action=action,
            source=f"model:{self.model}",
        )


class StaleGate:
    # Dispatch gate for the streaming/barge-in path: every pending action passes
    # through the decision protocol right before actuation (freefall pre-act
    # revalidation). CANCEL verdicts drop the queued action instead of acting on
    # a stale screen.
    def __init__(self, backend: DecisionBackend) -> None:
        self.backend = backend

    async def check(self, ctx: DecisionContext) -> DecisionVerdict:
        verdict = await self.backend.decide(ctx)
        if verdict.action is DecisionAction.CANCEL:
            log.warning("stale gate cancelled dispatch fingerprint=%s", ctx.screen_fingerprint)
        return verdict
