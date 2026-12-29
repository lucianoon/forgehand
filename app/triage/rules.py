"""Regras da triagem: evidência entra, veredito sai. Sem rede e sem LLM.

O erro caro é dizer "pronto" para um PR que não está. Por isso toda dúvida cai
em NEEDS_YOU ou REFRESH; READY exige que todas as condições sejam conhecidas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum

from app.infrastructure.scm import CheckRun, CheckRunsResult

# Conclusões que não dizem nada sobre o código: o check precisa rodar de novo.
_INCONCLUSIVE = {"cancelled", "stale"}
# Anotações do próprio GitHub Actions que não explicam a falha.
_NOISE = re.compile(r"Process completed with exit code|runner-images")
_MERGEABLE_STATES = {"clean", "has_hooks"}


class Verdict(StrEnum):
    READY = "ready"
    REFRESH = "refresh"
    BASE_BROKEN = "base_broken"
    BROKEN_BY_PR = "broken_by_pr"
    REDUNDANT = "redundant"
    WAITING = "waiting"
    NEEDS_YOU = "needs_you"


@dataclass(frozen=True)
class Update:
    name: str
    old: str
    new: str

    @property
    def may_break(self) -> bool:
        """Versão principal mudou ou não dá para saber. Em 0.x, o segundo
        número faz o papel da versão principal."""
        old, new = version_numbers(self.old), version_numbers(self.new)
        if not old or not new:
            return True
        if old[0] != new[0]:
            return True
        return old[0] == 0 and (len(old) < 2 or len(new) < 2 or old[1] != new[1])

    def __str__(self) -> str:
        return f"{self.name} {self.old} → {self.new}"


@dataclass(frozen=True)
class Evidence:
    number: int
    title: str
    url: str
    head_sha: str
    base_ref: str
    only_dependabot: bool
    draft: bool
    mergeable: bool | None
    mergeable_state: str
    behind_by: int
    already_in_base: bool
    head: CheckRunsResult
    base: CheckRunsResult
    fork_point: CheckRunsResult  # a base de onde a branch do PR saiu
    updates: tuple[Update, ...] = ()
    updates_known: bool = False
    # Arquivos alterados que a CI do PR não dá sinal de exercitar.
    unexercised: tuple[str, ...] = ()


@dataclass(frozen=True)
class Triage:
    number: int
    title: str
    url: str
    head_sha: str
    verdict: Verdict
    reason: str
    next_step: str
    evidence: list[str] = field(default_factory=list)


def version_numbers(version: str) -> list[int]:
    # Um hash de commit pode começar com dígitos, mas não diz nada sobre a versão.
    if re.fullmatch(r"[0-9a-fA-F]{7,64}", version):
        return []
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)(?:[-+.]?[0-9A-Za-z.+-]*)?", version)
    return [int(part) for part in match.group(1).split(".")] if match else []


_SINGLE = re.compile(
    r"^Bumps \[?`?([^\]`\s]+)`?\]?(?:\([^)]*\))? from `?([^\s`]+)`? to `?([^\s`]+?)`?\.?\s*$",
    re.MULTILINE,
)
_LISTED = re.compile(
    r"^Updates `([^`]+)` from ([^\s`]+) to ([^\s`]+?)\.?\s*$", re.MULTILINE
)
_ROW = re.compile(
    r"^\| \[?([^\]|\s]+)\]?(?:\([^)]*\))? \| `([^`]+)` \| `([^`]+)` \|\s*$",
    re.MULTILINE,
)
_GROUP_SIZE = re.compile(r"\bwith (\d+) updates?\b")


def parse_updates(title: str, body: str) -> tuple[tuple[Update, ...], bool]:
    """Lê as versões do corpo do Dependabot. O segundo valor diz se a lista está
    completa: num grupo, a quantidade lida precisa bater com a do título."""
    body = body.replace("\r\n", "\n")
    found: dict[tuple[str, str, str], Update] = {}
    for pattern in (_SINGLE, _LISTED, _ROW):
        for name, old, new in pattern.findall(body):
            found[(name, old, new)] = Update(name, old, new)
    updates = tuple(found.values())
    size = _GROUP_SIZE.search(title)
    if size:
        return updates, len({u.name for u in updates}) == int(size.group(1))
    return updates, len(updates) == 1


def current(result: CheckRunsResult) -> CheckRunsResult:
    """Fica com o último resultado conclusivo de cada check.

    Só para a base: agendamentos acumulam execuções no mesmo commit, e uma falha
    antiga já resolvida não descreve a branch hoje. No PR vale o conjunto todo,
    porque esconder uma falha ali poderia virar um "pronto" errado."""
    latest: dict[str, CheckRun] = {}
    for check in sorted(result.checks, key=lambda c: (_conclusive(c), c.run_id)):
        latest[check.name] = check
    return CheckRunsResult(state=result.state, checks=list(latest.values()))


def _conclusive(check: CheckRun) -> bool:
    return check.completed and check.conclusion not in _INCONCLUSIVE


_SOURCE = re.compile(
    r"\[`?([^\]`\s]+)`?\]\(https://github\.com/([A-Za-z0-9-]+/[A-Za-z0-9._-]+)[^)]*\)"
)


def parse_sources(body: str) -> dict[str, str]:
    """Repositório de cada dependência, lido só do cabeçalho do Dependabot: o
    resto do corpo é texto copiado de terceiros."""
    return dict(_SOURCE.findall(body.split("<details>")[0]))


def _failed(result: CheckRunsResult) -> set[str]:
    return {
        c.name
        for c in result.checks
        if c.passed is False and c.conclusion not in _INCONCLUSIVE
    }


def _succeeded(result: CheckRunsResult) -> set[str]:
    """Nomes em que toda execução terminou em sucesso (matrizes repetem nome)."""
    names = {c.name for c in result.checks if c.conclusion == "success"}
    return names - {c.name for c in result.checks if c.conclusion != "success"}


def _names(names: set[str]) -> str:
    ordered = sorted(names)
    extra = f" e mais {len(ordered) - 3}" if len(ordered) > 3 else ""
    return ", ".join(ordered[:3]) + extra


def triage(item: Evidence) -> Triage:
    verdict, reason, next_step = _decide(item)
    notes = [f"checks: {item.head.state} ({len(item.head.checks)})"]
    if item.behind_by:
        notes.append(f"{item.behind_by} commit(s) atrás de {item.base_ref}")
    notes += [f"pode quebrar: {u}" for u in item.updates if u.may_break]
    if not item.updates_known:
        notes.append("não consegui ler todas as versões do PR")
    notes += [f"a CI não dá sinal de usar: {path}" for path in item.unexercised]
    if verdict in {Verdict.BROKEN_BY_PR, Verdict.BASE_BROKEN}:
        notes += [f for f in item.head.failures if not _NOISE.search(f)][:3]
    return Triage(
        number=item.number,
        title=item.title,
        url=item.url,
        head_sha=item.head_sha,
        verdict=verdict,
        reason=reason,
        next_step=next_step,
        evidence=notes,
    )


def _decide(item: Evidence) -> tuple[Verdict, str, str]:
    rebase = "comente `@dependabot rebase` no PR e rode a triagem de novo"
    review = "revise o PR antes de decidir"
    if not item.only_dependabot:
        return (
            Verdict.NEEDS_YOU,
            "há commits que não são assinados pelo Dependabot",
            review,
        )
    if item.draft:
        return Verdict.NEEDS_YOU, "o PR é um rascunho", review
    if item.already_in_base:
        return (
            Verdict.REDUNDANT,
            f"{item.base_ref} já tem o mesmo conteúdo",
            "feche o PR",
        )
    if item.mergeable is False or item.mergeable_state == "dirty":
        return Verdict.REFRESH, f"há conflito com {item.base_ref}", rebase
    if item.head.state == "none":
        return Verdict.NEEDS_YOU, "nenhum check rodou neste PR", review
    if item.head.state == "pending":
        return Verdict.WAITING, "ainda há checks rodando", "espere a CI terminar"
    if item.head.state == "failure":
        return _decide_failure(item, rebase, review)
    return _decide_green(item, rebase, review)


def _decide_failure(
    item: Evidence, rebase: str, review: str
) -> tuple[Verdict, str, str]:
    failed = _failed(item.head)
    if not failed:
        return Verdict.REFRESH, "os checks foram cancelados, não reprovados", rebase
    base_failed = _failed(item.base)
    if failed <= base_failed:
        return (
            Verdict.BASE_BROKEN,
            f"{item.base_ref} falha nos mesmos checks: {_names(failed)}",
            f"conserte {item.base_ref} primeiro; este PR não é a causa conhecida",
        )
    # Regressão provada vem antes: uma falha herdada não pode escondê-la.
    reference = item.fork_point if item.behind_by else item.base
    proven = (failed - base_failed) & _succeeded(reference)
    if proven:
        return (
            Verdict.BROKEN_BY_PR,
            f"passava em {item.base_ref} e falha com a atualização: {_names(proven)}",
            "veja o log da CI; corrija no PR ou recuse a atualização",
        )
    if item.behind_by and failed & _failed(item.fork_point):
        if failed & base_failed:
            return (
                Verdict.NEEDS_YOU,
                f"parte das falhas também existe em {item.base_ref}",
                review,
            )
        return (
            Verdict.REFRESH,
            f"{item.base_ref} estava quebrada quando a CI rodou e já não está",
            rebase,
        )
    only_here = failed - base_failed
    if item.behind_by and only_here <= _succeeded(item.base):
        return (
            Verdict.REFRESH,
            "falta resultado da CI na base antiga para achar a causa",
            rebase,
        )
    return (
        Verdict.NEEDS_YOU,
        f"não há resultado em {item.base_ref} para comparar: {_names(only_here)}",
        review,
    )


def _decide_green(item: Evidence, rebase: str, review: str) -> tuple[Verdict, str, str]:
    if not any(c.conclusion == "success" for c in item.head.checks):
        return Verdict.NEEDS_YOU, "os checks foram todos pulados", review
    if item.behind_by:
        return (
            Verdict.REFRESH,
            f"a CI passou, mas com uma {item.base_ref} antiga",
            rebase,
        )
    if item.unexercised:
        return (
            Verdict.NEEDS_YOU,
            "a CI passou, mas não dá sinal de testar o que mudou",
            review,
        )
    if not item.updates_known:
        return Verdict.NEEDS_YOU, "não consegui ler todas as versões", review
    risky = [u for u in item.updates if u.may_break]
    if risky:
        return (
            Verdict.NEEDS_YOU,
            f"a CI passou, mas a versão pode quebrar: {risky[0]}",
            "leia as notas da versão antes de aceitar",
        )
    if item.mergeable is not True or item.mergeable_state not in _MERGEABLE_STATES:
        return (
            Verdict.NEEDS_YOU,
            f"o GitHub não liberou o merge ({item.mergeable_state or 'desconhecido'})",
            review,
        )
    return (
        Verdict.READY,
        f"CI verde sobre a {item.base_ref} atual, sem versão principal nova",
        f"pode aceitar o commit {item.head_sha[:7]}",
    )
