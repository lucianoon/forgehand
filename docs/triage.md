# Triagem de PRs de dependência

`forgehand triage` diz quais PRs do Dependabot você pode aceitar e mostra o
motivo. Ele só lê o GitHub: não comenta, não faz merge, não usa IA e não precisa
do servidor Forgehand.

```bash
export GITHUB_TOKEN=$(gh auth token)
uvx --from git+https://github.com/lucianoon/forgehand forgehand triage owner/repo
```

O token só precisa de leitura. Para usar o resultado em outro programa,
acrescente `--json`.

## O que cada resposta significa

| Resposta | Quando aparece | O que fazer |
|---|---|---|
| **Pronto para aceitar** | Todas as condições abaixo foram confirmadas | Aceitar o commit indicado |
| **Precisa de você** | Falta prova, ou a versão pode quebrar | Revisar o PR |
| **Quebrado pela atualização** | O check passava na base e falha no PR | Corrigir ou recusar |
| **A branch base está quebrada** | A base falha nos mesmos checks | Consertar a base primeiro |
| **Precisa atualizar e rodar a CI de novo** | A base mudou, há conflito ou os checks foram cancelados | Comentar `@dependabot rebase` |
| **Aguardando a CI** | Ainda há checks rodando | Esperar |
| **Redundante** | A base já tem o mesmo conteúdo | Fechar o PR |

## Quando ele diz "pronto"

Todas estas condições precisam ser verdadeiras:

- todos os commits são assinados pelo Dependabot;
- os checks terminaram, nenhum falhou e ao menos um passou;
- a CI rodou sobre a base atual;
- o GitHub permite o merge, sem conflito nem bloqueio;
- nenhuma versão principal mudou. Em versões `0.x`, vale o segundo número;
- a CI dá sinal de usar cada arquivo alterado.

Se alguma informação não puder ser lida, a resposta é "precisa de você".

Aceite um PR por vez. Cada merge muda a base, e os outros precisam de nova triagem.

## O que mudou

Quando a versão pode quebrar e a decisão é sua, ou quando a atualização quebrou a
CI, a triagem mostra para cada dependência:

- **Notas:** quantas notas de versão ela leu no GitHub e o link para conferir;
- **Trechos:** até oito frases originais, no idioma original, tiradas das seções de
  quebra, remoção e descontinuação. Se houver mais, ela diz em quais versões;
- **No seu código:** os arquivos que importam a biblioteca ou, para uma ferramenta,
  os workflows e scripts que a citam.

Nada disso muda a resposta da triagem. O código do PR é baixado para a memória e
nunca é executado.

## Limites

- **"Pronto" não garante que nada vai quebrar.** Significa que a sua CI, sobre o
  código atual, não encontrou problema. Se os testes são fracos, a resposta também é.
- A checagem de uso dos arquivos é uma heurística: procura nos workflows o nome do
  arquivo ou o comando que o instala. Ela não sabe se um extra opcional é instalado.
- Instalações feitas por Makefile ou script podem cair em "precisa de você" sem motivo.
- A comparação com a base usa o nome do check, não a causa da falha.
- Os trechos são achados por palavras, não por entendimento. **Uma quebra descrita de
  outro jeito pode passar.** "Não achei menção" não quer dizer que não existe.
- Só as notas publicadas em *Releases* do GitHub são lidas. Se elas apontam para outro
  site, você recebe o link.
- Os usos são procurados em Python, JavaScript, TypeScript e GitHub Actions. A
  triagem mostra quem importa a biblioteca, não se o trecho que mudou é usado.
- Só funciona com GitHub e Dependabot. O Renovate ainda não é lido.
