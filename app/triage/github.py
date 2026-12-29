"""Coleta a evidência da triagem no GitHub. Faz apenas requisições GET."""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

from app.infrastructure.scm import CheckRunsResult, GitHubSCMClient, SCMError
from app.triage.rules import (
    Evidence,
    Triage,
    Verdict,
    current,
    parse_updates,
    triage,
)

_DEPENDABOT = "dependabot[bot]"
_WORKFLOWS = ".github/workflows/"
_MAX_PAGES = 10
# Comandos que instalam a partir de cada arquivo sem citar o nome dele.
_INSTALLERS = {
    "uv.lock": r"\buv\s+(?:sync|run|pip|export)\b",
    "pyproject.toml": r"\buv\s+(?:sync|run)\b|\bpip\s+install\b[^\n]*\s['\"]?\.",
    "poetry.lock": r"\bpoetry\s+(?:install|sync)\b",
    "package.json": r"\b(?:npm|pnpm|yarn)\b",
    "package-lock.json": r"\bnpm\s+(?:ci|install|i)\b",
    "pnpm-lock.yaml": r"\bpnpm\b",
    "yarn.lock": r"\byarn\b",
}


class DependencyTriage:
    def __init__(
        self,
        client: GitHubSCMClient,
        repository: str,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._repo = f"/repos/{repository}"
        self._repository = repository
        self._sleep = sleep
        self._checks: dict[str, CheckRunsResult] = {}
        self._bases: dict[str, str] = {}
        self._ci_text: dict[str, str] = {}

    async def run(self) -> list[Triage]:
        pulls = [
            pull
            for pull in await self._pages(f"{self._repo}/pulls", {"state": "open"})
            if (pull.get("user") or {}).get("login") == _DEPENDABOT
        ]
        results = []
        for pull in sorted(pulls, key=lambda p: int(p["number"])):
            try:
                results.append(triage(await self._collect(int(pull["number"]))))
            except (SCMError, KeyError, TypeError, ValueError) as error:
                results.append(_unreadable(pull, error))
        return results

    async def _collect(self, number: int) -> Evidence:
        pull = await self._pull(number)
        head_sha, base_ref = str(pull["head"]["sha"]), str(pull["base"]["ref"])
        base_sha = await self._base_sha(base_ref)
        commits = await self._pages(f"{self._repo}/pulls/{number}/commits", {})
        compared = await self._get(f"{self._repo}/compare/{base_sha}...{head_sha}")
        files = compared["files"]
        behind_by = int(compared["behind_by"])
        updates, known = parse_updates(str(pull["title"]), str(pull["body"] or ""))
        return Evidence(
            number=number,
            title=str(pull["title"]),
            url=str(pull["html_url"]),
            head_sha=head_sha,
            base_ref=base_ref,
            only_dependabot=bool(commits) and all(map(_by_dependabot, commits)),
            draft=bool(pull.get("draft")),
            mergeable=pull.get("mergeable"),
            mergeable_state=str(pull.get("mergeable_state") or ""),
            behind_by=behind_by,
            already_in_base=behind_by > 0 and await self._same(files, base_sha),
            head=await self._client.fetch_checks(self._repository, head_sha),
            base=await self._checks_for(base_sha),
            fork_point=await self._checks_for(str(compared["merge_base_commit"]["sha"])),
            updates=updates,
            updates_known=known,
            unexercised=await self._unexercised(files, base_sha, head_sha),
        )

    async def _pull(self, number: int) -> dict[str, Any]:
        """O GitHub calcula `mergeable` sob demanda: nulo significa "pergunte de novo"."""
        pull: dict[str, Any] = {}
        for attempt in range(4):
            if attempt:
                await self._sleep(1.5)
            pull = await self._get(f"{self._repo}/pulls/{number}")
            if pull.get("mergeable") is not None:
                break
        return pull

    async def _base_sha(self, ref: str) -> str:
        if ref not in self._bases:
            branch = await self._get(f"{self._repo}/branches/{quote(ref, safe='')}")
            self._bases[ref] = str(branch["commit"]["sha"])
        return self._bases[ref]

    async def _checks_for(self, sha: str) -> CheckRunsResult:
        if sha not in self._checks:
            found = await self._client.fetch_checks(self._repository, sha)
            self._checks[sha] = current(found)
        return self._checks[sha]

    async def _same(self, files: list[dict[str, Any]], base_sha: str) -> bool:
        """Verdadeiro se a base já tem, byte a byte, os arquivos do PR."""
        for item in files:
            if item["status"] == "removed":
                return False
            path = quote(str(item["filename"]))
            try:
                current = await self._get(
                    f"{self._repo}/contents/{path}", {"ref": base_sha}
                )
            except SCMError:
                return False
            if current.get("sha") != item["sha"]:
                return False
        return True

    async def _unexercised(
        self, files: list[dict[str, Any]], base_sha: str, head_sha: str
    ) -> tuple[str, ...]:
        paths = [str(item["filename"]) for item in files]
        workflows = [p for p in paths if p.startswith(_WORKFLOWS)]
        ran: set[str] = set()
        if workflows:
            runs = await self._get(
                f"{self._repo}/actions/runs", {"head_sha": head_sha, "per_page": "100"}
            )
            ran = {str(run["path"]).split("@")[0] for run in runs["workflow_runs"]}
        others = [p for p in paths if p not in workflows]
        text = await self._workflow_text(base_sha) if others else ""
        return tuple(
            p for p in paths if (p not in ran if p in workflows else not cites(text, p))
        )

    async def _workflow_text(self, sha: str) -> str:
        if sha not in self._ci_text:
            texts = []
            try:
                listing = await self._client.read(
                    f"{self._repo}/contents/{_WORKFLOWS.rstrip('/')}", {"ref": sha}
                )
            except SCMError:
                listing = []
            for entry in listing if isinstance(listing, list) else []:
                if str(entry["name"]).endswith((".yml", ".yaml")):
                    blob = await self._get(f"{self._repo}/git/blobs/{entry['sha']}")
                    try:
                        raw = base64.b64decode(str(blob["content"]))
                    except binascii.Error as error:
                        raise SCMError("workflow ilegível") from error
                    texts.append(raw.decode("utf-8", "replace"))
            self._ci_text[sha] = _without_comments("\n".join(texts))
        return self._ci_text[sha]

    async def _get(
        self, path: str, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        payload = await self._client.read(path, params)
        if not isinstance(payload, dict):
            raise SCMError("Resposta SCM inesperada.")
        return payload

    async def _pages(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, _MAX_PAGES + 1):
            batch = await self._client.read(
                path, {**params, "per_page": "100", "page": str(page)}
            )
            if not isinstance(batch, list):
                raise SCMError("Resposta SCM inesperada (lista esperada).")
            items.extend(batch)
            if len(batch) < 100:
                return items
        raise SCMError("Lista do GitHub longa demais para uma triagem confiável.")


def cites(workflows: str, path: str) -> bool:
    """Heurística: algum workflow cita o arquivo ou o comando que o instala?
    Em subpasta, a pasta também precisa aparecer."""
    pure = PurePosixPath(path)
    folder = str(pure.parent)
    if folder != "." and folder not in workflows:
        return False
    if re.search(rf"(?<![\w.-]){re.escape(pure.name)}(?![\w-])", workflows):
        return True
    installer = _INSTALLERS.get(pure.name)
    return bool(installer and re.search(installer, workflows))


def _without_comments(text: str) -> str:
    return re.sub(r"(?m)(?:^|\s)#.*$", "", text)


def _by_dependabot(commit: dict[str, Any]) -> bool:
    author = (commit.get("author") or {}).get("login")
    verification = (commit.get("commit") or {}).get("verification") or {}
    return author == _DEPENDABOT and verification.get("verified") is True


def _unreadable(pull: dict[str, Any], error: Exception) -> Triage:
    return Triage(
        number=int(pull["number"]),
        title=str(pull.get("title", "")),
        url=str(pull.get("html_url", "")),
        head_sha="",
        verdict=Verdict.NEEDS_YOU,
        reason="não consegui ler toda a evidência no GitHub",
        next_step="tente de novo ou revise o PR",
        evidence=[f"{type(error).__name__}: {error}"[:200]],
    )
