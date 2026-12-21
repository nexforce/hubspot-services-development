# Locomotiva

Contexto resumido do cliente para quem for trabalhar nos scripts desta pasta.

## Integração com o Portal de Vendas

O Portal de Vendas da Locomotiva é o CRM do UF Connect, mantido pela User Function. O HubSpot envia para ele os negócios criados no pipeline Aquisição de Receita. Por enquanto a integração vai só nesse sentido: a API do portal não tem webhook, feed de eventos nem filtro por data de alteração.

| Item | Valor |
| --- | --- |
| Documentação | `https://homolog.ufconnect.com.br/#/documentacao/crm` |
| API de homologação | `https://api-homolog.ufconnect.com.br/api/integracoes/crm/v1` (o endereço `https://homolog.ufconnect.com.br` é o site do portal, não a API) |
| API de produção | fornecida pela User Function, ainda não informada |
| Autenticação no portal | `Authorization: Bearer` com a secret `UF_CONNECT_TOKEN` |
| Token HubSpot | secret `HUBSPOT_TOKEN_PORTAL_VENDAS` (private app, leitura e escrita de negócios, contatos e empresas) |
| Vínculo entre os sistemas | propriedade `id_do_portal_de_vendas` (UUID do portal) no negócio, no contato e na empresa; `idExterno` no portal guarda o ID do HubSpot |

O token do portal é criado pelo administrador do portal em Tokens → Tokens CRM → Novo token CRM. Ele define a empresa e a filial do portal, e não há como escolher outra pelo corpo da requisição.

## Scripts

### `createDealOnSalesPortal.js`

Custom code de **ação de workflow baseado em negócio**, disparado na criação do negócio.

Fluxo:

1. Lê o negócio. Se ele já tiver `id_do_portal_de_vendas`, termina com status `ignorado`: o script só cria e nunca atualiza.
2. Escolhe a empresa principal do negócio (ou a primeira associada) e o primeiro contato associado. Sem contato, termina com erro, porque o portal exige o contato no negócio. Sem empresa, segue sem `empresaId`.
3. Valida todos os dados obrigatórios e os limites de tamanho **antes da primeira escrita**, para não criar nada pela metade.
4. Para a empresa e depois para o contato: se `id_do_portal_de_vendas` estiver preenchido, consulta esse UUID no portal (`GET /{recurso}/{uuid}`) e o reaproveita, sem criar outro. Se o UUID não existir no portal, termina com erro. Se a propriedade estiver vazia, cria o registro e grava o UUID retornado no HubSpot.
5. Cria o negócio com os UUIDs do contato e da empresa e grava o UUID do negócio no HubSpot.
6. Devolve os output fields `status` (`sucesso` ou `ignorado`), `uuidNegocioPortal` e `mensagemErro` (sempre vazio). Em erro, registra a mensagem no log e termina com falha, então a ação aparece como falha no histórico do workflow, com o motivo.

A busca no portal é feita só pelo UUID guardado em `id_do_portal_de_vendas`: a API não aceita busca pelo `idExterno`. O portal não reconhece duplicidade por nome, e-mail ou CNPJ, então o `id_do_portal_de_vendas` é a proteção contra cadastro duplicado. Se uma criação der certo no portal e o UUID não chegar a ser gravado no HubSpot, o UUID precisa ser preenchido à mão antes de rodar o script de novo.

Cada criação no portal leva a `Idempotency-Key` `hubspot:{ambiente}:{recurso}:{idHubSpot}:{horário da execução}`, nova a cada execução.

#### Ambientes

A constante `AMBIENTE_ATIVO` escolhe o bloco de `AMBIENTES` usado pelo script: `homologacao` (conta de teste do HubSpot e homologação do portal) ou `producao`. Cada bloco guarda a URL da API, o UUID do funil e o de-para das etapas. O script se recusa a rodar se o bloco ativo estiver incompleto.

O bloco `producao` está vazio. Antes de trocar para produção, preencher:

- a URL da API de produção;
- o UUID do funil Aquisição de Receita no portal de produção;
- o de-para das etapas, com os IDs de etapa da conta de produção do HubSpot e os UUIDs do portal de produção.

#### De-para de campos

| Objeto | Campo no portal | Origem no HubSpot | Regra |
| --- | --- | --- | --- |
| Empresa | `razaoSocial` | `name` | obrigatório, até 50 caracteres |
| Empresa | `nomeFantasia` | `nome_fantasia` | até 80 caracteres |
| Empresa | `idExterno` | `hs_object_id` | só na criação |
| Contato | `nome` | `firstname` + `lastname` | obrigatório, até 50 caracteres |
| Contato | `telefone` | `phone` | obrigatório, só dígitos, até 15 |
| Contato | `email` | `email` | obrigatório, até 80 caracteres |
| Contato | `empresaId` | `id_do_portal_de_vendas` da empresa do negócio | opcional |
| Contato | `idExterno` | `hs_object_id` | só na criação |
| Negócio | `titulo` | `dealname` | obrigatório, até 50 caracteres |
| Negócio | `contatoId` | `id_do_portal_de_vendas` do contato | obrigatório |
| Negócio | `empresaId` | `id_do_portal_de_vendas` da empresa | opcional |
| Negócio | `valor` | `amount` | ponto decimal, duas casas (`1500.00`) |
| Negócio | `probabilidade` | `probabilidade_de_fechamento_customizada` | lista de seleção com as opções fixas do portal (0, 5, 20, 50, 70, 90 e 100); o nome interno da opção é `p_50` na produção e `50` na conta de teste (`prefixoOpcaoProbabilidade` em `AMBIENTES`), e o portal recebe `50.00`. Opção fora dessa lista para a ação antes de chamar o portal |
| Negócio | `previsaoFechamento` | `previsao_de_fechamento` | `AAAA-MM-DD` |
| Negócio | `funilId` | `pipeline` | de-para em `AMBIENTES` |
| Negócio | `etapaId` | `dealstage` | de-para em `AMBIENTES` |
| Negócio | `idExterno` | `hs_object_id` | só na criação |

| Negócio | `camposExtras` | 22 propriedades de negócio | ver "Campos extras do negócio" abaixo |

O responsável (`responsavelId`) não é enviado: o portal usa um código de vendedor próprio, e o de-para de vendedores fica para a parte da integração que vai do portal para o HubSpot.

#### Pontos de atenção

- **Associações na criação:** o workflow dispara na criação do negócio. Se o negócio for criado antes de receber o contato (por exemplo, por importação ou API), o script termina com erro de contato ausente. Um atraso curto no workflow antes da ação evita isso.
- **Etapa que não aceita criação:** o portal só cria negócio em etapa com `permiteCriarNegocio`. Em etapa que não aceita (provavelmente Ganho e Perda), a API recusa e a ação termina com falha, com o motivo no histórico do workflow.
- **Telefone:** enviado só com dígitos, com o código do país quando ele estiver no HubSpot (`+55 11 99999-0000` → `5511999990000`). A documentação não define o formato esperado.
- **Erros do portal:** a mensagem da falha traz o código HTTP, o `error.code`, a mensagem e o `requestId` do portal, que a User Function usa para investigar.

### Campos extras do negócio (`CAMPOS_EXTRAS_NEGOCIO`)

O portal guarda os campos próprios da Locomotiva no bloco `camposExtras` do negócio. O de-para veio da planilha "[Nexforce & Locomotiva] DE_PARA Propriedades Integração HubSpot & Portal" e fica na constante `CAMPOS_EXTRAS_NEGOCIO`, repetida em `createDealOnSalesPortal.js`, `syncDealFromSalesPortal.js` e `createDealFromSalesPortal.js` (precisa ficar igual nos três).

| Campo do portal | Propriedade de negócio no HubSpot | Tipo |
| --- | --- | --- |
| `cr6_dealtp` | `dealtype` | lista |
| `cr6_rotulo` | `rotulo_do_negocio` | lista |
| `cr6_segatu` | `segmento_de_industria_lista` | lista |
| `cr6_portcl` | `porte_do_cliente` | lista |
| `cr6_notas` | `lembretes_principais` | texto |
| `cr6_arecon` | `area_do_contato` | lista |
| `cr6_priori` | `prioridade_da_negocio` | lista |
| `cr6_fampro` | `familia_do_produto` | lista múltipla |
| `cr6_marca` | `marca_do_produto` | lista múltipla |
| `cr6_prazpg` | `frequencia_de_pagamento` | lista |
| `cr6_um` | `unidade_de_medida` | lista múltipla |
| `cr6_volume` | `volume` | número |
| `cr6_tpfret` | `tipo_de_frete` | lista |
| `cr6_iderp` | `id_pedido_protheus` | texto |
| `cr6_pgzfin` | `prazo_de_pagamento_final` | lista |
| `cr6_aprofi` | `aprovacao_do_financeiro` | lista |
| `cr6_dtganh` | `data_de_fechamento` | data |
| `cr6_dtentr` | `data_de_entrega` | data |
| `cr6_mtvper` | `motivo_de_perda_lista` | lista |
| `cr6_dtperd` | `data_de_perda` | data |
| `cr6_statpd` | `status_do_pedido` | texto |
| `cr6_coderp` | `codigo_protheus` | texto |
| `situacao` (fora de `camposExtras`) | `status_do_negocio` | só na volta: `aberto` → `Open`, `ganho` → `Won`, `perdido` → `Lost`. O portal recusa `situacao` na criação (HTTP 422 `FIELD_NOT_WRITABLE`, testado em 21/12/2026) e cria o negócio sempre como `aberto` |

Regras, nos dois sentidos:

- **Lista:** o portal usa o nome interno da opção do HubSpot (ex. `CIF`, `High`, `421 - SUNSET`). Conferido nos negócios do portal de homologação em 21/12/2026; o portal não publica a lista de opções dele.
- **Lista múltipla:** caixas de seleção no HubSpot, seleção única no portal. Na ida vai só a primeira opção marcada; na volta, a opção do portal é gravada sozinha.
- **Número (`volume`):** texto livre no HubSpot, número no portal (`10.25`). Na ida aceita ponto ou vírgula decimal (`1.234,5` vira `1234.50`); valor não numérico não é enviado e não para a ação.
- **`status_do_pedido`:** texto livre no HubSpot e lista no portal; vai e volta como está.
- **Data:** `AAAA-MM-DD` nos dois sistemas.
- **Campo vazio:** não é enviado ao portal e, na volta, não apaga o valor do HubSpot.

As 23 propriedades existem com o mesmo nome interno, tipo, grupo e opções na conta de produção e na conta de teste (conferido pela API em 21/12/2026). A conta de teste tem opções extras de teste em `familia_do_produto` e `marca_do_produto`.

## Recebimento de dados do Portal de Vendas (parte 2)

O Portal de Vendas dispara um webhook com `email` (do cliente) e `uuid_negocio` quando o negócio muda lá dentro. A integração consulta esse negócio no portal e, a partir dele, a empresa e o contato, e decide entre atualizar um negócio já existente no HubSpot ou criar um novo com os registros que faltarem.

O entendimento completo (fluxo, de-para, mapa de responsáveis, riscos e decisões) está no Doc "Locomotiva: entendimento da integração Portal de Vendas → HubSpot".

> **Atenção:** esta parte envolve integração externa e lógica de negócio de vários passos (mapa de responsáveis por ambiente, criação condicional de empresa, duas ações encadeadas por um branch do workflow). Antes de publicar os scripts no portal e ativar o workflow, revise com o time de desenvolvimento, como pedem as boas práticas obrigatórias deste repositório.

### Workflow

Workflow de **contato**, gatilho **"When a webhook is received"**. O contato precisa já existir no HubSpot antes do portal disparar o webhook: o workflow casa o `email` do webhook com o e-mail do contato, então sempre tem um contato para inscrever. Requisitos do gatilho (documentação do HubSpot): payload em `application/json`, e-mail não vazio, conta em plano Professional ou Enterprise (não conferido ainda para a conta da Locomotiva).

Depois da ação `resolveDealFromSalesPortal.js`, um branch nativo do workflow lê o campo de saída `negocioExiste` e decide entre as duas ações de escrita:

```
webhook (email, uuid_negocio)
  → resolveDealFromSalesPortal.js      (lê o portal e o HubSpot; não escreve)
    → branch nativo: negocioExiste?
        true  → syncDealFromSalesPortal.js     (atualiza negócio e, quando já
                                                 existirem, empresa e contato)
        false → createDealFromSalesPortal.js   (cria empresa se faltar, completa o
                                                 contato inscrito, cria o negócio,
                                                 associa tudo)
```

### Scripts

#### `resolveDealFromSalesPortal.js`

Só lê dados, nunca escreve. Valida o formato do `uuid_negocio`, consulta o negócio no portal (`GET /negocios/{uuid_negocio}`) e procura no HubSpot um negócio com `id_do_portal_de_vendas` igual a esse UUID. Devolve os dados do negócio do portal como output fields (`tituloPortal`, `valorPortal`, `probabilidadePortal`, `previsaoFechamentoPortal`, `funilIdPortal`, `etapaIdPortal`, `responsavelIdPortal`, `contatoIdPortal`, `empresaIdPortal`, `situacaoPortal` e `camposExtrasPortal`, este com o bloco `camposExtras` inteiro em JSON) e o campo de decisão `negocioExiste`, para as duas ações seguintes e o branch nativo lerem.

Input field a configurar nesta ação: `uuidNegocio`, mapeado para o `uuid_negocio` do payload do webhook.

#### `syncDealFromSalesPortal.js`

Ação de atualização. Roda só quando `negocioExiste` é `true`.

1. Converte o responsável e a etapa/pipeline do portal para o HubSpot e atualiza as propriedades do negócio (`dealname`, `amount`, `probabilidade_de_fechamento_customizada`, `previsao_de_fechamento`, `pipeline`, `dealstage`, `hubspot_owner_id`), mais `status_do_negocio` e os campos extras.
2. Com `empresaIdPortal` preenchido e uma empresa já ligada a esse UUID no HubSpot: consulta `GET /empresas/{empresaId}` no portal e atualiza `name` e `nome_fantasia`. Sem empresa ligada ainda, pula com um aviso em vez de falhar.
3. Com `contatoIdPortal` preenchido e um contato já ligado a esse UUID no HubSpot: consulta `GET /contatos/{contatoId}` no portal e atualiza `firstname`, `phone`, `email` e `hubspot_owner_id`. Sem contato ligado ainda, pula com um aviso.

Esta ação **nunca cria** empresa ou contato, nem muda associações: isso é só da ação de criação. Ela amplia a decisão original do entendimento da parte 2, que previa atualizar só o negócio; os dados do portal podem mudar depois da criação, então a atualização passou a acompanhar isso.

Input fields a configurar: `negocioId`, `tituloPortal`, `valorPortal`, `probabilidadePortal`, `previsaoFechamentoPortal`, `funilIdPortal`, `etapaIdPortal`, `responsavelIdPortal`, `contatoIdPortal`, `empresaIdPortal`, `situacaoPortal`, `camposExtrasPortal`, todos mapeados para os output fields de mesmo nome de `resolveDealFromSalesPortal.js`.

#### `createDealFromSalesPortal.js`

Ação de criação. Roda só quando `negocioExiste` é `false`.

1. Com `empresaIdPortal` preenchido: procura no HubSpot uma empresa com esse UUID; sem achar, consulta `GET /empresas/{empresaId}` no portal e cria a empresa (`razaoSocial` → `name`, `nomeFantasia` → `nome_fantasia`). Sem `empresaIdPortal`, segue sem empresa.
2. Usa o contato inscrito no workflow (`event.object.objectId`). Se ele já tiver `id_do_portal_de_vendas` diferente do `contatoIdPortal` deste negócio, termina com erro. Vazio: consulta `GET /contatos/{contatoIdPortal}` no portal, grava o UUID, `firstname`, `phone` (normalizado, ver seção de telefone abaixo) e `email`, e aplica o responsável dele.
3. Cria o negócio já com `id_do_portal_de_vendas` preenchido, o responsável convertido, `status_do_negocio` e os campos extras.
4. Associa negócio e empresa (empresa principal), negócio e contato, e contato e empresa.

Input fields a configurar: `uuidNegocio`, `tituloPortal`, `valorPortal`, `probabilidadePortal`, `previsaoFechamentoPortal`, `funilIdPortal`, `etapaIdPortal`, `responsavelIdPortal`, `contatoIdPortal`, `empresaIdPortal`, `situacaoPortal`, `camposExtrasPortal`, todos mapeados para os output fields de mesmo nome de `resolveDealFromSalesPortal.js`. O contato não precisa de input field: é o objeto do evento.

### De-para Portal → HubSpot (parte 2)

| Objeto | Campo no portal | Propriedade no HubSpot | Conversão |
| --- | --- | --- | --- |
| Negócio | `id` | `id_do_portal_de_vendas` | gravado na criação |
| Negócio | `titulo` | `dealname` | |
| Negócio | `valor` | `amount` | texto `1500.00` para número |
| Negócio | `probabilidade` | `probabilidade_de_fechamento_customizada` | `50.00` para a opção `p_50` (produção) ou `50` (teste); valor fora de 0, 5, 20, 50, 70, 90 e 100 para a ação |
| Negócio | `previsaoFechamento` | `previsao_de_fechamento` | `AAAA-MM-DD` |
| Negócio | `funilId` | `pipeline` | de-para de `AMBIENTES` invertido |
| Negócio | `etapaId` | `dealstage` | de-para de `AMBIENTES` invertido |
| Negócio | `responsavelId` | `hubspot_owner_id` | regra do responsável |
| Negócio | `situacao` | `status_do_negocio` | `aberto` → `Open`, `ganho` → `Won`, `perdido` → `Lost` |
| Negócio | `camposExtras` | 22 propriedades de negócio | ver "Campos extras do negócio"; opção ou data inválida é ignorada com aviso no log |
| Contato | `id` | `id_do_portal_de_vendas` | |
| Contato | `nome` | `firstname` | nome completo em `firstname` |
| Contato | `telefone` | `phone` | `normalizarTelefonePortal`: DDI 55 + DDD + 9 (celular) |
| Contato | `email` | `email` | |
| Contato | `responsavelId` | `hubspot_owner_id` | regra do responsável |
| Contato | `empresaId` | (associação com a empresa) | |
| Empresa | `id` | `id_do_portal_de_vendas` | |
| Empresa | `razaoSocial` | `name` | |
| Empresa | `nomeFantasia` | `nome_fantasia` | |

Campos do negócio no portal que ficam de fora: `dataCriacao`, `horaCriacao`, `detalhePerda`, `motivoPerdaId`, `ordem`.

**Telefone (`normalizarTelefonePortal`, repetida em `syncDealFromSalesPortal.js` e `createDealFromSalesPortal.js`, precisa ficar igual nos dois):** o portal às vezes manda o telefone sem DDD (exemplo real: `"5555-5555"`, 8 dígitos). Sem DDD não há como recuperá-lo só a partir do telefone (não existe outro campo com DDD ou cidade no payload do contato), então esse caso é enviado como veio do portal, sem tentar completar. Com DDD: adiciona o DDI `55` se faltar, e insere o 9 em número local de 8 dígitos que comece em 6 a 9 (padrão de celular antigo, de antes da nona casa obrigatória); número local começando em 2 a 5 é fixo e fica como está. Essa regra de 6 a 9 é uma convenção de numeração telefônica brasileira, não um dado confirmado pela Locomotiva. Vale revisar com o time se algum DDD tiver exceção.

### Mapa de responsáveis (`MAPA_VENDEDORES`)

Código de vendedor do portal → ID do owner no HubSpot, por ambiente, repetido em `syncDealFromSalesPortal.js` e `createDealFromSalesPortal.js` (precisa ficar igual nos dois). Nunca guarda e-mail. Código vazio ou fora do mapa: usa o owner padrão do ambiente. Vale para negócio e contato; a empresa não recebe responsável.

**`responsavelId` vem da API do portal como texto com zero à esquerda** (6 dígitos, ex. `"000126"`, confirmado no retorno real de `GET /negocios/{uuid}`). A chave no mapa precisa ser esse texto exato, sempre entre aspas: `"126"` nunca bate com `"000126"`.

| Ambiente | Vendedores no mapa | Owner padrão |
| --- | --- | --- |
| Produção | 43 dos 119 vendedores da planilha SA3 (os que têm owner ativo na conta; o mesmo owner pode ter dois códigos) | João, ID `93240718` |
| Homologação (conta de teste) | 1, código `"000126"` (owner `106561208`, domínio userfunction.com.br) | Jorge, ID `80323987` |

Os 76 vendedores da planilha sem owner ativo na conta de produção ficam fora do mapa e caem no owner padrão. O mapa de produção foi gerado em 14/12/2026 cruzando os e-mails da planilha SA3 (códigos `a3_cod` do portal, no formato `000xxx`) com a API de owners da conta; o de homologação, em 8/12/2026. Vendedor com mais de um e-mail na planilha usa o owner do primeiro e-mail. Os códigos `000009` e `000013` foram ligados por nome aos owners `88776724` e `88776753`, com confirmação do operador, porque o e-mail da planilha não é o do owner. Vendedor que ganhar owner no HubSpot depois disso precisa de uma linha nova.

A versão de 8/12/2026 do mapa de produção usava códigos de outra planilha (`002443`, `005602`, `008300` e outros), que não existem no portal. Com ela, nenhum vendedor era reconhecido e todos caíam no owner padrão.

### Riscos

- **Loop com a parte 1:** o negócio criado aqui dispara o workflow da parte 1 (gatilho: criação de negócio). Como o negócio já nasce com `id_do_portal_de_vendas` preenchido, a parte 1 termina como `ignorado` e não cria nada no portal, mas recomenda-se também adicionar um filtro de inscrição no workflow da parte 1: "`id_do_portal_de_vendas` não é conhecido".
- **Erro nas ações da parte 2:** as três ações (`resolveDealFromSalesPortal.js`, `syncDealFromSalesPortal.js`, `createDealFromSalesPortal.js`) registram a mensagem legível no log e terminam com falha, então a ação aparece como falha no histórico do workflow, com o motivo. Nenhuma devolve `status: erro` como se fosse um resultado normal: antes da correção, um erro na verificação devolvia `negocioExiste` falso e mandava o caso para a criação.
- **Mapa de responsáveis desatualizado:** o mapa de produção é uma foto de 14/12/2026. Vendedor que ganhar owner no HubSpot depois disso cai no owner padrão até alguém acrescentar a linha dele no código.
- **Etapa do portal sem correspondência no HubSpot:** a integração para com erro, sem criar nem atualizar.
- **Plano do HubSpot:** o gatilho por webhook exige Professional ou Enterprise; não conferido para a conta da Locomotiva.
- **Opções das listas na volta:** `syncDealFromSalesPortal.js` e `createDealFromSalesPortal.js` leem as opções válidas das listas no HubSpot (`POST /crm/v3/properties/deals/batch/read`) e ignoram, com aviso no log, as que não existem. Isso exige o escopo `crm.schemas.deals.read` no private app da secret `HUBSPOT_TOKEN_PORTAL_VENDAS`. Sem o escopo, a ação segue sem validar, e uma opção desconhecida faz o HubSpot recusar a gravação do negócio inteiro. O portal de homologação tem valores de teste soltos (ex. `asd`, `1`) que cairiam nesse caso.
- **E-mail do contato sobrescrito na atualização:** `syncDealFromSalesPortal.js` atualiza o `email` do contato a partir do portal. Trocar o e-mail de um contato no HubSpot pode ter efeitos colaterais (listas, automações, correspondência de outros workflows) fora do escopo desta ação.
