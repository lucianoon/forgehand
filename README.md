# Forgehand

*[Versão em português](README.pt-BR.md)*

[![CI](https://github.com/lucianoon/forgehand/actions/workflows/ci.yml/badge.svg)](https://github.com/lucianoon/forgehand/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Coding agents can say "done" when the code is broken. Forgehand checks before it believes them.**

It turns a request into a pull request using several LLM agents, but tests, lint
and type checks can veto the result even when the LLM judge approves it. Every
run has a spending limit, a record of each attempt and a human merge.

## Results

| Measurement | Result | What it covers |
|---|---:|---|
| [Factory run, Sep 3, 2026](docs/factory-live-results-2026-09-03.md#repeatable-baseline-run--2026-09-03-2053-utc) | **4 of 5** pull requests verified | Five small tasks in two test repositories. The four verified ones passed CI and hidden checks on a fresh clone. US$0.053 for the whole run |
| [Technical pilot, Jul 20, 2026](docs/pilot-report-2026-07-20.md) | **8 of 9** workflows completed | Three scenarios, three rounds. US$0.003 per run on average, 41.6 s p95 |
| [Continuous evals](evals/baseline/README.md) | **Not passing yet** | No recorded run has passed the gate. Causes are documented |

These are small internal measurements, not an independent benchmark. The factory
run took several attempts to get there: an earlier one finished 2 of 5, and a
later recheck of the failing case failed again. The report keeps all of them.

## See the veto work, without an API key

```bash
git clone https://github.com/lucianoon/forgehand && cd forgehand
uv sync --extra dev --locked
uv run pytest tests/unit/test_typed_criteria.py -k objective_failure_vetoes -v
```

In this test the LLM judge approves a task whose objective check fails, and
Forgehand rejects it. The [`EvaluationResult`](app/models/task.py) model applies
the same rule to `pytest`, `ruff` and `mypy`: an approval with a failing signal is
invalid data.

To open the dashboard, also without a key:

```bash
uv run uvicorn app.main:app --env-file .env.demo
```

Go to `http://localhost:8000/dashboard` and use the local key `dev-key`. To run
a real workflow, follow the [quickstart](docs/quickstart.en.md).

![Forgehand dashboard with runtime health, budget and workflow stages](docs/assets/forgehand-dashboard.jpg)

The interface is in Portuguese.

## Decide which dependency PRs to accept

```bash
export GITHUB_TOKEN=$(gh auth token)
uvx --from git+https://github.com/lucianoon/forgehand forgehand triage owner/repo
```

`triage` reads the open Dependabot pull requests and sorts them: ready to accept,
broken by the update, blocked by a broken base branch, or in need of your review.
For versions that may break, it quotes the release notes and lists the files that use
the library. It shows the evidence for each one, uses no LLM and never writes to GitHub. The
output and the [guide](docs/triage.md) are in Portuguese.

## How it works

```mermaid
flowchart TD
    A[Request] --> B[Planner]
    B --> C[Executors in parallel]
    C --> D{Tests, lint, types}
    D -->|fail| R[Retry or replan]
    D -->|pass| E{LLM judge}
    E -->|reject| R
    R --> C
    R -->|limit reached| H[Human decision]
    E -->|approve| F[Pull request and CI]
    F --> G[Human merge]
```

The pull request steps belong to factory mode. Without it, the workflow ends with
a text deliverable or files in a local workspace.

| Decision | How it is enforced |
|---|---|
| The LLM is not the only judge | Approval is rejected while any objective check fails |
| Spending is bounded | Each call reserves budget per workflow and per task before it starts |
| Work survives a restart | Checkpoints and queue in PostgreSQL, with worker lease and heartbeat |
| Agents do not touch your credentials | In factory mode, code runs in a Docker sandbox with no network or credentials |
| Every attempt can be explained | Commands, diffs, cost and decisions are recorded and queryable over SQL |

Built with Python, LangGraph, FastAPI, PostgreSQL and OpenTelemetry. The
[technical reference](docs/reference.md) has the architecture and the full list
of rules.

## Where it fits

Forgehand is for teams that need to limit, audit and explain what an agent did in
a repository. It does not try to be the most autonomous agent.

| | IDE assistant | Autonomous cloud agent | Forgehand |
|---|---|---|---|
| Who operates it | the developer, in a session | the vendor | your team, on your infrastructure |
| What decides "done" | the developer | the agent and CI | objective checks, then judge, CI and a human merge |
| Spending limit | vendor plan | vendor plan | per workflow and per task |

**Current limits:** GitHub, Python and Node only. Factory mode requires Linux or
WSL and is off by default.

## Use it in your repository

```bash
uvx --from git+https://github.com/lucianoon/forgehand forgehand init
```

`init` calls no model. It detects your tooling and writes `forgehand.toml` and a
draft build profile for you to review.

## Documentation

| I want to | Read |
|---|---|
| Run my first workflow | [Quickstart](docs/quickstart.en.md) |
| Understand the architecture and the API | [Technical reference](docs/reference.md) |
| Deliver a change as a pull request from the terminal | [Delivery CLI](docs/developer-delivery-cli.md) |
| Go from an issue to a pull request | [Super-Agent](docs/superagent.md) |
| Install it for a team | [Team installation](docs/team-installation.md) |
| Review the security boundaries | [Security model](docs/security-model.md) |
| Operate it in production | [Runbook](docs/production-runbook.md) |

Some of these guides are in Portuguese. Version history is in the
[changelog](CHANGELOG.md).

## License

MIT
