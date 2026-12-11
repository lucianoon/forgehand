"""Regras declarativas de tool hooks: configuração validada, sem execução.

A aplicação das regras (auditoria, negação, supressão) fica em
`app.agents.hooks`; aqui só o contrato que settings e agentes compartilham.
"""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator


HookEvent = Literal["pre_tool", "post_tool", "tool_error"]


HookAction = Literal["audit", "deny", "suppress"]


class ToolHookRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    event: HookEvent
    action: HookAction = "audit"
    tool: str = Field(default="*", min_length=1, max_length=100)
    agent: str = Field(default="*", min_length=1, max_length=100)
    output_exceeds_chars: int | None = Field(default=None, ge=0, le=1_000_000)

    @model_validator(mode="after")
    def validate_action(self) -> Self:
        if self.action == "deny" and self.event != "pre_tool":
            raise ValueError("deny requires pre_tool")
        if self.action == "suppress" and self.event != "post_tool":
            raise ValueError("suppress requires post_tool")
        if self.output_exceeds_chars is not None and self.event != "post_tool":
            raise ValueError("output_exceeds_chars requires post_tool")
        return self


def parse_tool_hooks(raw: str) -> tuple[ToolHookRule, ...]:
    if len(raw) > 65_536:
        raise ValueError("TOOL_HOOKS_JSON exceeds 65536 characters")
    rules = TypeAdapter(list[ToolHookRule]).validate_json(raw)
    if len(rules) > 64:
        raise ValueError("TOOL_HOOKS_JSON exceeds 64 rules")
    if len({rule.id for rule in rules}) != len(rules):
        raise ValueError("Tool hook IDs must be unique")
    return tuple(rules)
