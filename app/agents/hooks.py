"""Operator-owned, declarative tool lifecycle policy. Never executes user code."""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Iterator, Protocol


from app.infrastructure.audit import AuditEvent, build_audit_event
from app.models.tool_hooks import (
    HookAction as HookAction,
    HookEvent as HookEvent,
    ToolHookRule as ToolHookRule,
    parse_tool_hooks as parse_tool_hooks,
)


@dataclass(frozen=True)
class HookScope:
    workflow_id: str | None = None
    project_id: str | None = None
    client_id: str | None = None


_scope: ContextVar[HookScope] = ContextVar("tool_hook_scope", default=HookScope())


@contextmanager
def tool_hook_scope(scope: HookScope) -> Iterator[None]:
    """Bind only trusted service metadata; reset on success, failure or cancellation."""
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)


class HookAuditSink(Protocol):
    async def record(self, event: AuditEvent) -> None: ...


class ToolHookFailure(RuntimeError):
    """Safe failure body: no sink exception, tool arguments or output."""


@dataclass(frozen=True)
class ToolHookCall:
    run_id: str
    ordinal: int
    tool: str
    agent: str
    task_id: str | None = None


class ToolHookDispatcher:
    def __init__(
        self,
        rules: tuple[ToolHookRule, ...],
        audit: HookAuditSink,
        *,
        timeout_seconds: float = 2.0,
    ) -> None:
        if not 0 < timeout_seconds <= 10:
            raise ValueError("Hook audit timeout must be between 0 and 10 seconds")
        self._rules = rules
        self._audit = audit
        self._timeout = timeout_seconds

    async def dispatch(
        self,
        event: HookEvent,
        call: ToolHookCall,
        *,
        output_chars: int = 0,
        outcome: str = "allowed",
    ) -> bool:
        """Return whether delivery/execution may continue; restrictive rules win."""
        if not self._rules:
            return True
        try:
            matches = [
                rule
                for rule in self._rules
                if rule.event == event
                and fnmatchcase(call.tool, rule.tool)
                and fnmatchcase(call.agent, rule.agent)
                and (
                    rule.output_exceeds_chars is None
                    or output_chars > rule.output_exceeds_chars
                )
            ]
            allowed = all(rule.action == "audit" for rule in matches)
            if not allowed:
                outcome = "denied" if event == "pre_tool" else "suppressed"
            scope = _scope.get()
            record = build_audit_event(
                action=f"tool.{event}",
                outcome=outcome,
                workflow_id=scope.workflow_id,
                project_id=scope.project_id,
                client_id=scope.client_id,
                detail=json.dumps(
                    {
                        "run_id": call.run_id,
                        "ordinal": call.ordinal,
                        "tool": call.tool,
                        "agent": call.agent,
                        "task_id": call.task_id,
                        "rules": [rule.id for rule in matches],
                    },
                    separators=(",", ":"),
                ),
            )
            await asyncio.wait_for(self._audit.record(record), timeout=self._timeout)
            return allowed
        except Exception:
            # CancelledError inherits BaseException and must propagate unchanged.
            raise ToolHookFailure(
                "Tool hook failed; execution stopped safely."
            ) from None
