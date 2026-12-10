"""Contratos trocados ENTRE camadas.

Moram em `app.models` porque são o vocabulário comum de agentes, grafo e
infraestrutura: nenhum deles pode ser o dono sem obrigar os outros a
importar para cima. Este módulo só depende de outros modelos.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.models.task import AgentTask, EvaluationResult


class UsageReport(BaseModel):
    tokens: int = 0
    cost_usd: float = 0.0


class PlanningOutcome(BaseModel):
    plan: list[AgentTask]
    usage: UsageReport = Field(default_factory=UsageReport)


class JudgingOutcome(BaseModel):
    evaluation: EvaluationResult
    usage: UsageReport = Field(default_factory=UsageReport)


class AdvisingOutcome(BaseModel):
    diagnosis: str
    guidance: list[str] = Field(default_factory=list)
    escalate_tier: bool = False
    usage: UsageReport = Field(default_factory=UsageReport)


class ExecutionStrategy(BaseModel):
    apply_files: bool = True
    run_objective_validation: bool = True
    allow_autocorrect: bool = True
