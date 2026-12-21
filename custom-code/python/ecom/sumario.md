# Sumário dos workflows da ecom

Cada pasta numerada guarda os custom codes de um workflow do HubSpot. O nome da pasta é o ID do workflow, o número que aparece na URL do editor (`.../flow/<id>/edit`). Esta tabela liga o ID ao nome do workflow no portal.

| ID do workflow | Nome no portal | Pasta |
|---|---|---|
| 1948161827 | [Python] [03.02. Unidade Consumidora] Recebe dados da leitura da fatura => Atualiza UC | [1948161827/](1948161827/) |
| 1948354428 | [Python][02.02 Unidade Consumidora] Leitura API = Conhecida → Mudar Status para Análise de Crédito | [1948354428/](1948354428/) |
| 1948092683 | [Python] [06. Unidade consumidora] Analise de Crédito = Conhecida → Alterar Status para Aguardando Retorno Análise Express Light / PF | [1948092683/](1948092683/) |
| 1948814964 | [Python][UC - Migração] Validação diária de dados com a Nexgy | [1948814964/](1948814964/) |
| 1949841216 | [Python] Propriedades preenchidas => Fechamento de Venda GD | [1949841216/](1949841216/) |
| 1952030885 | [Python] Data de criação do ticket Em Retenção = Conhecido → Calcular Data prevista do ultimo faturamento | [1952030885/](1952030885/) |
| 1952473669 | [Python] [03. Serviços internos - Migração] Serviço interno é criado para Migração → Associa serviço com negócio | [1952473669/](1952473669/) |
| 1952475962 | [Python] Classificação do Negócio atualizada -> atualiza Classificação de Referência da Empresa em Empresa | [1952475962/](1952475962/) |
| 1952476256 | [Python] [01. Parceiros - Movimentação de Etapas] CNPJ Válido → Movimenta para 'Envio para análise reputacional' | [1952476256/](1952476256/) |
| 1792202049 | [Python][01.02. Parceiros - Movimentação de Etapas] Etapa = Aguardando CNPJ → Valida documento | [1792202049/](1792202049/) |
| 1953088809 | [Python] [06.02 Venda Indireta] Associar reunião do contato para negócio | [1953088809/](1953088809/) |
| 1953103279 | [Python][01. Parceiro] Enviou formulário → Criação de Registro Parceiros | [1953103279/](1953103279/) |
| 1953104825 | [Python][05. Parceiro] Recebe status assinatura via Webhook => Atualiza Parceiro | [1953104825/](1953104825/) |
| 1953437060 | [Python] [04. Parceiro] Enviar documento ZapSign para assinatura | [1953437060/](1953437060/) |
| 1953438740 | [Python][UC - Migração] Recebimento das informações Nexgy | [1953438740/](1953438740/) |
| 1953557518 | [Pyhton][DEV] [06.03 Venda Indireta] Associar reunião do contato para o lead V2 | [1953557518/](1953557518/) |
| 1953442440 | [Python][01. Parceiro V2] Analise Reputacional = Conhecida → Alterar Status para Aguardando Retorno Análise Express Light ou PF | [1953442440/](1953442440/) |
| 1953442880 | [Python][02. Customer Agent - Associação de Registros] Busca UCs com mesmo CNPJ | [1953442880/](1953442880/) |
| 1953442988 | [Python][DEV] CNPJ da Distribuidora existe => Preenche distribuidora da Unidade | [1953442988/](1953442988/) |
| 1954063402 | [Python][09. Auditoria] Data de Assinatura = Conhecida → Definir Data de 1ª Injeção | [1954063402/](1954063402/) |
| 1954057807 | [Python][07. Unidade consumidora - Análise de Crédito] Recomendação Final  = Conhecida → Alterar o Status da Unidade Consumidora | [1954057807/](1954057807/) |
| 1954075234 | [Python][08. Unidade consumidora - Análise de Crédito] Recomendação Final = Conhecido → Mover para Aprovado ou Decisão do executivo | [1954075234/](1954075234/) |
| 1954194062 | [Python][02. Parceiro] Retorno Análise Reputacional - Recomendação Final = Conhecida → Alterar o Status Parceiro | [1954194062/](1954194062/) |
| 1954203411 | [Python][02. Unidade Consumidora] Fatura possui extensão válida → Fatura válida = True V2 | [1954203411/](1954203411/) |
| 1954268080 | [Python][Enriquecimento de contato] Número de telefone via API Brasil | [1954268080/](1954268080/) |
| 1954204716 | [Python][REATAQUE LEADS] Criação de Lead Reatacado | [1954204716/](1954204716/) |
| 1954926920 | [Python][DEV - 05. Venda Indireta] Recebe status assinatura via Webhook → Atualiza status do negócio | [1954926920/](1954926920/) |
| 1958763617 | [Python][UC - Migração] Etapa = Envio para Migração → Envio da UC para Nexgy (cloned) | [1958763617/](1958763617/) |

A pasta `UC/` guarda os scripts que ainda não foram ligados a um workflow. Quando um script ganhar o ID do seu workflow, ele vai para a pasta numerada e o workflow entra nesta tabela.
