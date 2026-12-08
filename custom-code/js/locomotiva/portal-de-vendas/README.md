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
6. Devolve os output fields `status` (`sucesso`, `ignorado` ou `erro`), `uuidNegocioPortal` e `mensagemErro`.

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
| Negócio | `probabilidade` | `hs_forecast_probability` | HubSpot de 0 a 1, portal de 0 a 100 (`0.6` → `60.00`) |
| Negócio | `previsaoFechamento` | `previsao_de_fechamento` | `AAAA-MM-DD` |
| Negócio | `funilId` | `pipeline` | de-para em `AMBIENTES` |
| Negócio | `etapaId` | `dealstage` | de-para em `AMBIENTES` |
| Negócio | `idExterno` | `hs_object_id` | só na criação |

O responsável (`responsavelId`) não é enviado: o portal usa um código de vendedor próprio, e o de-para de vendedores fica para a parte da integração que vai do portal para o HubSpot.

#### Pontos de atenção

- **Associações na criação:** o workflow dispara na criação do negócio. Se o negócio for criado antes de receber o contato (por exemplo, por importação ou API), o script termina com erro de contato ausente. Um atraso curto no workflow antes da ação evita isso.
- **Etapa que não aceita criação:** o portal só cria negócio em etapa com `permiteCriarNegocio`. Em etapa que não aceita (provavelmente Ganho e Perda), a API recusa e o erro aparece em `mensagemErro`.
- **Telefone:** enviado só com dígitos, com o código do país quando ele estiver no HubSpot (`+55 11 99999-0000` → `5511999990000`). A documentação não define o formato esperado.
- **Erros do portal:** `mensagemErro` traz o código HTTP, o `error.code`, a mensagem e o `requestId` do portal, que a User Function usa para investigar.
