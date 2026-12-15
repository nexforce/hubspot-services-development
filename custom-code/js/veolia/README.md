# Veolia - Integracao Uplog

Scripts de custom code (Node.js) para a integracao do portal Veolia com a Uplog.

## Cliente

Conta HubSpot **43565069**, plano **STANDARD**, **sem sandbox**. Por isso, a
validacao da integracao acontece em homologacao da Uplog e no proprio portal de
producao.

Direcao unica **HubSpot -> Uplog**. O HubSpot envia, a Uplog cria. Nada volta
para o HubSpot: o resultado aparece apenas no historico do workflow.

O envio cria dois registros na Uplog, nesta ordem:

1. **Gerador**, a partir dos dados cadastrais do negocio.
2. **Contrato**, com o local de fatura, os locais de coleta e os residuos.

## Workflow

| Item | Valor |
| --- | --- |
| Workflow | 1952375726 ([DEV V2] Integracao UPLOG), objeto negocio |
| Gatilho | `gatilho_integracao_uplog` = "Sim", com reinscricao ligada |
| Workflow anterior | 1922904599 ([DEV] Integracao UPLOG), versao em uma action, desligado |

Os dois workflows usam o mesmo gatilho. Nunca ligue os dois ao mesmo tempo, senao o
gerador e o contrato sao enviados duas vezes.

## Arquivos

Uma action de custom code por arquivo, nesta ordem no workflow:

| Ordem | Arquivo | O que faz | Descricao sugerida da action |
| --- | --- | --- | --- |
| 1 | `buildUplogPayloads.js` | le o HubSpot e monta os payloads, sem chamar a Uplog | Uplog 1/3: monta os payloads do gerador e do contrato |
| 2 | `createUplogGenerator.js` | login na Uplog e envio do gerador | Uplog 2/3: faz login na Uplog e cria o gerador |
| 3 | `createUplogContract.js` | login na Uplog e envio do contrato | Uplog 3/3: cria o contrato na Uplog |

### Por que tres actions

- A falha parcial fica visivel no historico: action 2 verde e action 3 vermelha
  significa gerador criado sem contrato.
- Cada action tem o proprio limite de tempo do HubSpot, entao uma Uplog lenta no
  contrato nao derruba a leitura nem o gerador.
- Mudanca no de/para mexe so na action 1; mudanca na API da Uplog, so na 2 e na 3.

### Codigo copiado entre arquivos

O HubSpot nao deixa uma action importar codigo de outra. Por isso
`createUplogGenerator.js` e `createUplogContract.js` tem copias iguais de:

- `loginToUplog`, `interpretUplogResponse`, `isAuthenticationFailure` e `postUplog`;
- `UPLOG_ENVIRONMENT`, `ENV_CONFIG` e `UNIT_BASE_URL`.

Toda mudanca num desses trechos precisa ser feita nos dois arquivos. As chaves de
`UNIT_BASE_URL` (`floripa`, `alagoas`) precisam bater com as de `UNIT_MAP` em
`buildUplogPayloads.js`.

## Como montar as actions no workflow

| Action | Secrets | Campos de entrada | Campos de saida (string) |
| --- | --- | --- | --- |
| 1 `buildUplogPayloads.js` | `HUBSPOT_TOKEN_PRODUCAO_VEOLIA` | nenhum | `uplog_unidade`, `uplog_payload_gerador`, `uplog_payload_contrato` |
| 2 `createUplogGenerator.js` | `UPLOG_HOMOLOGACAO_USERNAME`, `UPLOG_HOMOLOGACAO_PASSWORD`, `UPLOG_FLORIPA_BASE_URL_HOMOLOGACAO`, `UPLOG_ALAGOAS_BASE_URL_HOMOLOGACAO` | `uplog_unidade` e `uplog_payload_gerador`, da action 1 | `uplog_gerador_id` (opcional) |
| 3 `createUplogContract.js` | as mesmas da action 2 | `uplog_unidade` e `uplog_payload_contrato`, da action 1 | `uplog_contrato_id` (opcional) |

Os nomes dos campos de entrada precisam ser exatamente os da tabela: o codigo le
`event.inputFields.<nome>`. Os campos de saida precisam ser criados na action com
esses nomes e o tipo string, senao o HubSpot descarta o valor devolvido. Os ids do
gerador e do contrato tambem aparecem nos logs, por isso os campos de saida das
actions 2 e 3 sao opcionais.

Depois das actions 1 e 2, o workflow tem uma ramificacao pelo
`hs_execution_state` da action anterior: so o valor `SUCCESS` segue. O codigo da
action 3 nao confere se o gerador foi criado; essa garantia e da ramificacao, entao
a action 3 so pode estar ligada ao caminho de sucesso da action 2.

Em producao, as actions 2 e 3 trocam as secrets de homologacao pelas `_PROD_` e
`_PRODUCAO`, e a constante `UPLOG_ENVIRONMENT` passa para `"prod"` nos dois arquivos.

## Integracao

| Item | Valor |
| --- | --- |
| Login | `POST {baseUrl}/wp-json/jwt-auth/v1/token` com JSON `{ username, password }` no corpo (GET com query string devolve 404) |
| Autenticacao | `Authorization: Bearer <token>` nas chamadas de negocio |
| Gerador | `POST {baseUrl}/wp-json/api/v11/gerador` |
| Contrato | `POST {baseUrl}/wp-json/api/v11/contrato` |
| Sucesso | `response` truthy: `true` ou o id numerico do registro criado |
| Erro de cadastro | HTTP 401 com `code` proprio (ex.: `CI01`), `message` e `data.status`, sem `response` |
| Token recusado | HTTP 403 com `code` `jwt_auth_*` |
| Credenciais | login unico por ambiente (hom/prod), base URL por unidade, em secrets |

As actions 2 e 3 fazem cada uma o proprio login. O token nao passa de uma action
para outra porque um campo de saida fica visivel no historico do workflow.

A Uplog e mantida por terceiro. Mudanca de contrato (campo novo, renomeado ou
obrigatorio) depende deles.

### Exemplo de resposta

```json
{ "code": "CI01", "message": "Código do cadastro de CNPJ não encontrado.", "data": { "status": "401" } }
```

A Uplog usa HTTP 401 para erro de cadastro, nao para falha de login. O codigo separa
os dois casos pelo `code`: so `jwt_auth_*`, ou 401/403 sem `code`, conta como token
recusado e refaz o login.

#### Codigos de erro vistos em homologacao (2026-12-15)

| Codigo | Mensagem da Uplog | O que conferir |
| --- | --- | --- |
| `CI01` | Código do cadastro de CNPJ não encontrado | `codigo_da_unidade_da_veolia` do negocio (ver "Codigo da unidade") |
| `C02` | Código de cliente não encontrado | o gerador precisa existir antes, com o mesmo `codigo_cliente` |
| `GI02` | Código de cliente já cadastrado | ja existe gerador com esse `codigo_cliente` |
| `CI04` | CEP fora do padrão | CEP do local indicado na mensagem |
| `CI07` | Código de resíduo não encontrado | `codigo_do_residuo` do item de linha; `01.01.02` existe em Floripa e nao existe em Alagoas |
| `CI08` | Erro ao cadastrar contrato | visto com uma frequencia fora da lista da Uplog |

A Uplog aceita sem erro `status` desconhecido, e-mail invalido no local de fatura,
`codigoContrato` vazio ou repetido e contrato sem local de coleta.

No endpoint de contrato, o sucesso ja apareceu em homologacao com `response` como o
id numerico do registro criado e, nos testes de 2026-12-15, como o booleano `true`:

```json
{ "data": { "status": "200" }, "response": 20840 }
```

Por isso a checagem de sucesso e por valor truthy de `response`, e nao por igualdade
estrita com `true`. O status HTTP e o `data.status` nao entram nessa checagem
(decisao do operador).

### Roteamento por unidade

O roteamento usa o **value interno** da propriedade `unidade_de_atendimento` do
negocio, comparado com o mapa `UNIT_MAP` em `buildUplogPayloads.js`:

```
floripa: "PMA Sul"
alagoas: "Serquip"
```

Os values foram verificados na live do portal (a propriedade e uma enumeracao; a
comparacao e pelo value interno, nao pelo label). Se o value nao casar com nenhuma
unidade, a action 1 para com `UNIT_NOT_RESOLVED` e nada e enviado.

O `codigoCnpj` enviado ao contrato vem de `codigo_da_unidade_da_veolia`, conforme o
de/para. Apenas o roteamento usa `unidade_de_atendimento`.

### Codigo da unidade (`codigoCnpj`)

Apesar do nome, `codigoCnpj` nao recebe um CNPJ: recebe o campo `codigo` do cadastro
de CNPJ da Uplog. Com o CNPJ, vazio ou com o codigo da outra unidade, a Uplog responde
`CI01`. Os valores em homologacao, lidos de `GET {baseUrl}/wp-json/api/v11/lista-cadastro-cnpj`:

| Unidade | `codigo_da_unidade_da_veolia` |
| --- | --- |
| `floripa` | `39602` |
| `alagoas` | `01602` (com o zero na frente; `1602` e recusado) |

Confirmar os valores de producao na mesma consulta antes de ligar em producao.

## De/para implementado

Toda a montagem fica em `buildUplogPayloads.js`.

### Gerador

| Origem no HubSpot | Campo na Uplog | Observacao |
| --- | --- | --- |
| `cpf` (senao `cnpj`) | `cnpjCpf` | so digitos, via `onlyDigits`; se os dois estiverem vazios, erro `MISSING_DOCUMENT` |
| `veo_commercialname__c` | `razaoSocial` | |
| `nome_fantasia` | `nomeFantasia` | |
| `codigo_cliente` | `codigoCliente` | mesmo valor reaproveitado no contrato |
| `status` | `status` | |

### Contrato

| Origem no HubSpot | Campo na Uplog | Observacao |
| --- | --- | --- |
| `codigo_cliente` | `codigoCliente` | mesmo valor do gerador (decisao confirmada) |
| `codigo_da_unidade_da_veolia` | `codigoCnpj` | codigo do cadastro na Uplog, nao o CNPJ; ver "Codigo da unidade" |
| `hs_object_id` | `codigoContrato` | id do negocio; ver pendencias |
| contato `firstname` (senao `lastname`, senao `email`) | `nome` | contato do negocio |
| contato `email` | `email` | |
| contato `phone` | `telefone` | |
| `status` | `status` | |
| `observacao` | `observacao` | |

### Local de fatura

| Origem no HubSpot | Campo na Uplog | Observacao |
| --- | --- | --- |
| `endereco` | `codigoLocal` | |
| `titulo` | `titulo` | |
| `e_mail_de_contato` | `email` | |
| `billingpostalcode` | `cep` | CEP de cobranca do proprio negocio, nao da empresa; so digitos, via `onlyDigits` (`88000-000` vira `88000000`) |
| `logadouro` | `logradouro` | nomes diferentes de proposito: o payload usa `logradouro` |
| `numero` | `numero` | convertido para numero; vazio ou nao numerico vira `0` |
| `complemento` | `complemento` | |
| `distrito` | `distrito` | |
| `bairro` | `bairro` | |
| `cidade` | `cidade` | |
| `estado_regiao` | `uf` | convertido para 2 letras maiusculas quando vier por extenso |
| `observacao` | `observacao` | |

### Local de coleta (objeto `2-71880835`)

| Origem no HubSpot | Campo na Uplog | Observacao |
| --- | --- | --- |
| `hs_object_id` | `codigoLocal` | |
| `titulo` | `titulo` | |
| contato do negocio `email` | `email` | premissa: nesta fase reaproveita o contato do negocio |
| `cep` | `cep` | so digitos, via `onlyDigits` (`57000-100` vira `57000100`) |
| `distrito` | `distrito` | |
| `logadouro` | `logradouro` | |
| `numero` | `numero` | texto, como vem do HubSpot |
| `complemento` | `complemento` | |
| `bairro` | `bairro` | |
| `cidade` | `cidade` | |
| `estado_regiao` | `uf` | via `toUf` |
| `observacao` | `observacao` | |
| `status` | `status` | |

### Residuos (itens de linha do local de coleta)

Cada residuo e um item de linha (`line_items`) associado ao local de coleta
(`2-71880835`), pela associacao de typeId `84`. Um item de linha vira um elemento
de `residuos`.

| Origem no HubSpot (item de linha) | Campo na Uplog | Observacao |
| --- | --- | --- |
| `codigo_do_residuo` | `residuos[].codigoResiduo` | obrigatorio; item sem codigo faz a action 1 falhar |
| `frequencia_coleta` | `residuos[].frequencia` | convertida via `FREQUENCY_CODE_MAP`; valor fora do mapa faz a action 1 falhar |

#### Mapeamento de frequencia (`FREQUENCY_CODE_MAP`)

As chaves do mapa sao **exatamente** os internal values da propriedade
`frequencia_coleta` (`line_items`), com acento e caixa originais, comparadas por
igualdade exata (sem normalizacao):

| Internal value no HubSpot | Codigo Uplog | Significado |
| --- | --- | --- |
| `Conforme solicitação` | `1` | coleta somente por agendamento |
| `Diária` | `2` | coleta todos os dias |
| `Semanal` | `3,0` | semanal (padrao; dia da semana ainda nao detalhado) |
| `Mensal` | `4,0` | mensal (padrao; dia do mes ainda nao detalhado) |

O de/para preve tambem o codigo `5` (Sequencia), mas esse valor nao existe no enum
atual da propriedade. Os demais valores do HubSpot (`Quinzenal`, `Bimestral`,
`Trimestral`, `Semestral`, `Anual`, `Eventual`, `2 X ao Mes`, `Única`,
`2x na semana`, `3x na semana`, `Emergencial`) nao tem codigo na Uplog: um item de
linha com qualquer um deles faz a action 1 falhar com `INVALID_LINE_ITEMS`.

## Tratamento de erro

Qualquer codigo abaixo faz a action falhar (lanca excecao). O HubSpot registra a
execucao como falha, sem gravar campo de saida, e a ramificacao seguinte manda o
negocio para o caminho de falha.

A mensagem no painel de falha vem neste formato:

```
unidade=<floripa|alagoas|-> [gerador=false|contrato=false] [<codigo>] <mensagem>
```

### Action 1, `buildUplogPayloads.js`

Todas acontecem antes de qualquer envio para a Uplog.

| Codigo | Quando acontece |
| --- | --- |
| `MISSING_HUBSPOT_TOKEN` | secret `HUBSPOT_TOKEN_PRODUCAO_VEOLIA` ausente |
| `MISSING_DEAL_ID` | evento sem id de negocio |
| `HUBSPOT_READ_FAILED` | falha ao ler o negocio, contato, locais ou itens de linha |
| `UNIT_MAP_EMPTY` | `UNIT_MAP` no codigo esta vazio |
| `UNIT_NOT_RESOLVED` | `unidade_de_atendimento` vazia ou fora do `UNIT_MAP` |
| `MISSING_CONTACT` | negocio sem contato associado |
| `MISSING_COLLECTION_SITES` | negocio sem local de coleta associado |
| `MISSING_DOCUMENT` | negocio sem `cpf` e sem `cnpj` |
| `INVALID_LINE_ITEMS` | item de linha sem `codigo_do_residuo` ou com `frequencia_coleta` fora do mapa |
| `PAYLOAD_TOO_LARGE` | um payload passa de 65.000 caracteres, o limite do HubSpot para um campo de saida |

`INVALID_LINE_ITEMS` lista na mesma mensagem todos os itens com problema, de todos
os locais, com o id e o nome de cada item, para corrigir tudo de uma vez.

### Actions 2 e 3, `createUplogGenerator.js` e `createUplogContract.js`

| Codigo | Quando acontece | Retry |
| --- | --- | --- |
| `INVALID_ENVIRONMENT` | `UPLOG_ENVIRONMENT` diferente de `hom` ou `prod` | nao |
| `UNIT_NOT_RESOLVED` | unidade recebida da action 1 fora de `UNIT_BASE_URL` | nao |
| `MISSING_CREDENTIALS` | secret faltando para a unidade e o ambiente | nao |
| `MISSING_PAYLOAD` | payload da action 1 chegou vazio | nao |
| `INVALID_PAYLOAD` | payload da action 1 nao e um JSON valido | nao |
| `UPLOG_LOGIN_FAILED` | login recusado | nao, erro de credencial |
| `UPLOG_UNAUTHORIZED` | token recusado (`jwt_auth_*`, ou 401/403 sem `code`) depois de reautenticar | reautentica uma vez |
| `UPLOG_TRANSIENT_EXHAUSTED` | 429 ou 5xx apos 3 tentativas | 3 tentativas com backoff |
| `UPLOG_GENERATOR_FAILED` | gerador com `response` falsy ou ausente (action 2); a mensagem traz o `code` da Uplog, ex.: `GI02` | nao |
| `UPLOG_CONTRACT_FAILED` | contrato com `response` falsy ou ausente (action 3); a mensagem traz o `code` da Uplog, ex.: `CI01` | nao |

Action 2 verde e action 3 vermelha e uma falha parcial: o gerador ja existe na
Uplog, mas o contrato nao. Esse caso precisa de acompanhamento manual, porque nao
ha endpoint de cancelamento do gerador. Para reagir (criar tarefa, enviar aviso),
use o caminho de falha da ramificacao depois da action 3.

## Logs de execucao

Cada etapa que da certo grava uma linha no historico da action, no formato
`[<funcao>] <mensagem>`, seguida de uma linha em branco.

| Action | Funcao | O que registra |
| --- | --- | --- |
| 1 | `main` | inicio, com id do negocio, e unidade resolvida |
| 1 | `fetchDeal` | negocio lido, value de `unidade_de_atendimento` e se `billingpostalcode` veio preenchido |
| 1 | `fetchPrimaryContact` | id do contato usado (primario ou primeiro da lista) |
| 1 | `fetchLineItemsByIds` | quantos itens de linha foram lidos em lote |
| 1 | `fetchCollectionSites` | quantos locais de coleta e quantos itens de linha por local |
| 1 | `buildGeneratorPayload` | tipo do documento (cpf/cnpj) e quantidade de digitos |
| 1 | `buildResiduos` | residuos montados por local |
| 1 | `serializeOutput` | tamanho de cada payload em caracteres |
| 2 e 3 | `main` | inicio, com unidade e ambiente (`hom`/`prod`) |
| 2 e 3 | `loginToUplog` | login OK com o status HTTP |
| 2 e 3 | `postUplog` | status HTTP de cada tentativa, nova tentativa por 429/5xx e reautenticacao por token recusado |
| 2 | `main` | payload do gerador e gerador criado, com status e id devolvido pela Uplog (`-` quando ela devolve so `true`) |
| 3 | `main` | payload do contrato, contrato criado (com o id da Uplog) e linha final `Uplog OK` |

Nenhum log imprime token, senha ou endpoint. As actions 2 e 3 registram o payload
completo que enviam, entao o historico do workflow mostra o cpf ou cnpj do gerador
(action 2) e o nome, e-mail, telefone e enderecos do contrato (action 3). Os demais
logs trazem so ids do HubSpot, contagens, status e o nome da etapa (`gerador` ou
`contrato`).

## Secrets

Todas em `process.env`. Nenhum valor fica no codigo. O login e o **mesmo** para as
duas unidades, por isso usuario e senha nao tem recorte de unidade.

| Secret | Action | Uso |
| --- | --- | --- |
| `HUBSPOT_TOKEN_PRODUCAO_VEOLIA` | 1 | leitura do negocio, contato, locais e itens de linha |
| `UPLOG_HOMOLOGACAO_USERNAME` | 2 e 3 | usuario da Uplog, homologacao |
| `UPLOG_HOMOLOGACAO_PASSWORD` | 2 e 3 | senha da Uplog, homologacao |
| `UPLOG_PROD_USERNAME` | 2 e 3 | usuario da Uplog, producao |
| `UPLOG_PROD_PASSWORD` | 2 e 3 | senha da Uplog, producao |
| `UPLOG_FLORIPA_BASE_URL_HOMOLOGACAO` | 2 e 3 | base URL da Uplog, Floripa, homologacao |
| `UPLOG_FLORIPA_BASE_URL_PRODUCAO` | 2 e 3 | base URL da Uplog, Floripa, producao |
| `UPLOG_ALAGOAS_BASE_URL_HOMOLOGACAO` | 2 e 3 | base URL da Uplog, Alagoas, homologacao |
| `UPLOG_ALAGOAS_BASE_URL_PRODUCAO` | 2 e 3 | base URL da Uplog, Alagoas, producao |

As secrets de producao ficam como placeholder ate o consultor receber as
credenciais de producao da Uplog. Enquanto `UPLOG_ENVIRONMENT = "hom"` nas actions 2
e 3, elas nao sao usadas.

## Premissas e pendencias

- **`codigoContrato` envia o `hs_object_id` do negocio.** A versao anterior deste
  README registrava `record_type_id` como decisao confirmada com o consultor, e o
  codigo foi trocado para `hs_object_id` sem registro da decisao. Confirmar com o
  consultor qual dos dois a Uplog espera.
- **Contato usado e o primeiro da lista.** A leitura de associacoes v3 nao traz o
  rotulo de primario, entao na pratica vale o primeiro contato associado ao negocio.
- **Local de coleta usa o contato do negocio.** Nesta fase o `email` do local de
  coleta reaproveita o e-mail do contato do negocio.
- **Idempotencia na Uplog.** O HubSpot nao grava marcador de "ja enviado" e o
  workflow tem reinscricao ligada. Se o gatilho voltar para "Sim" no mesmo negocio,
  um novo gerador e um novo contrato sao enviados. A Uplog e quem trata a
  duplicidade (decisao do consultor).
- **Sem sandbox no portal.** O teste e feito em homologacao da Uplog, no portal de
  producao.

## Como testar em homologacao

1. Confira que o workflow 1922904599 (versao antiga) esta desligado.
2. Cole cada arquivo na action correspondente do workflow 1952375726, com
   `UPLOG_ENVIRONMENT = "hom"` nas actions 2 e 3.
3. Em um negocio de teste com contato, `billingpostalcode`, local de coleta e itens de linha,
   mude `gatilho_integracao_uplog` para "Sim".
4. No historico do workflow, confira as tres actions em verde e os logs de cada uma.
5. No painel da Uplog, confira o gerador e o contrato novos.

Antes de ligar em producao, conferir: `UPLOG_ENVIRONMENT` trocada para `"prod"` nas
actions 2 e 3, as secrets de producao preenchidas e o `UNIT_MAP` com os valores
finais.
