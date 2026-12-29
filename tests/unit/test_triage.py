"""`forgehand triage`: nunca dizer "pronto" sem prova, e nunca escrever no GitHub."""

import base64
import io
import json
import tarfile
from dataclasses import replace

import httpx
import pytest

from app.cli import main
from app.infrastructure.scm import CheckRun, CheckRunsResult
from app.triage.github import cites
from app.triage.rules import (
    Evidence,
    Update,
    Verdict,
    current,
    parse_updates,
    triage,
)


def checks(**conclusions):
    runs = [CheckRun(name, "completed", c) for name, c in conclusions.items()]
    failed = any(r.passed is False for r in runs)
    return CheckRunsResult(
        state="none" if not runs else "failure" if failed else "success", checks=runs
    )


GREEN = checks(test="success")
RED = checks(test="failure")

READY = Evidence(
    number=1,
    title="Bump x from 1.0.0 to 1.1.0",
    url="https://github.com/acme/repo/pull/1",
    head_sha="a" * 40,
    base_ref="main",
    only_dependabot=True,
    draft=False,
    mergeable=True,
    mergeable_state="clean",
    behind_by=0,
    already_in_base=False,
    head=GREEN,
    base=GREEN,
    fork_point=GREEN,
    updates=(Update("x", "1.0.0", "1.1.0"),),
    updates_known=True,
)


def test_ready_when_every_condition_is_known():
    assert triage(READY).verdict is Verdict.READY


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"only_dependabot": False}, Verdict.NEEDS_YOU),
        ({"draft": True}, Verdict.NEEDS_YOU),
        ({"mergeable": None}, Verdict.NEEDS_YOU),
        ({"mergeable": False}, Verdict.REFRESH),
        ({"mergeable_state": "blocked"}, Verdict.NEEDS_YOU),
        ({"mergeable_state": ""}, Verdict.NEEDS_YOU),
        ({"behind_by": 1}, Verdict.REFRESH),
        ({"head": checks()}, Verdict.NEEDS_YOU),
        ({"head": checks(test="skipped")}, Verdict.NEEDS_YOU),
        ({"head": checks(test="cancelled")}, Verdict.REFRESH),
        ({"head": CheckRunsResult(state="pending")}, Verdict.WAITING),
        ({"head": RED}, Verdict.BROKEN_BY_PR),
        ({"head": checks(test="timed_out")}, Verdict.BROKEN_BY_PR),
        ({"updates_known": False}, Verdict.NEEDS_YOU),
        ({"updates": (Update("x", "1.0", "2.0"),)}, Verdict.NEEDS_YOU),
        ({"unexercised": ("requirements-gpu.txt",)}, Verdict.NEEDS_YOU),
        ({"already_in_base": True, "behind_by": 1}, Verdict.REDUNDANT),
    ],
)
def test_any_doubt_removes_ready(change, expected):
    assert triage(replace(READY, **change)).verdict is expected


@pytest.mark.parametrize(
    ("base", "fork", "behind", "expected"),
    [
        (RED, RED, 0, Verdict.BASE_BROKEN),
        (RED, GREEN, 2, Verdict.BASE_BROKEN),
        (GREEN, RED, 2, Verdict.REFRESH),  # a base já foi consertada
        (GREEN, GREEN, 2, Verdict.BROKEN_BY_PR),
        (GREEN, checks(), 2, Verdict.REFRESH),
        (checks(), checks(), 0, Verdict.NEEDS_YOU),
        (checks(test="cancelled"), checks(), 0, Verdict.NEEDS_YOU),
    ],
)
def test_failure_is_attributed_by_comparing_with_the_base(base, fork, behind, expected):
    item = replace(READY, head=RED, base=base, fork_point=fork, behind_by=behind)
    assert triage(item).verdict is expected


def test_failure_only_in_the_pr_is_not_hidden_by_a_broken_base():
    item = replace(
        READY,
        head=checks(lint="failure", test="failure"),
        base=checks(lint="failure", test="success"),
    )
    result = triage(item)
    assert result.verdict is Verdict.BROKEN_BY_PR
    assert "test" in result.reason and "lint" not in result.reason


@pytest.mark.parametrize("fork_docs", ["success", "skipped"])
def test_inherited_failure_does_not_hide_a_new_one(fork_docs):
    """`lint` já falhava na base antiga, mas `test` só falha com a atualização."""
    item = replace(
        READY,
        behind_by=1,
        head=checks(lint="failure", test="failure", docs="failure"),
        base=checks(lint="success", test="success", docs="success"),
        fork_point=checks(lint="failure", test="success", docs=fork_docs),
    )
    result = triage(item)
    assert result.verdict is Verdict.BROKEN_BY_PR
    assert "test" in result.reason and "lint" not in result.reason
    assert ("docs" in result.reason) is (fork_docs == "success")


def test_old_scheduled_failure_does_not_describe_the_base_today():
    """Caso real: scoreparity#20, com meses de agendamentos no mesmo commit."""
    history = CheckRunsResult(
        state="failure",
        checks=[
            CheckRun("analyze", "completed", "cancelled", run_id=30),
            CheckRun("analyze", "completed", "success", run_id=20),
            CheckRun("analyze", "completed", "failure", run_id=10),
        ],
    )
    item = replace(READY, head=checks(analyze="failure"), base=current(history))
    assert triage(item).verdict is Verdict.BROKEN_BY_PR


def test_repeated_name_in_the_pr_keeps_every_failure():
    head = CheckRunsResult(
        state="failure",
        checks=[
            CheckRun("test", "completed", "failure", run_id=1),
            CheckRun("test", "completed", "success", run_id=2),
        ],
    )
    assert triage(replace(READY, head=head)).verdict is Verdict.BROKEN_BY_PR


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("1.4.2", "1.5.0", False),
        ("v7.0.1", "v7.1.0", False),
        ("2.33.0.20260906", "2.33.0.20261006", False),
        ("0.4.4", "0.4.6", False),
        ("0.28.1", "0.29.0", True),
        ("4", "7", True),
        ("0", "0", True),
        ("abc123", "def456", True),
        # Hashes de commit com o mesmo começo numérico não são versões.
        ("8abcdef" + "0" * 33, "8fedcba" + "0" * 33, True),
        ("8abcdef", "8fedcba", True),
        ("1234567", "1234567", True),
        ("1.0.0rc1", "1.0.0", False),
    ],
)
def test_may_break(old, new, expected):
    assert Update("x", old, new).may_break is expected


def test_parse_updates_formats():
    single = "Bumps [actions/checkout](https://x) from 4 to 7.\n<details>"
    assert parse_updates("Bump actions/checkout from 4 to 7", single) == (
        (Update("actions/checkout", "4", "7"),),
        True,
    )
    listed = "Updates `ruff` from 0.17.3 to 0.17.8\r\nUpdates `mypy` from 2.4.1 to 2.5.0\r\n"
    updates, known = parse_updates("bump the g group with 2 updates", listed)
    assert known and [u.name for u in updates] == ["ruff", "mypy"]
    table = "| Package | From | To |\n| --- | --- | --- |\n| [pandas](https://x) | `3.0.6` | `3.1.0` |\n"
    assert parse_updates("bump the g group with 1 update", table)[1] is True


def test_incomplete_group_is_not_known():
    body = "Updates `ruff` from 0.17.3 to 0.17.8\n"
    assert parse_updates("bump the g group with 2 updates", body)[1] is False
    assert parse_updates("Bump x", "sem versões")[1] is False


@pytest.mark.parametrize(
    ("workflows", "path", "expected"),
    [
        ("run: uv sync --locked", "uv.lock", True),
        ("run: pip install .", "uv.lock", False),
        ("pip install -r requirements-dev.txt", "requirements-dev.txt", True),
        ("pip install -r requirements-dev.txt", "requirements-gpu.txt", False),
        ("pip install -r requirements-dev.txt", "dev.txt", False),
        ("run: npm ci", "examples/vitest/package-lock.json", False),
        (
            "working-directory: examples/vitest\nrun: npm ci",
            "examples/vitest/package-lock.json",
            True,
        ),
    ],
)
def test_cites(workflows, path, expected):
    assert cites(workflows, path) is expected


HEAD, BASE = "a" * 40, "b" * 40
SIGNED = {
    "author": {"login": "dependabot[bot]"},
    "commit": {"verification": {"verified": True}},
}


def github(requests, *, files=("uv.lock",), commit=SIGNED, broken=None):
    """GitHub mínimo com um PR do Dependabot e um de pessoa."""
    workflow = base64.b64encode(b"run: uv sync --locked").decode()
    pull = {
        "number": 7,
        "title": "Bump x from 1.0.0 to 1.1.0\x1b[2J",
        "body": "Bumps [x](https://x) from 1.0.0 to 1.1.0.",
        "html_url": "https://github.com/acme/repo/pull/7",
        "user": {"login": "dependabot[bot]"},
        "head": {"sha": HEAD},
        "base": {"ref": "main"},
        "mergeable": True,
        "mergeable_state": "clean",
    }
    run = {"id": 1, "name": "test", "status": "completed", "conclusion": "success"}
    routes = {
        "/pulls": [pull, {"number": 8, "user": {"login": "pessoa"}}],
        "/pulls/7": pull,
        "/pulls/7/commits": [commit],
        "/branches/main": {"commit": {"sha": BASE}},
        f"/compare/{BASE}...{HEAD}": {
            "behind_by": 0,
            "merge_base_commit": {"sha": BASE},
            "files": [
                {"filename": f, "status": "modified", "sha": "1"} for f in files
            ],
        },
        f"/commits/{HEAD}/check-runs": {"check_runs": [run], "total_count": 1},
        f"/commits/{BASE}/check-runs": {"check_runs": [run], "total_count": 1},
        f"/commits/{HEAD}/status": {"statuses": [], "total_count": 0},
        f"/commits/{BASE}/status": {"statuses": [], "total_count": 0},
        "/contents/.github/workflows": [{"name": "ci.yml", "sha": "w"}],
        "/git/blobs/w": {"content": workflow},
        "/actions/runs": {"workflow_runs": [{"path": ".github/workflows/ci.yml"}]},
    }

    def handler(request):
        requests.append(request)
        path = request.url.path.removeprefix("/repos/acme/repo")
        if path == broken or path not in routes:
            return httpx.Response(404, json={"message": "Not Found"})
        return httpx.Response(200, json=routes[path])

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    for name in ("GH_TOKEN", "GITHUB_APP_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "segredo-de-teste")


def run_json(capsys, transport):
    assert main(["triage", "acme/repo", "--json"], github_transport=transport) == 0
    out = capsys.readouterr().out
    assert "segredo-de-teste" not in out
    return json.loads(out)["pull_requests"]


def test_cli_reads_only_dependabot_and_never_writes(capsys):
    requests = []
    (item,) = run_json(capsys, github(requests))
    assert (item["number"], item["verdict"]) == (7, "ready")
    assert {r.method for r in requests} == {"GET"}
    assert {r.url.host for r in requests} == {"api.github.com"}


BREAKING = "### Breaking Changes\n\n* Remove `**extra`. PR [#1](https://x/1) by [@a](https://x)\n"


def explained(requests, *, releases=None, **options):
    """Um PR com salto de versão principal, notas e código para procurar usos."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        for path, text in {"app/main.py": "import os\nimport x.api\n"}.items():
            info = tarfile.TarInfo(f"acme-repo-aaa/{path}")
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text.encode()))
    inner = github(requests, **options).handler
    notes = [{"tag_name": "v2.0.0", "body": BREAKING, "html_url": "https://x/2"},
             {"tag_name": "v1.0.0", "body": "nada", "html_url": "https://x/1"}]

    def handler(request):
        path = request.url.path
        if path == "/repos/acme/x/releases":
            requests.append(request)
            return releases or httpx.Response(200, json=notes)
        if path == f"/repos/acme/repo/tarball/{HEAD}":
            requests.append(request)
            return httpx.Response(302, headers={"Location": "https://codeload.github.com/z"})
        if request.url.host == "codeload.github.com":
            requests.append(request)
            return httpx.Response(200, content=archive.getvalue())
        response = inner(request)
        if path == "/repos/acme/repo/pulls/7":
            pull = json.loads(response.content)
            pull["body"] = "Bumps [x](https://github.com/acme/x) from 1.0.0 to 2.0.0."
            pull["title"] = "Bump x from 1.0.0 to 2.0.0"
            return httpx.Response(200, json=pull)
        if path == "/repos/acme/repo/pulls":
            pulls = json.loads(response.content)
            pulls[0]["body"] = "Bumps [x](https://github.com/acme/x) from 1.0.0 to 2.0.0."
            pulls[0]["head"]["ref"] = "dependabot/uv/x-2.0.0"
            return httpx.Response(200, json=pulls)
        return response

    return httpx.MockTransport(handler)


def test_explains_what_changed_and_where_it_is_used(capsys):
    requests = []
    (item,) = run_json(capsys, explained(requests))
    assert item["verdict"] == "needs_you"
    (change,) = item["changes"]
    assert [e["text"] for e in change["excerpts"]] == ["Remove `**extra`."]
    assert change["used_in"] == ["app/main.py:2"]
    assert {r.method for r in requests} == {"GET"}
    # O token fica só na API: nunca segue o redirecionamento do download.
    outside = [r for r in requests if r.url.host != "api.github.com"]
    assert outside and all("authorization" not in r.headers for r in outside)


def test_failure_to_read_notes_is_declared_and_keeps_the_verdict(capsys):
    transport = explained([], releases=httpx.Response(403, json={}))
    (item,) = run_json(capsys, transport)
    assert item["verdict"] == "needs_you"
    assert "não consegui ler as notas" in item["changes"][0]["summary"]
    assert item["changes"][0]["used_in"] == ["app/main.py:2"]


def test_cli_text_drops_terminal_control_characters(capsys):
    assert main(["triage", "acme/repo"], github_transport=github([])) == 0
    out = capsys.readouterr().out
    assert "Pronto para aceitar (1)" in out and "\x1b" not in out


@pytest.mark.parametrize(
    "commit",
    [
        {**SIGNED, "author": {"login": "pessoa"}},
        {**SIGNED, "commit": {"verification": {"verified": False}}},
        {"author": None, "commit": {}},
    ],
)
def test_commit_not_signed_by_dependabot_needs_you(capsys, commit):
    (item,) = run_json(capsys, github([], commit=commit))
    assert item["verdict"] == "needs_you"


@pytest.mark.parametrize(
    ("path", "verdict"),
    [
        (".github/workflows/ci.yml", "ready"),
        (".github/workflows/release.yml", "needs_you"),
        ("requirements-gpu.txt", "needs_you"),
    ],
)
def test_green_ci_only_counts_for_what_it_runs(capsys, path, verdict):
    (item,) = run_json(capsys, github([], files=(path,)))
    assert item["verdict"] == verdict


def test_unreadable_evidence_needs_you_instead_of_ready(capsys):
    transport = github([], broken=f"/commits/{HEAD}/status")
    (item,) = run_json(capsys, transport)
    assert item["verdict"] == "needs_you"


def test_repository_not_found_fails(capsys):
    assert (
        main(["triage", "acme/repo"], github_transport=github([], broken="/pulls")) == 2
    )
    assert "404" in capsys.readouterr().err


def test_missing_token_explains_how_to_get_one(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_TOKEN")
    assert main(["triage", "acme/repo"], github_transport=github([])) == 2
    assert "GITHUB_TOKEN" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["repo", "a/b/c", "a/..", "../a", "a/b?x=1"])
def test_invalid_repository_never_reaches_the_network(value):
    with pytest.raises(SystemExit):
        main(["triage", value], github_transport=github([]))
