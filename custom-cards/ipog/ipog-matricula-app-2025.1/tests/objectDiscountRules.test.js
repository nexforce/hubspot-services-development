/**
 * Testes do motor de descontos do objeto (etapa 2).
 * Execução: node tests/objectDiscountRules.test.js (a partir da raiz do projeto do card).
 * Sem dependências: usa apenas o módulo assert do Node.
 */
const assert = require("assert");
const {
  evaluateObjectDiscounts,
  resolveTeamName,
  getTeamMapForPortal,
  evaluateCreationDate,
  matchDealTag,
  matchTurma,
  normalizeTurmaAgrupada,
  toLocalDateOnly,
} = require("../src/app/functions/evaluateObjectDiscounts");

const REFERENCIA = "2026-10-07";

const baseRule = (overrides = {}) => ({
  nome_do_desconto: "Regra teste",
  codigo_desconto: "T1",
  categoria_sei: "CAT_TESTE",
  status: "Ativo",
  prioridade: "1",
  permite_acumulacao: "false",
  data_inicio_vigencia: "2026-01-01",
  data_fim_vigencia: "",
  unidade_ensino: "",
  nivel_interesse: "",
  modalidade_ensino: "",
  forma_pagamento: "",
  equipe: "",
  turma: "",
  turma_agrupada: "",
  tag_do_negocio: "",
  condicao_parcelas_operador: "",
  condicao_parcelas_valor: "",
  condicao_parcelas_valor_2: "",
  condicao_data_criacao_operador: "",
  condicao_data_criacao_inicio: "",
  condicao_data_criacao_fim: "",
  ...overrides,
});

let passed = 0;
function run(name, ctx, assertFn, { checkTrace = true } = {}) {
  const result = evaluateObjectDiscounts({ referencia: REFERENCIA, ...ctx });
  assertFn(result);
  if (checkTrace) {
    assert.ok(result.trace.length > 0, `${name}: trace vazio`);
  }
  passed += 1;
  console.log(`ok - ${name}`);
}

const values = (result) => result.categories.map((item) => item.value);

// 1. Sem critérios, apenas status e vigência
run("regra sem critérios é elegível", { rules: [baseRule()] }, (r) => {
  assert.deepStrictEqual(values(r), ["CAT_TESTE"]);
});

// 2. Unidade
run("unidade casa", { rules: [baseRule({ unidade_ensino: "Goiânia" })], unidade: "Goiânia" }, (r) => {
  assert.deepStrictEqual(values(r), ["CAT_TESTE"]);
});
run("unidade não casa", { rules: [baseRule({ unidade_ensino: "Goiânia" })], unidade: "Recife" }, (r) => {
  assert.deepStrictEqual(values(r), []);
});
run(
  "unidade multisseleção casa por qualquer opção",
  { rules: [baseRule({ unidade_ensino: "Goiânia;Belém;Manaus" })], unidade: "Belém" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);

// 3. Campo vazio não restringe
run(
  "equipe vazia não restringe",
  { rules: [baseRule({ equipe: "" })], equipeTime: "3.1.1.1.3. Goiânia" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);

// 4. OR dentro do campo, AND entre campos
run(
  "nível multisseleção casa por qualquer opção",
  {
    rules: [baseRule({ nivel_interesse: "Pós-graduação;Graduação" })],
    nivelDeInteresse: "Graduação",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "campos diferentes combinam com E",
  {
    rules: [baseRule({ unidade_ensino: "Goiânia", modalidade_ensino: "Presencial" })],
    unidade: "Goiânia",
    modalidadeDeInteresse: "EAD",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);

// 5. Status e vigência
run("status inativo é ignorado", { rules: [baseRule({ status: "Inativo" })] }, (r) => {
  assert.deepStrictEqual(values(r), []);
});
run(
  "vigência futura é ignorada",
  { rules: [baseRule({ data_inicio_vigencia: "2027-01-01" })] },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "vigência encerrada é ignorada",
  { rules: [baseRule({ data_fim_vigencia: "2026-01-01" })] },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "dentro da vigência é elegível",
  { rules: [baseRule({ data_inicio_vigencia: "2026-01-01", data_fim_vigencia: "2026-12-31" })] },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);

// 6. Turma (texto normalizado; multivalorada por ";", OR entre turmas)
run(
  "turma casa ignorando caixa",
  { rules: [baseRule({ turma: "ADM11262M" })], turma: "adm11262m" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma diferente não casa",
  { rules: [baseRule({ turma: "ADM11262M" })], turma: "OUTRA" },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "turma multivalorada casa com a segunda turma do negócio",
  { rules: [baseRule({ turma: "ADM11262M;ADM11263M" })], turma: "ADM11263M" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma multivalorada casa com a primeira turma do negócio",
  { rules: [baseRule({ turma: "ADM11262M;ADM11263M" })], turma: "adm11262m" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma multivalorada não casa fora da lista",
  { rules: [baseRule({ turma: "ADM11262M;ADM11263M" })], turma: "ADM99999X" },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "turma multivalorada ignora separador sobrando",
  { rules: [baseRule({ turma: " ADM11262M ; ;ADM11263M " })], turma: "ADM11263M" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma vazia na multisseleção não casa negócio sem turma",
  { rules: [baseRule({ turma: "ADM11262M;ADM11263M" })], turma: "" },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "turma com curinga junto de valor concreto não restringe",
  { rules: [baseRule({ turma: "Todas as opções;ADM11262M" })], turma: "OUTRA" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);

// 7. Forma de pagamento (vem do card)
run(
  "forma de pagamento Pix casa",
  { rules: [baseRule({ forma_pagamento: "Pix" })], formaPagamento: "Pix" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "forma de pagamento diferente não casa",
  { rules: [baseRule({ forma_pagamento: "Pix" })], formaPagamento: "Cartão de crédito" },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "forma de pagamento exigida e não informada não casa",
  { rules: [baseRule({ forma_pagamento: "Pix" })], formaPagamento: null },
  (r) => assert.deepStrictEqual(values(r), []),
);

// 8. Parcelas: a condição NÃO bloqueia mais a elegibilidade; o critério é devolvido
// em condicaoParcelas para o card bloquear os planos incompatíveis.
run(
  "regra com parcelas é liberada sem quantidade informada e devolve o critério",
  { rules: [baseRule({ condicao_parcelas_operador: "menor_que", condicao_parcelas_valor: "5" })] },
  (r) => {
    assert.deepStrictEqual(values(r), ["CAT_TESTE"]);
    assert.deepStrictEqual(r.categories[0].condicaoParcelas, {
      operador: "menor_que",
      valor: 5,
      valor2: null,
    });
  },
);
run(
  "regra sem parcelas devolve condicaoParcelas null",
  { rules: [baseRule()] },
  (r) => assert.strictEqual(r.categories[0].condicaoParcelas, null),
);
run(
  "parcelas menor que 5 casa com 3",
  {
    rules: [baseRule({ condicao_parcelas_operador: "menor_que", condicao_parcelas_valor: "5" })],
    qtdeParcelas: 3,
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "parcelas menor que 5 não casa com 6",
  {
    rules: [baseRule({ condicao_parcelas_operador: "menor_que", condicao_parcelas_valor: "5" })],
    qtdeParcelas: 6,
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "parcelas entre 6 e 12 casa com 8",
  {
    rules: [
      baseRule({
        condicao_parcelas_operador: "entre",
        condicao_parcelas_valor: "6",
        condicao_parcelas_valor_2: "12",
      }),
    ],
    qtdeParcelas: 8,
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "parcelas entre 6 e 12 não casa com 13",
  {
    rules: [
      baseRule({
        condicao_parcelas_operador: "entre",
        condicao_parcelas_valor: "6",
        condicao_parcelas_valor_2: "12",
      }),
    ],
    qtdeParcelas: 13,
  },
  (r) => assert.deepStrictEqual(values(r), []),
);

// 9. Prioridade por categoria
run(
  "menor prioridade vence a mesma categoria",
  {
    rules: [
      baseRule({ nome_do_desconto: "Perdedora", categoria_sei: "MESMA", prioridade: "2" }),
      baseRule({ nome_do_desconto: "Vencedora", categoria_sei: "MESMA", prioridade: "1" }),
    ],
  },
  (r) => assert.deepStrictEqual(r.categories.map((item) => item.label), ["Vencedora"]),
);

// 10. Acumulação entre descontos do objeto
run(
  "sem acumulação entre objetos mantém apenas a maior prioridade",
  {
    rules: [
      baseRule({ nome_do_desconto: "A", categoria_sei: "A", prioridade: "1", permite_acumulacao: "true" }),
      baseRule({ nome_do_desconto: "B", categoria_sei: "B", prioridade: "2", permite_acumulacao: "false" }),
    ],
  },
  (r) => assert.deepStrictEqual(values(r), ["A"]),
);
run(
  "com acumulação mantém as duas",
  {
    rules: [
      baseRule({ nome_do_desconto: "A", categoria_sei: "A", prioridade: "1", permite_acumulacao: "true" }),
      baseRule({ nome_do_desconto: "B", categoria_sei: "B", prioridade: "2", permite_acumulacao: "true" }),
    ],
  },
  (r) => assert.deepStrictEqual(values(r).sort(), ["A", "B"]),
);
run(
  "regra de maior prioridade sem acumulação bloqueia as demais",
  {
    rules: [
      baseRule({ nome_do_desconto: "A", categoria_sei: "A", prioridade: "1", permite_acumulacao: "false" }),
      baseRule({ nome_do_desconto: "B", categoria_sei: "B", prioridade: "2", permite_acumulacao: "true" }),
    ],
  },
  (r) => assert.deepStrictEqual(values(r), ["A"]),
);

// 11. Categoria obrigatória e nenhuma regra
run("categoria_sei vazia é ignorada", { rules: [baseRule({ categoria_sei: "" })] }, (r) => {
  assert.deepStrictEqual(values(r), []);
});
run("sem regras não retorna nada", { rules: [] }, (r) => {
  assert.deepStrictEqual(values(r), []);
}, { checkTrace: false });

// 12. "Todas as opções" como curinga nos critérios de elegibilidade
run(
  "unidade 'Todas as opções' casa com qualquer unidade",
  { rules: [baseRule({ unidade_ensino: "Todas as opções" })], unidade: "Recife" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "nível 'Todas as opções' casa com qualquer nível",
  { rules: [baseRule({ nivel_interesse: "Todas as opções" })], nivelDeInteresse: "Graduação" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "modalidade 'Todas as opções' casa com qualquer modalidade",
  { rules: [baseRule({ modalidade_ensino: "Todas as opções" })], modalidadeDeInteresse: "EAD" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "forma de pagamento 'Todas as opções' casa com qualquer forma",
  { rules: [baseRule({ forma_pagamento: "Todas as opções" })], formaPagamento: "BOLETO" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "equipe 'Todas as opções' casa com qualquer equipe",
  { rules: [baseRule({ equipe: "Todas as opções" })], equipeTime: "3.1.4.1. Pós EAD A" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma 'Todas as opções' casa com qualquer turma",
  { rules: [baseRule({ turma: "Todas as opções" })], turma: "ADM11262M" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "curinga junto de valor concreto continua não restringindo",
  { rules: [baseRule({ unidade_ensino: "Todas as opções;Goiânia" })], unidade: "Recife" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "curinga em um campo não afeta o E entre campos distintos",
  {
    rules: [baseRule({ unidade_ensino: "Todas as opções", modalidade_ensino: "Presencial" })],
    unidade: "Recife",
    modalidadeDeInteresse: "EAD",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "forma de pagamento concreta ainda restringe (sem curinga)",
  { rules: [baseRule({ forma_pagamento: "PIX" })], formaPagamento: "BOLETO" },
  (r) => assert.deepStrictEqual(values(r), []),
);

// 12b. Equipe por time HubSpot do negócio, comparação por CONTER
run(
  "equipe casa por conter no nome do time HubSpot",
  { rules: [baseRule({ equipe: "Teresina" })], equipeTime: "3.1.1.1.7. Teresina" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "equipe casa com time de gestor (sem filtro de gestor)",
  { rules: [baseRule({ equipe: "Acelera A" })], equipeTime: "3.1.1.1.1. Acelera A - Gestor" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "equipe não casa quando o time não contém o nome",
  { rules: [baseRule({ equipe: "Teresina" })], equipeTime: "3.1.1.1.3. Goiânia" },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "equipe não casa quando o negócio não tem time",
  { rules: [baseRule({ equipe: "Teresina" })], equipeTime: null },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "equipe multisseleção casa por qualquer opção no nome do time",
  { rules: [baseRule({ equipe: "Goiânia;Teresina" })], equipeTime: "3.1.1.1.7. Teresina" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);

// 12c. Mapas de equipes são isolados por portal; não há fallback entre ambientes.
run("resolveTeamName: ID de homologação usa apenas mapa homolog", {}, () => {
  assert.strictEqual(
    resolveTeamName("83111810", 51406295),
    "3.1.1.1.7. Teresina",
  );
}, { checkTrace: false });
run("resolveTeamName: ID de produção usa apenas mapa produção", {}, () => {
  assert.strictEqual(
    resolveTeamName("73615946", 48837477),
    "3.1.1.1.7. Teresina",
  );
}, { checkTrace: false });
run("resolveTeamName: ID de produção não resolve no mapa homolog", {}, () => {
  assert.strictEqual(resolveTeamName("73615946", 51406295), null);
}, { checkTrace: false });
run("resolveTeamName: ID de homolog não resolve no mapa produção", {}, () => {
  assert.strictEqual(resolveTeamName("83111810", 48837477), null);
}, { checkTrace: false });
run("resolveTeamName: portal desconhecido não tem fallback", {}, () => {
  assert.strictEqual(resolveTeamName("73615946", 12345678), null);
}, { checkTrace: false });
run("mapa equipe por portal retorna produção", {}, () => {
  assert.ok(getTeamMapForPortal(48837477)["73615946"]);
  assert.strictEqual(getTeamMapForPortal(48837477)["83111810"], undefined);
}, { checkTrace: false });
run("mapa equipe por portal retorna homologação", {}, () => {
  assert.ok(getTeamMapForPortal(51406295)["83111810"]);
  assert.strictEqual(getTeamMapForPortal(51406295)["73615946"], undefined);
}, { checkTrace: false });
run("mapa equipe não existe para portal desconhecido", {}, () => {
  assert.strictEqual(getTeamMapForPortal(12345678), null);
}, { checkTrace: false });

// 13. Helper evaluateInstallments (usado pelo card para bloquear planos)
const { evaluateInstallments } = require("../src/app/functions/evaluateObjectDiscounts");
run("evaluateInstallments: sem operador devolve null", {}, (r) => {
  assert.strictEqual(evaluateInstallments("", "5", "", 3), null);
}, { checkTrace: false });
run("evaluateInstallments: sem quantidade devolve undefined", {}, (r) => {
  assert.strictEqual(evaluateInstallments("menor_ou_igual", "6", "", null), undefined);
}, { checkTrace: false });
run("evaluateInstallments: menor_ou_igual 6 com 6 = true", {}, (r) => {
  assert.strictEqual(evaluateInstallments("menor_ou_igual", "6", "", 6), true);
}, { checkTrace: false });
run("evaluateInstallments: menor_ou_igual 6 com 7 = false", {}, (r) => {
  assert.strictEqual(evaluateInstallments("menor_ou_igual", "6", "", 7), false);
}, { checkTrace: false });
run("evaluateInstallments: entre 3 e 6 com 4 = true", {}, (r) => {
  assert.strictEqual(evaluateInstallments("entre", "3", "6", 4), true);
}, { checkTrace: false });
run("evaluateInstallments: entre 3 e 6 com 7 = false", {}, (r) => {
  assert.strictEqual(evaluateInstallments("entre", "3", "6", 7), false);
}, { checkTrace: false });

// 15. Data de criação do negócio
run(
  "sem critério de data de criação não restringe",
  { rules: [baseRule()], dataCriacao: "2020-01-10T12:00:00.000Z" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "antes_de libera negócio criado antes da data início",
  {
    rules: [baseRule({ condicao_data_criacao_operador: "antes_de", condicao_data_criacao_inicio: "2026-12-01" })],
    dataCriacao: "2026-11-30T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "antes_de bloqueia negócio criado no mesmo dia da data início",
  {
    rules: [baseRule({ condicao_data_criacao_operador: "antes_de", condicao_data_criacao_inicio: "2026-12-01" })],
    dataCriacao: "2026-12-01T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "antes_de funciona sem data fim preenchida",
  {
    rules: [
      baseRule({
        condicao_data_criacao_operador: "antes_de",
        condicao_data_criacao_inicio: "2026-12-01",
        condicao_data_criacao_fim: "",
      }),
    ],
    dataCriacao: "2026-11-01T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "depois_de libera negócio criado depois da data início e ignora data fim vazia",
  {
    rules: [
      baseRule({
        condicao_data_criacao_operador: "depois_de",
        condicao_data_criacao_inicio: "2026-11-30",
        condicao_data_criacao_fim: "",
      }),
    ],
    dataCriacao: "2026-12-01T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "depois_de bloqueia negócio criado antes da data início",
  {
    rules: [baseRule({ condicao_data_criacao_operador: "depois_de", condicao_data_criacao_inicio: "2026-11-30" })],
    dataCriacao: "2026-11-29T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "entre respeita as duas datas, inclusive nos extremos",
  {
    rules: [
      baseRule({
        condicao_data_criacao_operador: "entre",
        condicao_data_criacao_inicio: "2026-11-01",
        condicao_data_criacao_fim: "2026-11-30",
      }),
    ],
    dataCriacao: "2026-11-30T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "entre bloqueia negócio criado depois da data fim",
  {
    rules: [
      baseRule({
        condicao_data_criacao_operador: "entre",
        condicao_data_criacao_inicio: "2026-11-01",
        condicao_data_criacao_fim: "2026-11-30",
      }),
    ],
    dataCriacao: "2026-12-01T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "entre com data fim vazia vale como a partir da data início",
  {
    rules: [
      baseRule({
        condicao_data_criacao_operador: "entre",
        condicao_data_criacao_inicio: "2026-11-01",
        condicao_data_criacao_fim: "",
      }),
    ],
    dataCriacao: "2026-12-05T15:00:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "operador de data sem data início não libera o desconto",
  {
    rules: [baseRule({ condicao_data_criacao_operador: "antes_de", condicao_data_criacao_inicio: "" })],
    dataCriacao: "2026-11-30T15:00:00.000Z",
  },
  (r) => {
    assert.deepStrictEqual(values(r), []);
    assert.ok(r.trace.some((line) => line.includes("data de criação")));
  },
);
run(
  "data de criação usa o dia do calendário de São Paulo, não o dia UTC",
  {
    rules: [baseRule({ condicao_data_criacao_operador: "antes_de", condicao_data_criacao_inicio: "2026-12-01" })],
    // 01/12 01:30 UTC = 30/11 22:30 em America/Sao_Paulo
    dataCriacao: "2026-12-01T01:30:00.000Z",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run("toLocalDateOnly converte datetime UTC para o dia local", {}, () => {
  assert.strictEqual(toLocalDateOnly("2026-12-01T01:30:00.000Z"), "2026-11-30");
  assert.strictEqual(toLocalDateOnly("2026-12-01T03:30:00.000Z"), "2026-12-01");
  assert.strictEqual(toLocalDateOnly("2026-11-30"), "2026-11-30");
  assert.strictEqual(toLocalDateOnly(""), null);
});
run("evaluateCreationDate devolve null sem operador", {}, () => {
  assert.strictEqual(evaluateCreationDate("", "2026-01-01", "", "2026-06-01"), null);
  assert.strictEqual(evaluateCreationDate("entre", "2026-01-01", "", "2026-06-01"), true);
  assert.strictEqual(evaluateCreationDate("entre", "2026-01-01", "", "2025-12-31"), false);
});

// 16. Tag do negócio (a regra guarda o ID interno da tag em hs_tag_ids)
const TAGS_DO_NEGOCIO = ["29992415"];

run(
  "tag vazia não restringe",
  { rules: [baseRule({ tag_do_negocio: "" })], tagsDoNegocio: TAGS_DO_NEGOCIO },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "tag do negócio casa pelo ID",
  { rules: [baseRule({ tag_do_negocio: "29992415" })], tagsDoNegocio: TAGS_DO_NEGOCIO },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "basta uma tag do negócio bater com a regra",
  {
    rules: [baseRule({ tag_do_negocio: "29992415" })],
    tagsDoNegocio: ["24046677", "29992415"],
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "várias tags na regra casam por qualquer uma",
  {
    rules: [baseRule({ tag_do_negocio: "24046677;29992415" })],
    tagsDoNegocio: ["29992415"],
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "tag do negócio sem correspondência bloqueia o desconto",
  {
    rules: [baseRule({ tag_do_negocio: "29992415" })],
    tagsDoNegocio: ["24046677"],
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "negócio sem tag não casa com critério de tag",
  { rules: [baseRule({ tag_do_negocio: "29992415" })], tagsDoNegocio: [] },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "critério de tag combina com E com os demais critérios",
  {
    rules: [baseRule({ tag_do_negocio: "29992415", turma: "ADM11262M" })],
    tagsDoNegocio: TAGS_DO_NEGOCIO,
    turma: "OUTRA",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "trace mostra a data de criação e as tags do negócio",
  { rules: [baseRule()], tagsDoNegocio: TAGS_DO_NEGOCIO, dataCriacao: "2026-11-30T15:00:00.000Z" },
  (r) => {
    assert.ok(r.trace.some((line) => line.includes("criado=[2026-11-30]")));
    assert.ok(r.trace.some((line) => line.includes("tags=[29992415]")));
  },
);
run("matchDealTag compara IDs e ignora espaço", {}, () => {
  assert.deepStrictEqual(matchDealTag("", TAGS_DO_NEGOCIO), { applies: false, matched: true });
  assert.deepStrictEqual(matchDealTag("29992415", TAGS_DO_NEGOCIO), { applies: true, matched: true });
  assert.deepStrictEqual(matchDealTag(" 29992415 ", TAGS_DO_NEGOCIO), { applies: true, matched: true });
  assert.deepStrictEqual(matchDealTag("24046677", TAGS_DO_NEGOCIO), { applies: true, matched: false });
});

// 13. Turma agrupada: a regra aponta o grupo, o negocio traz a turma filha
run(
  "regra por turma agrupada casa com turma filha do grupo",
  {
    rules: [baseRule({ turma_agrupada: "RECFSBRA043" })],
    turma: "RECFSGYN043",
    turmaAgrupada: "RECFSBRA043",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "regra por turma agrupada casa com outra filha do mesmo grupo",
  {
    rules: [baseRule({ turma_agrupada: "RECFSBRA043" })],
    turma: "RECFSBSB043",
    turmaAgrupada: "RECFSBRA043",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "regra por turma agrupada nao casa com grupo diferente",
  {
    rules: [baseRule({ turma_agrupada: "RECFSBRA043" })],
    turma: "RECAPGYN005",
    turmaAgrupada: "RECAPBRA005",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "negocio sem turma agrupada nao casa com regra de grupo",
  {
    rules: [baseRule({ turma_agrupada: "RECFSBRA043" })],
    turma: "RECFSGYN043",
    turmaAgrupada: null,
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "turma especifica continua casando (retrocompatibilidade)",
  { rules: [baseRule({ turma: "ADM11262M" })], turma: "ADM11262M", turmaAgrupada: "ADMBRA262" },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma e grupo na regra somam em OU e casam pela turma",
  {
    rules: [baseRule({ turma: "RECFSGYN043", turma_agrupada: "RECAPBRA005" })],
    turma: "RECFSGYN043",
    turmaAgrupada: "RECFSBRA043",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma e grupo na regra somam em OU e casam pelo grupo",
  {
    rules: [baseRule({ turma: "RECFSGYN043", turma_agrupada: "RECFSBRA043" })],
    turma: "RECFSBSB043",
    turmaAgrupada: "RECFSBRA043",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma e grupo na regra nao casam quando nenhum dos dois bate",
  {
    rules: [baseRule({ turma: "RECFSGYN043", turma_agrupada: "RECFSBRA043" })],
    turma: "REGCAGYN015",
    turmaAgrupada: "REGCABRA015",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "grupo multivalorado casa pelo segundo valor",
  {
    rules: [baseRule({ turma_agrupada: "RECAPBRA005;RECFSBRA043" })],
    turma: "RECFSBSB043",
    turmaAgrupada: "RECFSBRA043",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "grupo casa ignorando caixa e espaco",
  {
    rules: [baseRule({ turma_agrupada: " recfsbra043 " })],
    turma: "RECFSGYN043",
    turmaAgrupada: "RECFSBRA043",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "curinga no grupo nao restringe",
  {
    rules: [baseRule({ turma_agrupada: "Todas as opções" })],
    turma: "RECFSGYN043",
    turmaAgrupada: null,
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "curinga na turma desliga o criterio mesmo com grupo preenchido",
  {
    rules: [baseRule({ turma: "Todas as opções", turma_agrupada: "RECFSBRA043" })],
    turma: "REGCAGYN015",
    turmaAgrupada: "REGCABRA015",
  },
  (r) => assert.deepStrictEqual(values(r), ["CAT_TESTE"]),
);
run(
  "turma agrupada combina com E com os demais criterios",
  {
    rules: [baseRule({ turma_agrupada: "RECFSBRA043", forma_pagamento: "PIX" })],
    turma: "RECFSGYN043",
    turmaAgrupada: "RECFSBRA043",
    formaPagamento: "BOLETO",
  },
  (r) => assert.deepStrictEqual(values(r), []),
);
run(
  "trace mostra a turma agrupada do negocio",
  {
    rules: [baseRule({ turma_agrupada: "RECFSBRA043" })],
    turma: "RECFSGYN043",
    turmaAgrupada: "RECFSBRA043",
  },
  (r) => assert.ok(r.trace.some((line) => line.includes("agrupada=[RECFSBRA043]"))),
);
run(
  "trace mostra turma e grupo da regra quando o criterio derruba",
  {
    rules: [baseRule({ turma: "RECFSGYN043", turma_agrupada: "RECFSBRA043" })],
    turma: "REGCAGYN015",
    turmaAgrupada: "REGCABRA015",
  },
  (r) => {
    const linha = r.trace.find((line) => line.includes("ignorada (turma)"));
    assert.ok(linha, "trace sem a linha de turma ignorada");
    assert.ok(linha.includes("RECFSGYN043 | RECFSBRA043"));
  },
);
run("matchTurma soma turma e grupo em OU", {}, () => {
  assert.deepStrictEqual(matchTurma("", "", "RECFSGYN043", "RECFSBRA043"), {
    applies: false,
    matched: true,
  });
  assert.deepStrictEqual(matchTurma("RECFSGYN043", "", "RECFSGYN043", "RECFSBRA043"), {
    applies: true,
    matched: true,
  });
  assert.deepStrictEqual(matchTurma("", "RECFSBRA043", "RECFSBSB043", "RECFSBRA043"), {
    applies: true,
    matched: true,
  });
  assert.deepStrictEqual(matchTurma("REGCAGYN015", "RECAPBRA005", "RECFSGYN043", "RECFSBRA043"), {
    applies: true,
    matched: false,
  });
  assert.deepStrictEqual(matchTurma("", "RECFSBRA043", "RECFSGYN043", null), {
    applies: true,
    matched: false,
  });
});
run("normalizeTurmaAgrupada trata FALSE e vazio como ausencia de grupo", {}, () => {
  assert.strictEqual(normalizeTurmaAgrupada("RECFSBRA043"), "RECFSBRA043");
  assert.strictEqual(normalizeTurmaAgrupada(" RECFSBRA043 "), "RECFSBRA043");
  assert.strictEqual(normalizeTurmaAgrupada("FALSE"), null);
  assert.strictEqual(normalizeTurmaAgrupada("false"), null);
  assert.strictEqual(normalizeTurmaAgrupada(""), null);
  assert.strictEqual(normalizeTurmaAgrupada(null), null);
  assert.strictEqual(normalizeTurmaAgrupada(undefined), null);
});

console.log(`\n${passed} testes do motor de descontos do objeto passaram.`);
