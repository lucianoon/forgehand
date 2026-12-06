# Forgehand

*[English version](README.md)*

[![CI](https://github.com/lucianoon/forgehand/actions/workflows/ci.yml/badge.svg)](https://github.com/lucianoon/forgehand/actions/workflows/ci.yml)
[![Benchmark](https://github.com/lucianoon/forgehand/actions/workflows/benchmark.yml/badge.svg)](https://github.com/lucianoon/forgehand/actions/workflows/benchmark.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Licença: MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green.svg)](LICENSE)

Plataforma multiagente de entrega de software: orquestração LangGraph,
execução paralela, judge com veto objetivo (pytest/ruff/mypy), gate humano
em decisões críticas, circuit breakers de custo e tempo, execução durável
e observabilidade OTel.

## Em 30 segundos

- Suíte com centenas de testes unitários e de integração (`uv run pytest --collect-only -q`
  mostra a contagem atual); a CI roda tudo em Linux.
- CI com PostgreSQL 16 e Neo4j 5, incluindo restart, lease e heartbeat.
- `pytest`, `ruff` e `mypy` podem vetar uma entrega mesmo quando o judge LLM aprova.
- Tokens, custo, latência, falhas e tentativas são rastreados por workflow.
- O sistema roda localmente com provider simulado; integrações reais são opt-in.

## Experimente em 5 minutos

No repositório que você quer entregar (Python ou Node), sem clonar o Forgehand:

```bash
uvx --from git+https://github.com/lucianoon/forgehand forgehand init
```

O `init` não chama modelos nem a API: detecta o ecossistema e as ferramentas
(pytest, ruff, mypy) e grava `forgehand.toml` e `forgehand.profile.json`, um
rascunho de perfil de build com imagem fixada por digest para o operador revisar.
Depois, suba o servidor e faça o primeiro pedido seguindo o
[quickstart](docs/quickstart.md). A partir da primeira versão etiquetada, a imagem
fica em `ghcr.io/lucianoon/forgehand` e a wheel na página de releases.

## Onde o Forgehand se encaixa

| | Assistente de IDE | Agente autônomo em nuvem | Forgehand |
|---|---|---|---|
| Quem opera | o dev, em sessão | o fornecedor | o seu time, na sua infraestrutura |
| O que decide "pronto" | o dev | o agente e a CI | `pytest`/`ruff`/`mypy`/build com poder de veto, depois judge, CI e merge humano |
| Limite de gasto | plano do fornecedor | plano do fornecedor | orçamento por workflow e por tarefa, reservado antes de cada chamada |
| Onde o código roda | máquina do dev | nuvem do fornecedor | no modo fábrica, sandbox Docker sem rede nem credenciais, com comandos aprovados pelo operador |
| Evidência | histórico da conversa | PR | tentativa, comando, diff, custo e decisão auditáveis por SQL |

O Forgehand não tenta ser o agente mais autônomo. Ele serve a times que
precisam limitar, auditar e explicar o que um agente fez num repositório.
Hoje cobre GitHub, Python e Node; o modo fábrica exige Linux ou WSL.

## Evidências rápidas

| Capacidade | Implementação verificável |
|---|---|
| Paralelismo | Fan-out de tarefas independentes e merge determinístico por ID |
| Quality gate | Judge incremental combinado com `pytest`, `ruff` e `mypy` |
| Controle humano | Aprovação, retry, aceite parcial e abort em decisões críticas |
| Limites operacionais | Circuit breakers de tokens, custo, tempo e tentativas |
| Execução durável | Checkpoints em PostgreSQL e retomada após interrupção |
| Observabilidade | Spans OTel/Langfuse por job e chamada de LLM |
| Hooks de ferramentas | [Políticas pre/post/error](docs/tool-hooks.md), bloqueio e auditoria configuráveis |
| Acesso à web | URLs do pedido viram evidências citáveis `[W1]` e a ferramenta `fetch_url` deixa planner e executor buscarem páginas durante a tarefa; tudo pelo controlador, com guarda anti-SSRF, allowlist e hooks ([opt-in](docs/configuration.md#referências-web-na-solicitação)) |
| Avaliação contínua | `evals/` com LLM real, orçamento fechado e gates; relatório versionado em `evals/baseline/` ([como rodar](docs/configuration.md#avaliação-contínua)). **Estado atual: nenhuma rodada fechou o gate ainda** — as rodadas registradas reprovaram, com as causas documentadas em [`evals/baseline/README.md`](evals/baseline/README.md) |
| Issue → PR | O [Super-Agent](docs/superagent.md) recebe webhooks do GitHub, tria `@forgehand` em issues e reviews e abre o workflow de entrega; allowlists, anti-loop de bots e modo `observe` com aprovação (opt-in) |
| Interoperabilidade | servidores MCP como ferramentas dos agentes, CLI `forgehand`, SSE no dashboard e `forgehand.toml` ([quickstart](docs/quickstart.md)) |

## Resultado medido

Piloto técnico de 20/07/2026: 9 workflows reais, em 3 cenários e 3 rodadas,
executados com LLM via OpenRouter após as correções de regressão.

| KPI | Resultado | Gate |
|---|---:|---:|
| Conclusão | 88,9% (8/9) | >= 80% |
| First pass | 88,9% | >= 60% |
| Falha técnica | 0% | 0% |
| Custo médio | US$ 0,00291 | <= US$ 0,05 |
| Latência p95 | 41,59 s | <= 120 s |

**Gate final: aprovado.** Consulte a [metodologia, diagnóstico das falhas e
matriz completa](docs/pilot-report-2026-07-20.md). Os números são um piloto
interno reproduzível, não um benchmark público independente.

## Para equipes com repositório existente

O dashboard e o comando `forgehand deliver` enviam uma mudança ou issue à
fábrica, com critérios, orçamento, build e entrega por PR. A CLI oferece prévia
sem execução (`--dry-run`) e acompanhamento retomável (`forgehand wait ID`).
Veja o [fluxo pelo terminal](docs/developer-delivery-cli.md) e seus pré-requisitos.

Para operação persistente em um host Linux, use a [instalação para uma equipe](docs/team-installation.md):
API, PostgreSQL e dois workers com dados compartilhados. `forgehand doctor --json`
verifica a instalação e a compatibilidade dos workers sem chamar modelos. O
[procedimento de backup e restauração](docs/team-backup.md) preserva histórico,
idempotência e aprovações pendentes em um destino isolado.

## Mission control

### Estúdio de produto (experimental): ideia → demo

O foco do Forgehand é a entrega governada em repositórios existentes; o Studio
é uma frente experimental. O `/studio` transforma uma ideia em escopo editável e backlog. Após aprovação,
gera uma aplicação de cadastros no navegador, com criação, edição, exclusão, busca
e pacote ZIP com código. Histórico persistido em SQLite, acesso por cliente/projeto
e reserva estimada de custo. É uma primeira versão frontend, **não um sistema de
produção com backend ou banco compartilhado**. Desativado por padrão; veja
[como habilitar e usar](docs/product-studio.md).

Também é possível baixar uma [base full-stack independente](docs/fullstack-product-foundation.md)
com login, dados persistentes privados por usuário, PostgreSQL, migração e Docker.
Ela foi verificada em execução local, mas ainda exige regras de negócio e preparação
operacional antes de produção.

![Dashboard real do ForgeHand com runtime, orçamento e etapas do workflow](docs/assets/forgehand-dashboard.jpg)

A interface acima é servida pela própria aplicação e consulta `/readyz` e
`/metrics` para exibir a saúde real do runtime. Para reproduzir o estado local
sem bancos externos:

```bash
make demo
# ou, sem make (ex.: Windows):
uv sync --extra dev --locked
uv run uvicorn app.main:app --env-file .env.demo
```

O mission control e o executor operacional rodam em qualquer plataforma. O
**factory mode** (checkout isolado, sandbox Docker, lock POSIX por workflow)
exige Linux ou WSL e falha fechado com `PosixRequired` em outros hosts.

O perfil [`.env.demo`](.env.demo) força todos os backends para memória e
funciona mesmo com um `.env` de produção presente. Abra
`http://localhost:8000/dashboard` e use a chave local `dev-key`. Executar
um workflow exige também configurar um provider de LLM (comentado no fim do
`.env.demo`); apenas abrir e validar o mission control não consome tokens.

## Início rápido

```bash
cp .env.example .env
# preencha OPENROUTER_API_KEY e confirme LLM_PROVIDER_BACKEND=openrouter
docker compose up --build
```

Mission control em `http://localhost:8000/dashboard`: autentica com a API key,
inicia workflows, acompanha etapas, tarefas, tokens e custo, responde ao gate
humano e copia a entrega final sem depender de `curl`. O histórico recente por
projeto permite retomar uma execução anterior sem guardar IDs manualmente.

```bash
curl localhost:8000/health
curl localhost:8000/readyz
curl localhost:8000/metrics/prometheus
curl localhost:8000/audit/events -H 'X-API-Key: dev-key'
```

O corpo do `POST /workflows` deve ir em UTF-8. Em terminais Windows (Git Bash,
PowerShell) o texto com acentos digitado inline chega corrompido e a API
responde `There was an error parsing the body`; salve o JSON em arquivo e envie
com `curl --data-binary @req.json -H 'content-type: application/json; charset=utf-8'`.

Provedor de LLM (OpenAI direto, OpenRouter ou Anthropic), execução sem Docker, worker dedicado
com Postgres, memória persistente em Neo4j, tracing OTel/Langfuse, tuning de
fila e o executor operacional (aplicação de arquivos e validação objetiva por
capability): [docs/configuration.md](docs/configuration.md).

Para usar a chave OpenAI em `.env.local`, consulte [OpenAI direto](docs/openai.md).

Integrações e produto:

- [`docs/integrations.md`](docs/integrations.md) — GitHub/PR, sandbox, webhooks, benchmark e RBAC;
- [`docs/superagent.md`](docs/superagent.md) — de issue ou comentário a PR por webhook;
- [`docs/private-repositories.md`](docs/private-repositories.md) — checkout privado, credenciais e retomada;
- [`docs/security-model.md`](docs/security-model.md) — fronteiras, controles e riscos residuais;
- [`docs/go-to-market.md`](docs/go-to-market.md) — design partner, piloto, demo e métricas de ROI.
- [`docs/production-runbook.md`](docs/production-runbook.md) — deploy, alertas, incidente e rollback.
- [`CHANGELOG.md`](CHANGELOG.md) — histórico versionado e próximas mudanças.

## Usar

```bash
curl -X POST localhost:8000/workflows \
  -H 'X-API-Key: dev-key' \
  -H 'Content-Type: application/json' \
  -d '{
    "project_id": "forgehand-demo",
    "request": "Analise este projeto e entregue um resumo curto com 3 próximos passos técnicos prioritários."
  }'

curl localhost:8000/workflows/{workflow_id} \
  -H 'X-API-Key: dev-key'

# quando status = awaiting_decision:
curl -X POST localhost:8000/workflows/{workflow_id}/decision \
  -H 'X-API-Key: dev-key' \
  -H 'Content-Type: application/json' \
  -d '{"decision": "accept_partial"}'   # ou "retry" | "abort"

# cancela um workflow na fila ou em execução:
curl -X POST localhost:8000/workflows/{workflow_id}/cancel \
  -H 'X-API-Key: dev-key'
```

## Provedores de LLM

OpenRouter é o caminho recomendado:

```bash
export LLM_PROVIDER_BACKEND=openrouter
export OPENROUTER_API_KEY=sk-or-v1-...
export OPENROUTER_BASE_URL=https://openrouter.ai/api
```

Com `LLM_PROVIDER_BACKEND=openrouter`, o projeto usa o provider
OpenAI-compatible com binding padrão explícito para `openai/gpt-4o-mini`,
JSON Schema estrito, roteamento que exige parâmetros compatíveis e recuperação
de resposta. Respostas estruturadas inválidas são retentadas pelo provider antes
de a falha escalar para o workflow.

Anthropic continua disponível como alternativa:

```bash
export LLM_PROVIDER_BACKEND=anthropic
export ANTHROPIC_API_KEY=sk-ant-...
```

## Backends opcionais

**Memória de projeto persistente (Fase 4)** é opt-in — sem ela o backend é
memória em processo:

```bash
# no .env: MEMORY_BACKEND=neo4j e NEO4J_PASSWORD=<senha>
docker compose --profile neo4j up --build
```

**Worker dedicado com Postgres:**

```bash
export CHECKPOINTER_BACKEND=postgres
export WORKFLOW_QUEUE_BACKEND=postgres
export RUN_EMBEDDED_WORKFLOW_WORKERS=false
export LLM_PROVIDER_BACKEND=openrouter
uvicorn app.main:app --reload

# em outro terminal
export CHECKPOINTER_BACKEND=postgres
export WORKFLOW_QUEUE_BACKEND=postgres
python -m app.worker
```

**Tracing OTel/Langfuse (Fase 7)** também é opt-in. Uma única integração OTLP
cobre qualquer backend OTel — para Langfuse, basta apontar para o endpoint OTLP:

```bash
export TRACING_BACKEND=otlp
export OTEL_EXPORTER_OTLP_ENDPOINT=https://cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic <base64(pk-lf:sk-lf)>"
```

Cada chamada de LLM vira um span `gen_ai` (modelo, tier, tokens, custo,
latência, erro) aninhado no span do job; o `trace_id` é gravado em cada
`TaskAttempt` para correlação.

## Configuração

Ajuste de fila e worker:

```bash
export WORKFLOW_QUEUE_POLL_INTERVAL_SECONDS=0.25
export WORKFLOW_QUEUE_LEASE_SECONDS=30
export WORKFLOW_QUEUE_MAX_DELIVERY_ATTEMPTS=3
export AUDIT_LOG_MAX_EVENTS=500
export DEFAULT_TASK_MAX_TOKENS=100000
export DEFAULT_TASK_MAX_COST_USD=3.0
```

### Executor operacional (opt-in)

```bash
export EXECUTOR_WORKSPACE_ROOT=.
export EXECUTOR_APPLY_FILES_ENABLED=true
export EXECUTOR_MAX_AUTOCORRECT_ROUNDS=1
export PYTEST_VALIDATION_COMMAND="uv run pytest"
export RUFF_VALIDATION_COMMAND="uv run ruff check ."
export MYPY_VALIDATION_COMMAND="uv run mypy app"
export OBJECTIVE_VALIDATION_PIPELINES_JSON='{"backend":["ruff","mypy","pytest"],"frontend":["pytest"],"documentation":[]}'
export EXECUTOR_STRATEGIES_JSON='{"backend":{"apply_files":true,"run_objective_validation":true,"allow_autocorrect":true},"documentation":{"apply_files":true,"run_objective_validation":false,"allow_autocorrect":false},"review":{"apply_files":false,"run_objective_validation":false,"allow_autocorrect":false}}'
```

Quando habilitado, o executor:

- grava no workspace local os arquivos devolvidos pelo LLM (os caminhos são
  resolvidos e confinados a `EXECUTOR_WORKSPACE_ROOT`), e o judge recebe sinais
  objetivos de `pytest`, `ruff` e `mypy` sempre que esses comandos estiverem
  configurados;
- roda esses mesmos comandos logo após aplicar os arquivos e anexa o feedback do
  terminal ao resultado da tarefa. Nas retentativas o executor recebe o feedback
  operacional da tentativa anterior no próprio prompt, então a correção é guiada
  por um erro real do ambiente;
- registra `file_diffs` e `operation_history` no resultado da tarefa e persiste
  um `operational_summary` em cada `TaskAttempt` — dá para inspecionar o que
  mudou em cada tentativa sem depender só do estado final da tarefa;
- preserva `command`, `exit_code`, `stdout` e `stderr` truncados de cada comando
  objetivo executado. Quando o workspace está dentro de um repositório Git,
  anexa também um snapshot de `git status` e `git diff` tirado depois de aplicar
  os artefatos;
- pode rodar um pequeno laço interno de autocorreção dentro da mesma tentativa do
  workflow: com `EXECUTOR_MAX_AUTOCORRECT_ROUNDS` maior que zero, as falhas
  objetivas das checagens pós-aplicação alimentam uma nova rodada do LLM com o
  feedback operacional da iteração anterior, limitada pelo valor configurado.

A configuração é por capability:

- `OBJECTIVE_VALIDATION_PIPELINES_JSON` define a ordem e o conjunto de checagens
  por capability. Runtime e judge compartilham o mesmo pipeline, o que evita
  rodar todos os validadores em toda tarefa e permite tratamento adequado para
  `backend`, `frontend`, `documentation` e outros perfis;
- `EXECUTOR_STRATEGIES_JSON` define a estratégia de execução por capability: se a
  tarefa grava arquivos no workspace, se roda validação objetiva e se pode usar
  autocorreção interna. Isso deixa `review`/`research` como tarefas puramente
  analíticas enquanto `backend`/`devops` percorrem o caminho operacional completo.

## Arquitetura

```
POST /workflows
      │
  enqueue em fila compartilhada (queued)
      │
worker dedicado → load_context → create_plan → [route_to_execution]
                                    │ Send × N (paralelo, só ready_tasks)
                              execute_task (timeout do executor + budget,
                                    │        judge incremental no branch)
                                    │ join
                            evaluate_results (consolidação + judge_router)
                          ┌─────────┼──────────┐
                       replan   synthesize  human_gate (interrupt)
                          │         │       accept_partial | retry | abort
                          └────►────┴──────────┘
                              persist_memory → END
```

Camadas:

- `app/graph/` — estado (fonte única de verdade em `plan`, reducers para
  fan-out seguro), nós e montagem do grafo. Ondas normais de dependências
  não consomem iterações de replan;
- `app/agents/` — planner, executores por capability, judge e advisor.
  Falam apenas com o `ProviderRouter`;
- `app/providers/` — porta única para LLMs: retry, circuit breaker, custo
  por tabela injetada, saída estruturada validada. Anthropic + qualquer
  endpoint OpenAI-compatible (locais inclusos);
- `app/api/` — FastAPI sobre o checkpointer; workflows e interrupts
  sobrevivem a restart com `CHECKPOINTER_BACKEND=postgres`. Em produção a API
  só enfileira jobs; o processamento roda em `app.worker` ou no serviço
  `worker` do Compose.

## Regras arquiteturais com enforcement

Perfis Python da fábrica podem declarar [políticas de arquitetura executáveis](docs/architecture-policies.md):
limites de imports com diagnóstico por arquivo/linha, correção orientada por evidências
e veto de publicação. A política é aprovada pelo operador, não pelo agente gerador.

| Regra | Mecanismo |
|---|---|
| Agente não chama fornecedor | `ProviderRouter` é a única porta; agente pede tier, não modelo |
| Saída estruturada | `response_schema` + validação Pydantic no provider |
| Critério de aceitação obrigatório | `min_length=1` no schema do planner + validator do `AgentTask` |
| Timeout | `asyncio.wait_for(task.timeout_seconds)` no worker, envolvendo a chamada ao executor (agente + ferramentas). A validação de build no sandbox tem timeouts próprios por fase do perfil e o judge roda depois, fora desse relógio; `max_wall_clock_seconds` limita o workflow inteiro, checado entre etapas (não interrompe uma etapa em andamento) |
| Paralelismo | `AgentProfile.max_parallel_tasks` limita o fan-out por agente |
| Idempotência | `idempotency_key()` determinística por (projeto, tarefa, tentativa) |
| Judge não é só LLM | validator do `EvaluationResult` rejeita aprovação com sinal objetivo falhando; critérios tipados (arquivo criado, só criações, conteúdo, testes/lint/tipos, citations) são decididos por código e o LLM só vê os subjetivos |
| Judge não se auto-aprova | papel `judge` com bindings próprios no router; a avaliação registra `judge_models` e `independent_judge`; em `escalate` o router troca de modelo, e tarefas críticas exigem quórum unânime |
| Modelo caro só por escalonamento | tiers no registry; `escalate()` sobe um degrau, fallback degrada para baixo |
| Rastreabilidade | `TaskAttempt` por tentativa + checkpoints consultáveis via SQL |
| Exploração limitada | agentes leem o workspace só por ferramentas confinadas ao root; teto de chamadas e de tokens no `ToolLoop`, `run_check` só por nome do allowlist |
| CI é veto | com `delivery`, o workflow só termina verde: CI vermelho reabre as tarefas que publicaram, com as falhas como `required_changes`, dentro de `max_iterations` |

## Testes

```bash
uv run pytest tests/unit tests/integration
```

A suíte completa assume Linux: os testes da factory (locks, grupos de processo,
`O_NOFOLLOW`) são pulados fora do POSIX, e parte deles precisa do executável
`docker` no PATH. No Windows, use WSL com o clone num sistema de arquivos nativo.

Os testes de restart com PostgreSQL e de memória com Neo4j são opt-in para
que a suíte padrão seja portável. Com os bancos locais disponíveis:

```bash
RUN_POSTGRES_TESTS=1 uv run pytest tests/integration/test_postgres_restart.py
RUN_NEO4J_TESTS=1 NEO4J_PASSWORD=<senha> uv run pytest tests/integration/test_neo4j_memory.py
```

Esse módulo também valida renovação de lease e ownership da entrega. Enquanto
um workflow está em execução, o worker atualiza `locked_at` periodicamente;
confirmações e falhas só são aceitas quando `locked_by` ainda pertence ao
worker que recebeu o job. Workers externos também registram heartbeat no
PostgreSQL; `/readyz` deixa de responder 200 quando nenhum worker registrado
está ativo. A CI sobe PostgreSQL 16 e Neo4j 5 e executa esses cenários.

O consumo agregado inclui planner, executores, judge e advisor. Antes de cada
tentativa de chamada, o provider reserva uma estimativa conservadora da entrada
completa e do máximo de saída; a chamada só começa se couber no saldo do
workflow e da tarefa. Branches paralelos dividem esse saldo. A estimativa pode
interromper o trabalho antes do teto de tokens medidos; não é garantia de
faturamento do fornecedor. Uso sem confirmação após erro ou timeout fica em
`unconfirmed_tokens` / `unconfirmed_cost_usd`, separado do consumo medido e
descontado do saldo. Uma decisão humana `retry` concede headroom e fica
registrada no checkpoint. Veja [limites e recuperação](docs/configuration.md#reserva-de-orçamento-por-chamada).

Os testes de integração exercitam o grafo completo com providers reais sobre
transporte HTTP mockado — o request de verdade é montado e o response de
verdade é parseado.

## Roadmap

O Studio também oferece [entregas incrementais de produto](docs/incremental-product-delivery.md):
plano persistente ligado a um repositório existente, contexto imutável por tentativa
e avanço condicionado a merge verificado, sempre com execução explicitamente aprovada.

Novas tentativas contam com [admissão atômica e recuperação aprovada](docs/delivery-recovery.md):
o mesmo envio não cria outro job de início; ordens, contexto e limites são preservados.
Recuperação após reinício exige PostgreSQL; não é garantia de efeitos externos exactly-once.

Perfis também podem exigir [aceitação independente de comportamento](docs/independent-acceptance.md):
casos CLI aprovados pelo operador, comparados no host e executados sem escrita no
repositório. Testes verdes ou aprovação do modelo não substituem os casos exigidos.

- [x] **Fase 1** — núcleo funcional vertical (com paralelismo e gate humano antecipados)
- [x] **Fase 2** — execução paralela (Send + reducers), timeouts, retries, budgets
- [x] **Fase 3** — advisor: consultado no replan quando os sinais objetivos do
  `AdvisorTrigger` disparam; injeta diagnóstico/orientação na próxima tentativa
  e é o único fluxo que escala tier (`tier_escalated`)
- [x] **Fase 4** — memória de projeto persistente em Neo4j
  (`(Project)-[:HAS_WORKFLOW]->(Workflow)-[:EXECUTED]->(Task)`); backend via
  `MEMORY_BACKEND=memory|neo4j`, histórico recente entra no contexto do planner
- [x] **Fase 5** — ferramentas reais no judge (pipeline objetiva com
  `pytest`/`ruff`/`mypy` — ver "Executor operacional" acima)
- [x] **Fase 6** — filas/workers (Postgres com lease/heartbeat), auth com RBAC,
  auditoria, métricas Prometheus
- [x] **Fase 7** — tracing OTel/Langfuse via OTLP: span `gen_ai` por chamada na
  porta única do `ProviderRouter`, span raiz por job no worker e `trace_id`
  gravado em cada `TaskAttempt`

## Licença

MIT
