# Super-Agent: de uma issue ou comentário a um PR

O Super-Agent recebe webhooks do GitHub, decide se o evento é um pedido de
engenharia e, quando é, abre um workflow que termina em pull request. Comentar
`@forgehand corrija o cálculo de desconto` numa issue passa a ser a forma de
pedir uma entrega. Desativado por padrão.

## Como um evento é tratado

```
webhook GitHub ─► assinatura HMAC ─► Fast Path (código, custo zero)
                                        │  bot? remetente/repositório fora da allowlist?
                                        │  thread já assinada? ─► continua o workflow existente
                                        │  sem @menção e modo off? ─► descarta
                                        ▼
                                   Slow Path (heurística local ou LLM tier FAST)
                                        │  é uma demanda acionável? resumo + critérios
                                        ▼
                         dispatched (workflow → PR) │ observed (aguarda aprovação) │ rejected
```

Eventos aceitos: `issues` (opened), `issue_comment` (created),
`pull_request_review` (submitted) e `pull_request_review_comment` (created).
Os demais respondem `ignored`.

- **Anti-loop:** remetentes do tipo bot, o próprio handle e logins terminados
  em `[bot]` são descartados antes de qualquer modelo.
- **Subscription Direct:** depois que um workflow assume uma thread, novos
  comentários nela vão direto para a continuação na mesma branch do PR, sem
  nova triagem. Se o workflow está aguardando o gate humano, um comentário que
  contenha somente `accept_partial`, `retry` ou `abort` (com `/forgehand` ou
  `@forgehand` opcional antes) responde à decisão. A palavra no meio de um texto
  não decide nada.
- **Idempotência:** o `X-GitHub-Delivery` identifica o evento; reentregas do
  GitHub devolvem o mesmo ticket e não criam outro workflow.

## Modos proativos

| `SUPERAGENT_PROACTIVE_MODE` | Sem `@menção` | Com `@menção` |
|---|---|---|
| `off` (padrão) | descartado | triado e despachado |
| `observe` | triado e registrado como `observed`; só roda após `POST /superagent/tickets/{id}/approve` | triado e despachado |
| `auto` | triado e despachado | triado e despachado |

Comece em `off`. `observe` serve para medir quantas demandas o Router
encontraria antes de dar autonomia; `auto` só faz sentido com allowlists
fechadas e orçamento por workflow definido.

## Configuração

```bash
SUPERAGENT_ENABLED=true
SUPERAGENT_DATABASE=./data/superagent.sqlite        # padrão :memory: perde tickets no restart
SUPERAGENT_PROACTIVE_MODE=off
SUPERAGENT_BOT_HANDLE=forgehand
SUPERAGENT_ALLOWED_SENDERS_JSON='["maria","joao"]'
SUPERAGENT_APPROVED_REPOSITORIES_JSON='["organizacao/repositorio"]'
SUPERAGENT_ROUTER_USE_LLM=false                     # true: triagem semântica no tier FAST
SUPERAGENT_ROUTER_CONFIDENCE_THRESHOLD=0.75
SUPERAGENT_AUTO_ACK_COMMENTS=true                   # comenta na thread ao iniciar o workflow
SUPERAGENT_DEFAULT_CLIENT_ID=dev-client             # dono dos workflows criados por webhook
GITHUB_WEBHOOK_SECRET=<segredo longo e aleatório>   # só no ambiente do processo
```

> **As allowlists vêm abertas (`["*"]`).** Num repositório público, qualquer
> pessoa que comente `@forgehand` iniciaria um workflow e gastaria orçamento.
> Antes de expor o endpoint, restrinja `SUPERAGENT_ALLOWED_SENDERS_JSON` e
> `SUPERAGENT_APPROVED_REPOSITORIES_JSON`.

Com `SUPERAGENT_ROUTER_USE_LLM=false`, toda mensagem com conteúdo suficiente é
tratada como acionável e recebe um critério de aceitação genérico. Para
entregas com critérios extraídos do texto, ligue o LLM do Router.

A entrega por PR usa as mesmas credenciais e pré-requisitos das demais:
`GITHUB_TOKEN` ou GitHub App, e, com `FACTORY_MODE_ENABLED=true`, um perfil de
build aprovado para o repositório. Veja [integrações](integrations.md),
[repositórios privados](private-repositories.md) e
[perfis de build](factory-build-profiles.md).

## Webhook no GitHub

Em *Settings → Webhooks → Add webhook* do repositório ou da organização:

| Campo | Valor |
|---|---|
| Payload URL | `https://<seu-host>/superagent/github/webhook` |
| Content type | `application/json` |
| Secret | o mesmo valor de `GITHUB_WEBHOOK_SECRET` |
| Events | Issues, Issue comments, Pull request reviews, Pull request review comments |

Com o segredo configurado, o endpoint valida `X-Hub-Signature-256` e recusa o
que não confere com 401, registrando o evento na auditoria. Sem segredo, ele
exige `X-API-Key` com papel `approver` — útil para testes locais, não para
receber webhooks do GitHub.

Teste local sem GitHub:

```bash
curl -X POST localhost:8000/superagent/github/webhook \
  -H 'X-API-Key: dev-key' -H 'X-GitHub-Event: issue_comment' \
  -H 'X-GitHub-Delivery: teste-1' -H 'Content-Type: application/json' \
  --data-binary @evento.json
```

## Acompanhar

| Endpoint | Papel | Uso |
|---|---|---|
| `GET /superagent/tickets` | viewer | decisões do Router, inclusive rejeições e o motivo; só dos projetos do cliente |
| `POST /superagent/tickets/{id}/approve` | approver | despacha um ticket `observed` de um projeto do cliente |
| `GET /superagent/subscriptions` | viewer | threads assumidas por workflows; só dos projetos do cliente |
| `GET /superagent/outbox` | viewer | comentários e webhooks pendentes de envio |
| `POST /superagent/outbox/flush` | operator | tenta enviar a outbox agora |
| `GET /superagent/stats` | viewer | contadores por decisão |

Cada ingress gera um evento de auditoria `superagent_webhook_ingress` com
remetente, tipo e motivo da decisão.

## Limites

- Somente GitHub.
- O Router decide **se** agir; a qualidade da entrega continua dependendo dos
  gates do workflow (validação objetiva, judge, CI e merge humano).
- O PR nunca é mesclado pelo Forgehand.
