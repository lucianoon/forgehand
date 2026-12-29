"""CLI do Forgehand: envia pedidos e acompanha uma API em execução.

Configuração: FORGEHAND_URL (http://localhost:8000) e FORGEHAND_API_KEY
(dev-key). Progresso vai para stderr; entrega ou --json vão para stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.factory.scaffold import (
    CONFIG_FILENAME,
    PROFILE_FILENAME,
    ScaffoldError,
    build_scaffold,
    write_scaffold,
)
from app.factory.intake import (
    DirectWorkOrderInput,
    GitHubIssueWorkOrderInput,
    parse_github_issue_url,
)
from app.infrastructure.scm import (
    GitHubSCMClient,
    SCMError,
    StaticTokenProvider,
    build_token_provider_from_env,
)
from app.triage.github import DependencyTriage, ExplainedTriage
from app.triage.notes import Change
from app.triage.rules import Verdict

SUCCESS = {"completed", "ready_for_human_review"}
TERMINAL = SUCCESS | {"failed", "cancelled"}
WAITING = {"awaiting_decision"}


def _nonblank(value: str) -> str:
    value = value.strip()
    if not value:
        raise argparse.ArgumentTypeError("informe um texto não vazio")
    return value


def _positive_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("informe um número finito maior que zero")
    return number


def _poll_seconds(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("informe um número finito maior ou igual a zero")
    return number


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("informe um inteiro maior que zero")
    return number


def _repository(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9._-]+", value):
        raise argparse.ArgumentTypeError("use o formato owner/repo")
    return value


def _tracking_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--timeout", type=_positive_float, default=900.0,
                        help="tempo de acompanhamento; expirar não cancela a execução")
    parser.add_argument("--poll-seconds", type=_poll_seconds, default=2.0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="forgehand", description="Cliente de linha de comando do Forgehand")
    parser.add_argument("--url", default=os.getenv("FORGEHAND_URL", "http://localhost:8000"))
    parser.add_argument("--api-key", default=os.getenv("FORGEHAND_API_KEY", "dev-key"))
    parser.add_argument("--json", action="store_true", help="imprime o status completo em JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="cria um workflow analítico e acompanha até o fim")
    run.add_argument("--project", required=True)
    run.add_argument("--request", required=True)
    run.add_argument("--criterion", action="append", default=[], help="critério de aceitação (repetível)")
    run.add_argument("--budget-usd", type=float, default=None)
    run.add_argument("--max-iterations", type=int, default=None)
    run.add_argument("--no-wait", action="store_true", help="só cria e imprime o id")
    _tracking_options(run)

    deliver = sub.add_parser("deliver", help="executa uma entrega por PR com CI e merge humano")
    deliver.add_argument("--project", required=True, type=_nonblank)
    source = deliver.add_mutually_exclusive_group(required=True)
    source.add_argument("--repository", type=_nonblank, help="repositório GitHub owner/repo")
    source.add_argument("--issue", type=_nonblank, help="URL HTTPS de uma issue GitHub")
    deliver.add_argument("--request", type=_nonblank, help="resultado desejado; obrigatório com --repository")
    deliver.add_argument("--criterion", action="append", required=True, type=_nonblank,
                         help="critério de aceitação (repetível)")
    deliver.add_argument("--budget-usd", required=True, type=_positive_float)
    deliver.add_argument("--base-ref", default="main", type=_nonblank)
    deliver.add_argument("--expected-base-sha", type=_nonblank, help="commit esperado; somente com --repository")
    deliver.add_argument("--build-profile", type=_nonblank)
    deliver.add_argument("--idempotency-key", type=_nonblank, help="reutilize a mesma chave para repetir o mesmo pedido")
    deliver.add_argument("--max-tokens", type=_positive_int, default=500_000)
    deliver.add_argument("--max-iterations", type=_positive_int, default=3)
    deliver.add_argument("--max-wall-clock-seconds", type=_positive_int, default=1800)
    deliver.add_argument("--no-wait", action="store_true", help="só cria e imprime o id")
    deliver.add_argument("--dry-run", action="store_true", help="valida e imprime o pedido JSON sem acessar a rede")
    _tracking_options(deliver)

    wait = sub.add_parser("wait", help="acompanha uma execução existente sem reenviar o pedido")
    wait.add_argument("workflow_id", type=_nonblank)
    _tracking_options(wait)

    init = sub.add_parser(
        "init",
        help="gera forgehand.toml e um rascunho de perfil de build para este repositório",
    )
    init.add_argument("--path", default=".", help="raiz do repositório (padrão: diretório atual)")
    init.add_argument("--ecosystem", choices=["python", "node"],
                      help="obrigatório quando pyproject.toml e package.json coexistem")
    init.add_argument("--force", action="store_true", help="sobrescreve arquivos existentes")
    init.add_argument("--print", dest="print_only", action="store_true",
                      help="imprime os rascunhos sem gravar arquivos")

    triage = sub.add_parser(
        "triage",
        help="diz quais PRs do Dependabot dá para aceitar; só leitura e sem IA",
    )
    triage.add_argument("repository", type=_repository, help="repositório GitHub owner/repo")
    triage.add_argument("--json", dest="triage_json", action="store_true",
                        help="imprime o resultado em JSON")

    doctor = sub.add_parser("doctor", help="diagnostica a instalação sem iniciar IA")
    doctor.add_argument("--json", dest="doctor_json", action="store_true",
                        help="imprime o diagnóstico validado em JSON")

    status = sub.add_parser("status", help="consulta um workflow")
    status.add_argument("workflow_id")
    decide = sub.add_parser("decide", help="responde ao gate humano")
    decide.add_argument("workflow_id")
    decide.add_argument("decision", choices=["retry", "accept_partial", "abort"])
    cancel = sub.add_parser("cancel", help="cancela um workflow")
    cancel.add_argument("workflow_id")

    code = sub.add_parser(
        "code",
        help="executa uma tarefa de código direto do terminal (estilo Claude Code / Codex)",
    )
    code.add_argument("prompt", help="instrução de codificação ou análise")
    code.add_argument("--project", default=os.getenv("FORGEHAND_PROJECT", "default"))
    code.add_argument("--criterion", action="append", default=[], help="critério de aceitação (repetível)")
    code.add_argument("--budget-usd", type=float, default=None)
    code.add_argument("--show-diff", action="store_true", help="exibe os diffs aplicados ao final")
    code.add_argument(
        "--auto-approve",
        action="store_true",
        help="aprova automaticamente (accept_partial) caso pare em gate humano",
    )
    code.add_argument("--timeout", type=float, default=900.0)
    code.add_argument("--poll-seconds", type=float, default=1.0)

    chat = sub.add_parser(
        "chat",
        help="inicia sessão interativa multi-turno no terminal (REPL estilo Claude Code)",
    )
    chat.add_argument("--project", default=os.getenv("FORGEHAND_PROJECT", "default"))
    chat.add_argument("--show-diff", action="store_true", help="exibe diffs a cada turno")
    chat.add_argument("--timeout", type=float, default=900.0)
    chat.add_argument("--poll-seconds", type=float, default=1.0)
    return parser


def _delivery_body(args: argparse.Namespace) -> dict[str, Any]:
    if args.repository and not args.request:
        raise ValueError("--repository exige --request")
    if args.issue and (args.request is not None or args.expected_base_sha is not None):
        raise ValueError("--issue não aceita --request nem --expected-base-sha")
    ref = args.base_ref
    # Match the factory workspace's permitted ASCII ref alphabet before dispatch.
    if (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", ref) is None or ref.endswith(("/", "."))
            or ".." in ref or "@{" in ref or "//" in ref
            or re.search(r"[\x00-\x20\x7f~^:?*\[\\]", ref)
            or any(part.startswith(".") or part.endswith(".lock") for part in ref.split("/"))):
        raise ValueError("--base-ref deve ser uma referência permitida pela fábrica")
    repository = args.repository
    if args.issue:
        repository, _, _ = parse_github_issue_url(args.issue, ["github.com"])
    if (not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repository)
            or repository.split("/")[1] in {".", ".."}):
        raise ValueError("o destino deve usar owner/repo válido do GitHub")
    order: dict[str, Any] = {
        "base_ref": ref,
        "acceptance_criteria": args.criterion,
        "limits": {
            "max_tokens": args.max_tokens,
            "max_cost_usd": args.budget_usd,
            "max_iterations": args.max_iterations,
            "max_wall_clock_seconds": args.max_wall_clock_seconds,
        },
        "build_profile": args.build_profile,
        "idempotency_key": args.idempotency_key or str(uuid4()),
        "delivery_policy": {
            "create_pull_request": True, "wait_for_checks": True,
            "checks_timeout_seconds": 900, "require_human_merge": True,
        },
    }
    model: DirectWorkOrderInput | GitHubIssueWorkOrderInput
    if args.repository:
        model = DirectWorkOrderInput.model_validate({**order, "repository": args.repository,
            "requested_outcome": args.request, "expected_base_sha": args.expected_base_sha})
    else:
        model = GitHubIssueWorkOrderInput.model_validate({**order, "issue_url": args.issue})
    return {"project_id": args.project, "work_order": model.model_dump(mode="json", exclude_none=True)}


def _client(args: argparse.Namespace, transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(
        base_url=args.url,
        headers={"X-API-Key": args.api_key, "content-type": "application/json; charset=utf-8"},
        timeout=30, transport=transport,
    )


class _InvalidAPIResponse(ValueError):
    """The API did not return the expected contract; never include its body."""


class _ResponseModel(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class _WorkflowReceipt(_ResponseModel):
    workflow_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,254}$")


class _PendingDecision(_ResponseModel):
    reason: str | None = None
    options: list[str] | None = None


class _DeliverySummary(_ResponseModel):
    url: str | None = None
    commit_sha: str | None = None
    ci_state: str | None = None


class _StatusPayload(_WorkflowReceipt):
    status: Literal["queued", "running", "completed", "ready_for_human_review",
                    "failed", "cancelled", "awaiting_decision"]
    current_stage: str | None = None
    iteration: int | None = Field(default=None, ge=0)
    usage: dict[str, float] | None = None
    tasks: list[dict[str, Any]] | None = None
    pending_decision: _PendingDecision | None = None
    delivery: _DeliverySummary | None = None
    final_output: str | None = None


class _InstallationCheck(_ResponseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,79}$")
    status: Literal["pass", "fail", "warning"]
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{0,119}$")
    detail: str | None = Field(default=None, max_length=1000)


class _InstallationWorkers(_ResponseModel):
    active: int = Field(ge=0)
    compatible: int = Field(ge=0)
    incompatible: int = Field(ge=0)
    legacy: int = Field(ge=0)


class _InstallationConfiguration(_ResponseModel):
    workspace_root: str | None = None
    workspace_identity: str | None = None
    build_profiles_digest: str | None = None
    source_digest: str | None = None
    dependency_network_enabled: bool = False
    approved_scm_hosts: list[str] = Field(default_factory=list)
    queue_backend: str
    checkpointer_backend: str
    command_backend: str
    docker_socket: str | None = None


class _InstallationJobs(_ResponseModel):
    incompatible: int = Field(ge=0)
    legacy_unbound: int = Field(ge=0)
    unconfigured: int = Field(ge=0)


class _InstallationReport(_ResponseModel):
    schema_version: Literal[1]
    ready: bool
    factory_mode: bool
    revision: str | None
    fingerprint: str | None
    checks: list[_InstallationCheck] = Field(min_length=1)
    workers: _InstallationWorkers
    jobs: _InstallationJobs
    expected_workers: int = Field(ge=1)
    configuration: _InstallationConfiguration


def _doctor(client: httpx.Client, as_json: bool) -> int:
    response = client.get("/operations/installation")
    if response.status_code not in {200, 503}:
        return _fail(response)
    try:
        report = _InstallationReport.model_validate(_response_object(response))
    except ValidationError:
        raise _InvalidAPIResponse() from None
    if (report.ready and any(check.status == "fail" for check in report.checks)) or (
        report.ready != (response.status_code == 200)
    ):
        raise _InvalidAPIResponse()
    if as_json:
        # Emit the validated contract only, never an arbitrary server response body.
        sys.stdout.write(report.model_dump_json(indent=2) + "\n")
    else:
        state = "pronta" if report.ready else "precisa de atenção"
        sys.stdout.write(f"Instalação {state}.\n")
        for check in report.checks:
            detail = f" — {check.detail}" if check.detail else ""
            sys.stdout.write(f"[{check.status}] {check.name}: {check.code}{detail}\n")
        workers = report.workers
        sys.stdout.write(
            f"Workers compatíveis: {workers.compatible}/{report.expected_workers} exigidos "
            f"({workers.active} ativos).\n"
        )
    return 0 if report.ready else 1


def _response_object(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        raise _InvalidAPIResponse() from None
    if not isinstance(payload, dict):
        raise _InvalidAPIResponse()
    return payload


def _created_id(response: httpx.Response) -> str:
    try:
        return _WorkflowReceipt.model_validate(_response_object(response)).workflow_id
    except ValidationError:
        raise _InvalidAPIResponse() from None


def _status_payload(response: httpx.Response, workflow_id: str) -> dict[str, Any]:
    payload = _response_object(response)
    try:
        validated = _StatusPayload.model_validate(payload)
    except ValidationError:
        raise _InvalidAPIResponse() from None
    if validated.workflow_id != workflow_id:
        raise _InvalidAPIResponse()
    # Validate without replacing the original document returned by --json.
    return payload


def _fail(response: httpx.Response) -> int:
    messages = {
        400: "Pedido rejeitado pela API.", 401: "Autenticação recusada.",
        403: "Acesso ou papel insuficiente.", 404: "Recurso não encontrado.",
        409: "Conflito de estado ou configuração.", 422: "Pedido inválido para a API.",
        429: "Limite de requisições excedido.",
    }
    # Proxies and servers can return arbitrary HTML/JSON, including credentials.
    detail = messages.get(response.status_code, "A API não concluiu a solicitação.")
    sys.stderr.write(f"erro {response.status_code}: {detail}\n")
    return 2


def _uncertain_submission_hint() -> None:
    sys.stderr.write("O envio pode ter sido recebido. Consulte o histórico ou repita o mesmo pedido com a mesma --idempotency-key.\n")


def _print_status(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return
    usage = payload.get("usage") or {}
    sys.stderr.write(
        f"[{payload.get('status')}] etapa={payload.get('current_stage')} iteração={payload.get('iteration')} "
        f"tarefas={len(payload.get('tasks') or [])} custo=US$ {float(usage.get('cost_usd') or 0):.4f}\n"
    )
    pending = payload.get("pending_decision")
    if pending:
        sys.stderr.write(f"gate humano: {pending.get('reason')} · opções: {', '.join(pending.get('options') or [])}\n")
    delivery = payload.get("delivery") or {}
    if delivery:
        sys.stdout.write(
            f"PR: {delivery.get('url') or 'não disponível'}\n"
            f"Commit: {delivery.get('commit_sha') or 'não disponível'}\n"
            f"CI: {delivery.get('ci_state') or 'não disponível'}\n"
        )
    if payload.get("status") == "ready_for_human_review":
        sys.stdout.write("Pronto para revisão; o merge é uma decisão humana.\n")
    if payload.get("final_output"):
        sys.stdout.write(str(payload["final_output"]) + "\n")


def _resume_hint(workflow_id: str) -> None:
    sys.stderr.write(f"A execução não foi cancelada. Retome com: forgehand wait {workflow_id}\n")


def _extract_applied_diffs(payload: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    applied: list[str] = []
    diffs: list[dict[str, Any]] = []
    for task in payload.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        result = task.get("result")
        if not isinstance(result, dict):
            continue
        workspace = result.get("workspace")
        if not isinstance(workspace, dict):
            continue
        for path in workspace.get("applied_files") or []:
            if isinstance(path, str) and path not in applied:
                applied.append(path)
        for diff in workspace.get("file_diffs") or []:
            if isinstance(diff, dict):
                diffs.append(diff)
    return applied, diffs


def _print_diffs(payload: dict[str, Any]) -> None:
    applied, diffs = _extract_applied_diffs(payload)
    if applied:
        sys.stderr.write(f"arquivos modificados ({len(applied)}): {', '.join(applied)}\n")
    for diff in diffs:
        diff_text = str(diff.get("diff") or "").strip()
        if diff_text:
            sys.stdout.write(diff_text + "\n")


def _wait_with_payload(
    client: httpx.Client,
    workflow_id: str,
    timeout: float,
    poll: float,
    as_json: bool,
) -> tuple[int, dict[str, Any] | None]:
    deadline = time.monotonic() + timeout
    last_stage = None
    while time.monotonic() < deadline:
        try:
            response = client.get(f"/workflows/{workflow_id}")
        except httpx.RequestError:
            sys.stderr.write(f"Falha de transporte ao consultar workflow {workflow_id}.\n")
            _resume_hint(workflow_id)
            return 2, None
        if response.status_code != 200:
            result = _fail(response)
            _resume_hint(workflow_id)
            return result, None
        try:
            payload = _status_payload(response, workflow_id)
        except _InvalidAPIResponse:
            sys.stderr.write("Resposta inválida da API ao consultar o workflow.\n")
            _resume_hint(workflow_id)
            return 2, None
        stage = (payload.get("status"), payload.get("current_stage"))
        if stage != last_stage and not as_json:
            sys.stderr.write(f"  {stage[0]} · {stage[1]}\n")
            last_stage = stage
        if payload.get("status") in TERMINAL or payload.get("status") in WAITING:
            _print_status(payload, as_json)
            return (0 if payload.get("status") in SUCCESS else 1), payload
        time.sleep(min(poll, max(0, deadline - time.monotonic())))
    sys.stderr.write(f"timeout após {timeout:g}s aguardando {workflow_id}\n")
    _resume_hint(workflow_id)
    return 3, None


def _wait(client: httpx.Client, workflow_id: str, timeout: float, poll: float, as_json: bool) -> int:
    code, _ = _wait_with_payload(client, workflow_id, timeout, poll, as_json)
    return code


def _run_code(client: httpx.Client, args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"project_id": args.project, "request": args.prompt}
    if args.criterion:
        body["acceptance_criteria"] = args.criterion
    if args.budget_usd is not None:
        body["budget"] = {"max_cost_usd": args.budget_usd}
    response = client.post("/workflows", content=json.dumps(body, ensure_ascii=False).encode("utf-8"))
    if response.status_code != 202:
        return _fail(response)
    workflow_id = _created_id(response)
    sys.stderr.write(f"workflow {workflow_id}\n")
    code, payload = _wait_with_payload(
        client, workflow_id, args.timeout, args.poll_seconds, args.json
    )
    if (
        payload is not None
        and payload.get("status") in WAITING
        and args.auto_approve
    ):
        sys.stderr.write("auto-approve: enviando 'accept_partial'...\n")
        dec = client.post(
            f"/workflows/{workflow_id}/decision", json={"decision": "accept_partial"}
        )
        if dec.status_code != 202:
            return _fail(dec)
        code, payload = _wait_with_payload(
            client, workflow_id, args.timeout, args.poll_seconds, args.json
        )
    if payload is not None and args.show_diff and not args.json:
        _print_diffs(payload)
    return code


def _run_chat(client: httpx.Client, args: argparse.Namespace) -> int:
    sys.stderr.write(
        f"Forgehand Chat (projeto={args.project}) — digite sua instrução ou "
        "/diff, /status, /approve, /retry, /abort, /clear, /exit\n"
    )
    history: list[str] = []
    last_workflow_id: str | None = None
    last_payload: dict[str, Any] | None = None
    while True:
        sys.stderr.write("forgehand> ")
        sys.stderr.flush()
        line = sys.stdin.readline()
        if not line:
            break
        prompt = line.strip()
        if not prompt:
            continue
        if prompt in {"/exit", "/quit"}:
            break
        if prompt.lower() in {
            "oi",
            "olá",
            "ola",
            "hi",
            "hello",
            "hey",
            "bom dia",
            "boa tarde",
            "boa noite",
            "/help",
            "help",
            "ajuda",
        }:
            sys.stdout.write(
                "Olá! Sou o Forgehand. Posso explorar o repositório, criar/editar "
                "arquivos, rodar pytest/ruff/mypy e corrigir erros automaticamente.\n"
                "Exemplos:\n"
                "  - Explique a arquitetura deste projeto\n"
                "  - Adicione uma função em src/calculator.py e crie os testes\n"
                "Comandos da sessão: /diff, /status, /approve, /retry, /abort, /clear, /exit\n"
            )
            continue
        if prompt == "/clear":
            history.clear()
            sys.stderr.write("histórico de sessão limpo\n")
            continue
        if prompt == "/status":
            if not last_workflow_id:
                sys.stderr.write("nenhum workflow ativo na sessão\n")
                continue
            resp = client.get(f"/workflows/{last_workflow_id}")
            if resp.status_code == 200:
                last_payload = _status_payload(resp, last_workflow_id)
                _print_status(last_payload, args.json)
            else:
                _fail(resp)
            continue
        if prompt == "/diff":
            if last_payload is None:
                sys.stderr.write("nenhum resultado disponível para exibir diff\n")
            else:
                _print_diffs(last_payload)
            continue
        if prompt in {"/approve", "/retry", "/abort"}:
            if not last_workflow_id:
                sys.stderr.write("nenhum workflow pendente na sessão\n")
                continue
            decision_map = {
                "/approve": "accept_partial",
                "/retry": "retry",
                "/abort": "abort",
            }
            decision = decision_map[prompt]
            dec = client.post(
                f"/workflows/{last_workflow_id}/decision",
                json={"decision": decision},
            )
            if dec.status_code != 202:
                _fail(dec)
                continue
            _, last_payload = _wait_with_payload(
                client, last_workflow_id, args.timeout, args.poll_seconds, args.json
            )
            if last_payload is not None and args.show_diff and not args.json:
                _print_diffs(last_payload)
            continue

        composed_request = prompt
        if history:
            recent = "\n".join(f"- {entry}" for entry in history[-3:])
            composed_request = (
                f"Contexto recente da sessão interativa:\n{recent}\n\n"
                f"Solicitação atual:\n{prompt}"
            )
        if len(composed_request) < 10:
            composed_request = f"Tarefa solicitada: {composed_request}"
        response = client.post(
            "/workflows",
            content=json.dumps(
                {"project_id": args.project, "request": composed_request},
                ensure_ascii=False,
            ).encode("utf-8"),
        )
        if response.status_code != 202:
            _fail(response)
            continue
        last_workflow_id = _created_id(response)
        sys.stderr.write(f"workflow {last_workflow_id}\n")
        _, last_payload = _wait_with_payload(
            client, last_workflow_id, args.timeout, args.poll_seconds, args.json
        )
        if last_payload is not None:
            applied, _ = _extract_applied_diffs(last_payload)
            summary_note = f"Pedido: {prompt}"
            if applied:
                summary_note += f" (arquivos tocados: {', '.join(applied)})"
            history.append(summary_note)
            if args.show_diff and not args.json:
                _print_diffs(last_payload)
    return 0


def _init(args: argparse.Namespace) -> int:
    """Local e offline: não acessa a API, não chama modelos, não executa o repositório."""
    root = Path(args.path)
    try:
        scaffold = build_scaffold(root, ecosystem=args.ecosystem, environ=os.environ)
        if args.print_only:
            sys.stdout.write(f"# {CONFIG_FILENAME}\n{scaffold.config_toml}\n")
            sys.stdout.write(f"# {PROFILE_FILENAME}\n{scaffold.profile_json}")
        else:
            for path in write_scaffold(root, scaffold, force=args.force):
                sys.stderr.write(f"criado {path}\n")
    except ScaffoldError as error:
        sys.stderr.write(f"erro: {error}\n")
        return 2
    sys.stderr.write(
        f"Ecossistema: {scaffold.ecosystem} · perfil: {scaffold.profile_name}\n"
        f"{PROFILE_FILENAME} é um rascunho para o operador revisar. Para o modo fábrica,\n"
        "copie o conteúdo para FACTORY_BUILD_PROFILES_JSON no servidor; o Forgehand\n"
        "nunca carrega perfis a partir do checkout.\n"
    )
    for note in scaffold.notes:
        sys.stderr.write(f"atenção: {note}\n")
    return 0


_TRIAGE_LABELS = {
    Verdict.READY: "Pronto para aceitar",
    Verdict.NEEDS_YOU: "Precisa de você",
    Verdict.BROKEN_BY_PR: "Quebrado pela atualização",
    Verdict.BASE_BROKEN: "A branch base está quebrada",
    Verdict.REFRESH: "Precisa atualizar e rodar a CI de novo",
    Verdict.WAITING: "Aguardando a CI",
    Verdict.REDUNDANT: "Redundante",
}


def _plain(text: str) -> str:
    """Títulos e mensagens vêm de terceiros: sem quebras nem controle de terminal."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _print_change(change: Change) -> None:
    write = sys.stdout.write
    write(f"\n     O que mudou em {_plain(change.name)} {_plain(change.old)} → {_plain(change.new)}\n")
    write(f"       Notas: {_plain(change.summary)}\n")
    if change.notes_url:
        write(f"       {_plain(change.notes_url)}\n")
    for item in change.excerpts:
        write(f"       {_plain(item.version)}: “{_plain(item.text)}”\n")
    write(f"       No seu código: {_plain(change.usage)}\n")
    for path in change.used_in:
        write(f"         {_plain(path)}\n")


def _print_triage(repository: str, results: list[ExplainedTriage]) -> None:
    write = sys.stdout.write
    write(f"{repository}: {len(results)} PR(s) do Dependabot aberto(s)\n")
    for verdict, label in _TRIAGE_LABELS.items():
        group = [item for item in results if item.verdict is verdict]
        if not group:
            continue
        write(f"\n{label} ({len(group)})\n")
        for item in group:
            write(f"  #{item.number} {_plain(item.title)}\n")
            write(f"     Motivo: {_plain(item.reason)}\n")
            write(f"     Próximo passo: {_plain(item.next_step)}\n")
            for note in item.evidence:
                write(f"     - {_plain(note)[:200]}\n")
            write(f"     {_plain(item.url)}\n")
            for change in item.changes:
                _print_change(change)
            if item.changes:
                write("\n")
    if sum(item.verdict is Verdict.READY for item in results) > 1:
        write("\nAceite um por vez: cada merge muda a base e pede nova triagem.\n")


async def _triage_async(
    repository: str, transport: httpx.AsyncBaseTransport | None
) -> list[ExplainedTriage]:
    async with httpx.AsyncClient(
        base_url="https://api.github.com",
        timeout=30.0,
        transport=transport,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    ) as http:
        provider = build_token_provider_from_env(client=http)
        if provider is None:
            token = os.getenv("GH_TOKEN", "")
            if not token:
                raise SCMError(
                    "defina GITHUB_TOKEN com permissão de leitura. "
                    "Com o GitHub CLI: export GITHUB_TOKEN=$(gh auth token)"
                )
            provider = StaticTokenProvider(token)
        client = GitHubSCMClient(token_provider=provider, client=http)
        return await DependencyTriage(client, repository).run()


def _triage(args: argparse.Namespace, transport: httpx.AsyncBaseTransport | None) -> int:
    """Direto no GitHub, sem servidor Forgehand: só GET, nenhum modelo."""
    try:
        results = asyncio.run(_triage_async(args.repository, transport))
    except SCMError as error:
        sys.stderr.write(f"erro: {_plain(str(error))}\n")
        return 2
    except httpx.HTTPError as error:
        sys.stderr.write(f"erro: falha ao acessar o GitHub ({type(error).__name__})\n")
        return 2
    if args.json or args.triage_json:
        payload = {"repository": args.repository, "pull_requests": [asdict(r) for r in results]}
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    else:
        _print_triage(args.repository, results)
    return 0


def _execute(args: argparse.Namespace, client: httpx.Client, body: dict[str, Any] | None) -> int:
    if args.command == "doctor":
        return _doctor(client, args.json or args.doctor_json)
    if args.command == "code":
        return _run_code(client, args)
    if args.command == "chat":
        return _run_chat(client, args)
    if args.command in {"run", "deliver"}:
        assert body is not None
        response = client.post("/workflows", content=json.dumps(body, ensure_ascii=False).encode("utf-8"))
        if response.status_code != 202:
            result = _fail(response)
            if args.command == "deliver" and (response.status_code == 408 or response.status_code >= 500):
                _uncertain_submission_hint()
            return result
        workflow_id = _created_id(response)
        sys.stderr.write(f"workflow {workflow_id}\n")
        if args.no_wait:
            sys.stdout.write(workflow_id + "\n")
            return 0
        return _wait(client, workflow_id, args.timeout, args.poll_seconds, args.json)
    if args.command == "wait":
        return _wait(client, args.workflow_id, args.timeout, args.poll_seconds, args.json)
    if args.command == "status":
        response = client.get(f"/workflows/{args.workflow_id}")
        if response.status_code != 200:
            return _fail(response)
        _print_status(_status_payload(response, args.workflow_id), args.json)
        return 0
    if args.command == "decide":
        response = client.post(f"/workflows/{args.workflow_id}/decision", json={"decision": args.decision})
        if response.status_code != 202:
            return _fail(response)
        sys.stderr.write(f"decisão '{args.decision}' enviada\n")
        return 0
    if args.command == "cancel":
        response = client.post(f"/workflows/{args.workflow_id}/cancel")
        if response.status_code != 202:
            return _fail(response)
        sys.stderr.write("cancelado\n")
        return 0
    return 2


def main(
    argv: list[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    github_transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    body: dict[str, Any] | None = None
    if args.command == "init":
        return _init(args)
    if args.command == "triage":
        return _triage(args, github_transport)
    if args.command == "deliver":
        try:
            body = _delivery_body(args)
        except ValidationError as error:
            fields = ", ".join(".".join(str(part) for part in item["loc"]) for item in error.errors(include_input=False))
            parser.error(f"revise os campos da entrega: {fields}")
        except ValueError as error:
            parser.error(str(error))
        assert body is not None
        if args.dry_run:
            sys.stdout.write(json.dumps(body, ensure_ascii=False, indent=2) + "\n")
            return 0
        sys.stderr.write(f"Chave de idempotência: {body['work_order']['idempotency_key']}\n")
    elif args.command == "run":
        body = {"project_id": args.project, "request": args.request}
        if args.criterion:
            body["acceptance_criteria"] = args.criterion
        budget = {k: v for k, v in (("max_cost_usd", args.budget_usd), ("max_iterations", args.max_iterations)) if v is not None}
        if budget:
            body["budget"] = budget
    try:
        with _client(args, transport) as client:
            return _execute(args, client, body)
    except (httpx.RequestError, _InvalidAPIResponse) as error:
        message = "Resposta inválida da API." if isinstance(error, _InvalidAPIResponse) else "Falha de transporte ao acessar a API."
        sys.stderr.write(message + " Nenhum reenvio automático foi feito.\n")
        if args.command == "deliver":
            _uncertain_submission_hint()
        elif args.command == "status":
            _resume_hint(args.workflow_id)
        elif getattr(args, "workflow_id", None):
            sys.stderr.write(f"Workflow: {args.workflow_id}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
