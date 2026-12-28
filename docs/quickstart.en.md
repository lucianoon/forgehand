# From zero to your first workflow in 20 minutes

*[Versão em português](quickstart.md)*

No Docker and no database. Works on Windows, macOS and Linux. You need
[uv](https://docs.astral.sh/uv/) and an API key from an LLM provider.

## 1. Install (2 min)

```bash
git clone https://github.com/lucianoon/forgehand && cd forgehand
uv sync --extra dev --locked
```

## 2. Configure (3 min)

Create a `forgehand.toml` at the root of the clone. You can also export the same
keys as environment variables, which take precedence over the file:

```toml
llm_provider_backend = "anthropic"          # or "openrouter" / "openai"
executor_workspace_root = "./data/demo-workspace"
repository_root = "./data/demo-workspace"
executor_apply_files_enabled = true
pytest_validation_command = "python -m pytest -q"
ruff_validation_command = "ruff check ."
agent_tools_allow_commands = true
web_references_enabled = true
```

Export the provider key in the process environment, never in the file:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
```

## 3. Start the server (1 min)

```bash
uv run uvicorn app.main:app --env-file .env.demo
```

Open `http://localhost:8000/dashboard` and use the key `dev-key`. `.env.demo`
keeps every backend in memory, so all state is lost when the process stops.

## 4. Run your first workflow (5 min, uses credits)

In another terminal, from the same folder:

```bash
uv run forgehand run --project demo \
  --request "Create the Python package sandbox_calc with add, subtract, multiply and divide, pytest tests and a minimal pyproject; run pytest and ruff before delivering." \
  --criterion "core.py created with the four functions" \
  --criterion "the tests pass" \
  --budget-usd 0.5
```

The CLI reports progress on `stderr` and prints the deliverable on `stdout`. The
dashboard shows the same run with its tasks, criteria, cost and the commands the
executor ran.

## 5. Answer the human gate or cancel (2 min)

When the status is `awaiting_decision`:

```bash
uv run forgehand decide <workflow_id> retry        # or accept_partial | abort
uv run forgehand cancel <workflow_id>
```

## 6. Measure (5 min, optional, uses credits)

```bash
uv run python -m app.evaluation.evals --budget-usd 1.0
```

This runs the cases in `evals/cases.json` in sequence and stops if the budget
runs out. It writes `reports/evals-latest.md` with completion, first pass, cost
and latency against the limits in `evals/gates.json`. The published baseline is
in [`evals/baseline/`](../evals/baseline/README.md).

## Use your own repository

`forgehand init` detects the ecosystem, pytest, ruff and mypy, and writes a
`forgehand.toml` with a draft build profile. It runs without calling a model and
does not overwrite files unless you pass `--force`. With `--print` it only shows
the result:

```bash
cd /path/to/your/repository
uvx --from git+https://github.com/lucianoon/forgehand forgehand init
```

## Next steps

The guides below are in Portuguese, except the technical reference.

- Architecture, API and providers: [technical reference](reference.md).
- From an issue or an `@forgehand` comment to a pull request: [Super-Agent](superagent.md).
- Changes to existing repositories from the terminal: [delivery CLI](developer-delivery-cli.md).
- Delivery up to a green pull request on GitHub: [integrations](integrations.md).
- Factory mode, with an isolated checkout and a Docker sandbox (Linux or WSL): [factory delivery](factory-delivery.md).
- Every variable: [configuration](configuration.md).
