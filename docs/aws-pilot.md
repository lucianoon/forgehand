# Forgehand na AWS: piloto corporativo

Este documento propõe uma implantação interna inicial de cinco desenvolvedores,
com expansão condicionada a evidências de carga e qualidade. Não é um ambiente
provisionado nem uma certificação de capacidade para 60 usuários.

## Backend Bedrock (fase 1)

O backend opt-in reutiliza o cliente Chat Completions do Forgehand e a
infraestrutura existente de budget, timeout, retry, circuit breaker,
validação Pydantic e observabilidade. Não altera o backend default, não
requer novo SDK e não utiliza OpenRouter como proxy. O endpoint oficial é
`https://bedrock-runtime.<região>.amazonaws.com/openai/v1/chat/completions`.
O modelo aprovado precisa suportar Chat Completions, tool calling e
structured output conforme sua ficha no Bedrock; isso deve ser verificado
com a configuração real antes de liberar o piloto.

Configure no arquivo protegido da instalação (fora do checkout):

- `LLM_PROVIDER_BACKEND=bedrock`;
- `BEDROCK_REGION`: região comercial autorizada (por exemplo, `us-east-1`);
- `AWS_BEARER_TOKEN_BEDROCK`: token temporário regional autorizado, injetado
  no ambiente da API e workers; nunca versionar, enviar ao agente ou
  publicar em logs;
- `TIER_BINDINGS_JSON`: mapa explícito de tiers (2 = STANDARD obrigatório),
  todos com `provider_name=bedrock` e o ID exato do modelo aprovado;
- `PRICING_JSON`: preços reais revisados por milhão de tokens de cada ID
  utilizado, incluindo entradas, saídas e caches quando aplicável;
- `JUDGE_TIER_BINDINGS_JSON`: opcional; se informado, cada modelo também é
  Bedrock e exige preço próprio. Sem ele, judge usa o binding padrão;
- `BEDROCK_SUPPORTS_JSON_SCHEMA=true` (default). Para modelo que suporta
  JSON object mas não JSON Schema estrito, use `false`. A validação local
  permanece obrigatória, inclusive para tool calls.

Não há modelo ou preço Bedrock implícito. Exemplo de formato (valores
fictícios, **não usar como tarifa ou ID real**):

```sh
TIER_BINDINGS_JSON='{"2":{"provider_name":"bedrock","model":"MODELO_APROVADO"}}'
PRICING_JSON='{"MODELO_APROVADO":{"input_per_mtok":1,"output_per_mtok":1}}'
```

Comece com um único modelo e orçamento pequeno, sem escalonamento implícito
para um modelo caro. A configuração falha se faltar região, binding ou preço;
não toma emprestadas credenciais OpenAI, Anthropic ou OpenRouter.
A medição local é uma estimativa, não um limite exato da fatura da AWS.

O piloto usa bearer token temporário, limitado à sessão IAM e com duração
máxima de 12 horas; não é adequado para serviço 24/7 sem renovação. Para
operação permanente, implementar autenticação SigV4 com IAM role da workload
ou renovação automática de token antes do vencimento, sem chaves IAM estáticas.
Não foi implementado nesta fase.

Referências AWS:
[Chat Completions](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions.html),
[API keys](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys.html),
[preços](https://aws.amazon.com/bedrock/pricing/).

## Implantação piloto, sem alterar a fábrica existente

- VPC privada, acesso via rede corporativa, TLS no endpoint da API e acesso
  administrativo por mecanismo aprovado (por exemplo, Systems Manager).
- Uma EC2 Linux dedicada com armazenamento EBS criptografado, Docker Engine
  e o Compose de equipe existente: API, PostgreSQL 16 e dois workers.
  Não usar Fargate para o executor atual: ele depende do daemon Docker local,
  dos diretórios absolutos de checkout e de travas POSIX.
- Tráfego de inferência somente para Bedrock na região aprovada; validar
  endpoint privado e políticas de rede aplicáveis. Sem internet nos sandboxes;
  dependências e imagens aprovadas previamente.
- Credenciais de SCM de escopo mínimo mantidas fora dos sandboxes; PR
  sempre sujeito a revisão e merge humano; não habilitar repositórios privados
  de uma empresa sem autorização.
- Auditoria e métricas exportadas para destino corporativo aprovado,
  sem registrar código, prompts ou segredos indevidamente.
- Backup para armazenamento externo criptografado; testar recuperação
  conforme o [runbook](production-runbook.md). Sem SLA prometido.

## Evolução para 60 desenvolvedores (não implementada nesta fase)

1. Adaptador SCM GitLab com identidade restrita, Merge Requests, webhooks
   autenticados, allowlist e revalidação de permissão.
2. Perfis de build versionados para Java/Maven/Gradle e React/Node;
   validação local antes de CI e SonarQube; preservar testes existentes.
3. SSO corporativo e escopo por projeto, quotas por pessoa/equipe,
   auditoria central e gestão de segredos.
4. Separar control plane (API e fila) de workers de build dedicados;
   introduzir PostgreSQL gerenciado (RDS), apenas após ensaio de
   compatibilidade, migração e recuperação. Não escalar o Compose entre
   hosts como se seus checkouts/locks fossem distribuídos.
5. Redesenhar o ciclo dos sandboxes para execução efêmera isolada por tarefa
   em EC2 dedicada ou serviço de execução aprovado; garantir lease,
   reconciliação, limites globais e restrição de rede.
6. Dimensionar trabalhadores e capacidade de inferência com testes de carga
   (2, 5, 10 e 15 workflows concorrentes como hipóteses, não SLO);
   reconciliar metering com a cobrança do Bedrock.

## Portões de aceite

- Testes mockados do contrato Bedrock, qualidade estática e CI da branch.
- Chamada canário autorizada com dados sintéticos, sem repositório corporativo.
- Fluxo completo com repositórios de teste, custeio e verificação independente.
- GitLab/Java antes de integrar a equipe que depende dessas tecnologias.
- Seguir os [portões do piloto](pilot-readiness.md), inclusive isolamento,
  recuperação, testes preservados e aprovação de pelo menos 16 de 20 ordens.
- Medir custo por entrega aceita, fila p95, duração p95, intervenção humana,
  consumo por projeto e usuário. Comparar com assinatura e API; não inferir
  custo de 60 desenvolvedores a partir de fixtures pequenas.

A produção de longa duração, integração GitLab, IaC, capacidade e segurança
enterprise permanecem pendentes. Não iniciar consumo real ou provisionamento
como parte da instalação apenas deste backend.
