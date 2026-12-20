# batch-reconcile

[English](README.md) · [Como contribuir](CONTRIBUTING.md) · Python 3.10 ou superior · MIT

**Confira quais pedidos voltaram antes de pagar por outro lote.**

A ferramenta compara os pedidos originais com os arquivos de resultados da
[OpenAI Batch](https://developers.openai.com/api/docs/guides/batch)
ou dos [Message Batches da Anthropic](https://platform.claude.com/docs/en/build-with-claude/batch-processing)
pelo `custom_id`. Funciona localmente, sem SDK, chave de API, conexão com os
provedores ou dependências externas em tempo de execução.

Um lote pode ter três pedidos e três resultados, mas ainda faltar uma resposta.
Um resultado HTTP 200 também pode conter um texto cortado. A conferência
identifica esses casos e evita incluir pedidos ambíguos na lista de nova tentativa.

## Confira os identificadores antes de montar os prompts

Se os identificadores vêm de nomes de documentos, um ponto em `doc.1` pode impedir
o envio de todo o lote à Anthropic. Confira antes de buscar os documentos.

```python
from batch_reconcile.check_ids import check_ids

relatorio = check_ids("anthropic", ["doc-1", "doc.2", "doc-1"])
assert relatorio["examples"] == [
    {"reason": "anthropic_format", "line": 2},
    {"reason": "duplicate", "line": 3, "first_line": 1},
]
```

Para usar um arquivo, coloque um objeto JSON por linha. Basta incluir `custom_id`.
Use `-` para ler JSONL pela entrada padrão. Para a Anthropic, passe um pedido por
linha antes de reuni-los na lista `requests` da API.

```sh
python -m batch_reconcile.check_ids anthropic examples/anthropic/requests.jsonl
```

Os dois modos exigem ao menos uma linha e identificadores únicos em texto UTF-8,
sem valores vazios ou compostos apenas por espaços em branco.
A [Anthropic](https://platform.claude.com/docs/en/api/messages/batches/create)
aceita de 1 a 64 caracteres entre letras ASCII, dígitos, sublinhado ou hífen
e até 100 mil pedidos. A [OpenAI](https://developers.openai.com/api/reference/resources/batches/methods/create)
aceita até 50 mil pedidos. A regra de caracteres da Anthropic só vale para ela.
O programa preserva cada identificador sem imprimi-lo.

O código 0 indica aprovação nos testes de identificação e quantidade. O código 1
informa as contagens e as primeiras 20 ocorrências. Uma linha pode ter vários
problemas. A leitura para na primeira linha excedente (`stopped_at_limit`).
Erros de arquivo ou JSON retornam 2. O comando não avalia o conteúdo dos pedidos,
o tamanho do arquivo, limites do modelo ou aceitação pelo provedor. A conferência
de resultados já salvos continua usando os identificadores originais, mesmo antigos.

## Teste com os exemplos

Na raiz do repositório, rode o comando abaixo. Se necessário, use `python3`
ou `py` no lugar de `python`. Os modelos são fictícios e os dados são sintéticos.

```sh
python -m batch_reconcile openai examples/openai/requests.jsonl examples/openai/output.jsonl examples/openai/errors.jsonl --manifest examples/openai/batch.json --details
```

O **código de saída 1 é esperado**. O relatório aponta as linhas a partir de 1.

| Pedido | Resultado | Situação | Próxima ação |
| --- | --- | --- | --- |
| 1 | Saída, linha 2 | success | Aproveitar |
| 2 | Erros, linha 1 | expired | Avaliar nova tentativa |
| 3 | Saída, linha 1 | truncated | Rever o limite de geração |

Para salvar apenas o pedido expirado, acrescente `--retry retry.jsonl` ao
comando em uma pasta privada. Use sempre um nome novo e confira o campo
`retry_written`. Quando nenhuma linha é exportada, um arquivo de uma
execução anterior pode continuar no mesmo caminho.

O exemplo da Anthropic termina com código 0. As duas respostas chegaram
em ordem inversa e foram identificadas corretamente.

```sh
python -m batch_reconcile anthropic examples/anthropic/requests.jsonl examples/anthropic/results.jsonl --manifest examples/anthropic/batch.json
```

Se preferir instalar a partir do código local em um ambiente virtual, rode
`python -m pip install .`. O comando `batch-reconcile` ficará disponível.
O pip poderá baixar o setuptools durante a instalação. Para uso offline,
execute diretamente na pasta do projeto.

## Limitar o arquivo de reenvio

```sh
python -m batch_reconcile openai examples/openai/requests.jsonl examples/openai/output.jsonl examples/openai/errors.jsonl --manifest examples/openai/batch.json --retry-limit 0
```

O exemplo retorna 1, um candidato, `retry_limit` em `retry_blockers` e nenhuma linha gravada. Escolha quantos pedidos expirados você está disposto a revisar. Se o total ultrapassar o limite, a exportação inteira fica bloqueada. Com `--retry-limit 10 --retry NOVO.jsonl` e 11 candidatos, nenhum arquivo novo é criado. Sem `--retry`, o comando apenas mostra a decisão. Na API use `retry_limit`. O padrão é sem limite. A contagem de pedidos não estima o preço.

## Conferir um lote real

```text
python -m batch_reconcile PROVEDOR PEDIDOS RESULTADOS [RESULTADOS ...] [--manifest LOTE.json] [--details] [--retry-limit N] [--retry NOVO.jsonl]
```

Separe os arquivos de **um único lote encerrado**. Inclua todos os resultados
e erros. Se dois lotes usarem os mesmos IDs, a ferramenta não consegue provar
a qual deles pertence cada arquivo. Evite alterações durante a leitura.

- Em `openai`, informe o JSONL original com `custom_id`, `method: POST`,
  URL iniciada por `/v1/` e objeto `body`. Passe a saída e o arquivo de erros
  separado, quando houver. É possível informar vários arquivos de resultados.
- Em `anthropic`, coloque cada objeto da lista original `requests` em uma linha
  JSONL, com `custom_id` e `params`. Use o JSONL de resultados baixado.
  A exportação mantém um pedido por linha. Para reenvio manual, reúna os
  objetos em uma nova lista `requests`.
- Use UTF-8 sem BOM. Cada linha deve ser um objeto JSON com identificador
  de texto que não esteja em branco. Maiúsculas, minúsculas e espaços fazem
  diferença. Linhas em branco, chaves JSON repetidas, constantes inválidas
  e formatos de pedidos incompatíveis interrompem a leitura. Um arquivo
  de resultados vazio representa zero respostas.
- `--manifest` recebe o objeto JSON com os metadados do lote. Para OpenAI,
  verifica `request_counts.total` e `completed`. Também exige correspondência
  exata de `failed` em lotes concluídos. Nos expirados ou cancelados, verifica
  se as falhas cabem no total restante. Se houver pedido expirado, o lote
  precisa constar como `expired`. Para Anthropic, verifica `processing_status: ended`
  e os cinco contadores. Respostas truncadas ou recusadas podem contar como
  concluídas na contabilidade do provedor.
- `--details` mostra as linhas dos casos que precisam de revisão.
  `file: 2` indica o segundo arquivo de resultados passado no comando.
  O relatório omite caminhos, IDs, textos, mensagens de erro do provedor
  e conteúdo gerado.

## Ler o relatório JSON

| Campo | Significado |
| --- | --- |
| `ok` | Cada pedido teve um sucesso reconhecido e não há divergências impeditivas |
| `outcomes` | Contagem por linha de pedido. Categorias ausentes valem zero |
| `duplicate_request_ids`, `duplicate_result_ids` | Quantidade de IDs distintos repetidos de cada lado |
| `unexpected_result_rows` | Linhas recebidas sem pedido correspondente |
| `manifest` | `not_provided`, `matched`, `mismatch`, `validation_failed` ou `not_terminal` |
| `retry_candidates`, `retry_written` | Expirações únicas antes da conferência global e linhas realmente salvas |
| `retry_blockers` | Motivos que impediram toda a exportação |

A repetição de pedidos tem prioridade sobre a repetição de resultados e
sobre a ausência de resposta. Cada linha de entrada repetida entra em
`duplicate_request`. Resultados extras ficam fora do total de pedidos.
Os contadores separados preservam as duplicidades dos dois lados.

| Código de saída | Significado |
| --- | --- |
| 0 | Lote conferido sem pendências, JSON na saída padrão |
| 1 | Conferência concluída com pendências, JSON na saída padrão. Pode haver arquivo exportado |
| 2 | Erro de uso, formato ou arquivo. Consulte a saída de erro |

### Limites da conferência

O programa identifica respostas truncadas (`truncated`), recusadas (`refused`),
filtradas (`filtered`), incompletas (`incomplete`), falhas (`failed`),
cancelamentos (`canceled`) e expirações (`expired`). Um código HTTP zero,
um formato desconhecido ou um motivo de parada não reconhecido podem gerar
`unverified`. A análise cobre escolhas do Chat Completions, saídas da
Responses API, listas não vazias de embeddings ou moderação e motivos de parada
das mensagens da Anthropic.

Uma chamada de ferramenta pode contar como resposta entregue. Verifique
separadamente o conteúdo, o JSON gerado, a execução das ferramentas e as
regras do seu negócio. O programa não tem acesso à cobrança.

### Critério para exportar

A lista aceita somente `response: null` com `error.code: batch_expired` na
OpenAI ou `result.type: expired` na Anthropic. Revise manualmente limites
de taxa, erros de servidor, cancelamentos e falhas de conexão. Uma resposta
ausente pode já ter gerado cobrança. Qualquer duplicidade, resultado inesperado,
ausente ou não verificado, ou divergência de metadados, **bloqueia toda a
exportação**. Sem candidatos, nenhum arquivo novo é criado.

A ferramenta mantém a ordem dos pedidos e os bytes originais, com finais
de linha em LF. A segunda leitura confere se o arquivo de entrada mudou.
O destino exige suporte a links físicos e nunca é sobrescrito.
Use uma pasta privada. O arquivo de nova tentativa e eventuais temporários
deixados após uma interrupção contêm os pedidos originais.

## Uso em Python

```python
from batch_reconcile import AuditError, reconcile

try:
    report = reconcile(
        "examples/openai/requests.jsonl",
        ["examples/openai/output.jsonl", "examples/openai/errors.jsonl"],
        provider="openai",
        details=True,
    )
except AuditError as exc:
    raise SystemExit(str(exc))

assert report["outcomes"] == {"expired": 1, "success": 1, "truncated": 1}
assert report["retry_written"] == 0
```

Os argumentos opcionais `manifest=` e `retry=` recebem caminhos.
A função retorna um dicionário compatível com JSON, mesmo quando há
pendências no lote. Erros de formato e de arquivo geram `AuditError`.

## Reproduzir as verificações

```sh
python -m unittest discover -v
python -m benchmarks.smoke
```

O segundo comando gera 50 mil pedidos sintéticos e resultados em ordem inversa
em uma pasta temporária. Confere as 394 linhas selecionadas e mostra o tempo
e as alocações rastreadas do Python. Reserve cerca de 80 MB temporários.
A leitura do JSONL ocorre linha a linha. A memória cresce com o tamanho dos IDs,
as referências de linhas, o maior registro e os detalhes solicitados.
Use apenas arquivos de origem confiável e tamanho conhecido.

Projeto independente. Consulte [como contribuir](CONTRIBUTING.md) para enviar exemplos seguros.
