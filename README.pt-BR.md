# Forgehand

*[English version](README.md)*

[![CI](https://github.com/lucianoon/forgehand/actions/workflows/ci.yml/badge.svg)](https://github.com/lucianoon/forgehand/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Licença: MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green.svg)](LICENSE)

**Agentes de programação podem dizer "pronto" com o código quebrado. O Forgehand confere antes de acreditar.**

Ele transforma um pedido em pull request usando vários agentes LLM, mas testes,
lint e tipos podem vetar o resultado mesmo quando o judge LLM aprova. Toda
execução tem limite de gasto, registro de cada tentativa e merge humano.

## Resultados

| Medição | Resultado | O que cobre |
|---|---:|---|
| [Rodada da fábrica, 03/09/2026](docs/factory-live-results-2026-09-03.md#repeatable-baseline-run--2026-09-03-2053-utc) | **4 de 5** pull requests verificados | Cinco tarefas pequenas em dois repositórios de teste. Os quatro verificados passaram na CI e em checagens ocultas num clone novo. US$ 0,053 na rodada inteira |
| [Piloto técnico, 20/07/2026](docs/pilot-report-2026-07-20.md) | **8 de 9** workflows concluídos | Três cenários, três rodadas. US$ 0,003 por execução em média, p95 de 41,6 s |
| [Avaliação contínua](evals/baseline/README.md) | **Ainda não passa** | Nenhuma rodada registrada fechou o gate. As causas estão documentadas |

São medições internas e pequenas, não um benchmark independente. A rodada da
fábrica precisou de várias tentativas: uma anterior terminou em 2 de 5, e uma
nova checagem do caso reprovado falhou de novo. O relatório guarda todas.

## Veja o veto funcionar, sem chave de API

```bash
git clone https://github.com/lucianoon/forgehand && cd forgehand
uv sync --extra dev --locked
uv run pytest tests/unit/test_typed_criteria.py -k objective_failure_vetoes -v
```

Nesse teste o judge LLM aprova uma tarefa cuja checagem objetiva falha, e o
Forgehand a rejeita. O modelo [`EvaluationResult`](app/models/task.py) aplica a
mesma regra a `pytest`, `ruff` e `mypy`: uma aprovação com sinal reprovado é um
dado inválido.

Para abrir o dashboard, também sem chave:

```bash
uv run uvicorn app.main:app --env-file .env.demo
```

Acesse `http://localhost:8000/dashboard` com a chave local `dev-key`. Para rodar
um workflow de verdade, siga o [quickstart](docs/quickstart.md).

![Dashboard do Forgehand com saúde do runtime, orçamento e etapas do workflow](docs/assets/forgehand-dashboard.jpg)

## Decida quais PRs de dependência aceitar

```bash
export GITHUB_TOKEN=$(gh auth token)
uvx --from git+https://github.com/lucianoon/forgehand forgehand triage owner/repo
```

O `triage` lê os PRs abertos do Dependabot e os separa: pronto para aceitar,
quebrado pela atualização, travado por uma base quebrada ou à espera da sua
revisão. Nas versões que podem quebrar, cita as notas originais e lista os arquivos
que usam a biblioteca. Ele mostra a prova de cada um, não usa LLM e nunca escreve no GitHub.
Veja o [guia](docs/triage.md).

## Como funciona

```mermaid
flowchart TD
    A[Pedido] --> B[Planner]
    B --> C[Executores em paralelo]
    C --> D{Testes, lint, tipos}
    D -->|falha| R[Nova tentativa ou replan]
    D -->|passa| E{Judge LLM}
    E -->|rejeita| R
    R --> C
    R -->|limite atingido| H[Decisão humana]
    E -->|aprova| F[Pull request e CI]
    F --> G[Merge humano]
```

As etapas de pull request são do modo fábrica. Sem ele, o workflow termina com uma
entrega em texto ou com arquivos num workspace local.

| Decisão | Como é garantida |
|---|---|
| O LLM não é o único juiz | A aprovação é rejeitada enquanto qualquer checagem objetiva falhar |
| O gasto tem limite | Cada chamada reserva orçamento por workflow e por tarefa antes de começar |
| O trabalho sobrevive a um restart | Checkpoints e fila no PostgreSQL, com lease e heartbeat dos workers |
| Agentes não tocam nas suas credenciais | No modo fábrica, o código roda em sandbox Docker sem rede nem credenciais |
| Toda tentativa pode ser explicada | Comandos, diffs, custo e decisões ficam registrados e consultáveis por SQL |

Feito com Python, LangGraph, FastAPI, PostgreSQL e OpenTelemetry. A
[referência técnica](docs/referencia.md) traz a arquitetura e a lista completa de
regras.

## Onde se encaixa

O Forgehand serve a times que precisam limitar, auditar e explicar o que um
agente fez num repositório. Ele não tenta ser o agente mais autônomo.

| | Assistente de IDE | Agente autônomo em nuvem | Forgehand |
|---|---|---|---|
| Quem opera | o dev, em sessão | o fornecedor | o seu time, na sua infraestrutura |
| O que decide "pronto" | o dev | o agente e a CI | checagens objetivas, depois judge, CI e merge humano |
| Limite de gasto | plano do fornecedor | plano do fornecedor | por workflow e por tarefa |

**Limites atuais:** só GitHub, Python e Node. O modo fábrica exige Linux ou WSL e
vem desligado por padrão.

## Use no seu repositório

```bash
uvx --from git+https://github.com/lucianoon/forgehand forgehand init
```

O `init` não chama nenhum modelo. Ele detecta suas ferramentas e grava
`forgehand.toml` e um rascunho de perfil de build para você revisar.

## Documentação

| Quero | Leia |
|---|---|
| Rodar meu primeiro workflow | [Quickstart](docs/quickstart.md) |
| Entender a arquitetura e a API | [Referência técnica](docs/referencia.md) |
| Ajustar variáveis e backends | [Configuração](docs/configuration.md) |
| Entregar uma mudança por pull request pelo terminal | [CLI de entrega](docs/developer-delivery-cli.md) |
| Ir de uma issue a um pull request | [Super-Agent](docs/superagent.md) |
| Instalar para uma equipe | [Instalação de equipe](docs/team-installation.md) |
| Revisar as fronteiras de segurança | [Modelo de segurança](docs/security-model.md) |
| Operar em produção | [Runbook](docs/production-runbook.md) |

O histórico de versões está no [changelog](CHANGELOG.md).

## Licença

MIT
