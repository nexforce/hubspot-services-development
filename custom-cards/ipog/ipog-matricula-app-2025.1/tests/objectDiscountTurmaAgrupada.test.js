/**
 * Testes da leitura da turma agrupada e do ponto de entrada do motor.
 * Execução: node tests/objectDiscountTurmaAgrupada.test.js (a partir da raiz do projeto do card).
 *
 * O axios é substituído no cache de módulos antes de o motor ser carregado, para que nenhuma
 * chamada real aconteça. Sem dependências: usa apenas o módulo assert do Node.
 */
const assert = require("assert");
const path = require("path");

let chamadas = [];
let respostaTurma = { results: [] };
let respostaDeal = { properties: {} };
let respostaDescontos = { results: [] };
let erroTurma = null;
let erroDeal = null;

const fakeAxios = async (config) => {
  chamadas.push(config);
  if (config.url.includes("/objects/deals/")) {
    if (erroDeal) throw erroDeal;
    return { data: respostaDeal };
  }
  if (config.url.includes("/search")) {
    if (config.url.includes("2-61647973")) {
      if (erroTurma) throw erroTurma;
      return { data: respostaTurma };
    }
    return { data: respostaDescontos };
  }
  throw new Error(`URL inesperada no teste: ${config.url}`);
};

const axiosPath = require.resolve("../src/app/functions/node_modules/axios");
require.cache[axiosPath] = {
  id: axiosPath,
  filename: axiosPath,
  loaded: true,
  exports: fakeAxios,
};

const {
  fetchTurmaAgrupada,
  evaluateObjectDiscounts,
  main,
} = require("../src/app/functions/evaluateObjectDiscounts");

const values = (result) => result.categories.map((item) => item.value);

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
async function run(name, assertFn) {
  chamadas = [];
  erroTurma = null;
  erroDeal = null;
  await assertFn();
  passed += 1;
  console.log(`ok - ${name}`);
}

const headers = { Authorization: "Bearer teste", "Content-Type": "application/json" };

(async () => {
  await run("sem codigo de turma nao chama a API", async () => {
    const grupo = await fetchTurmaAgrupada(headers, "2-61647973", "");
    assert.strictEqual(grupo, null);
    assert.strictEqual(chamadas.length, 0);
  });

  await run("sem objectTypeId da turma nao chama a API", async () => {
    const grupo = await fetchTurmaAgrupada(headers, "", "RECFSGYN043");
    assert.strictEqual(grupo, null);
    assert.strictEqual(chamadas.length, 0);
  });

  await run("le a turma agrupada da turma filha", async () => {
    respostaTurma = {
      results: [
        { id: "1", properties: { nome_da_turma: "RECFSGYN043", turmaagrupada: "RECFSBRA043" } },
      ],
    };
    const grupo = await fetchTurmaAgrupada(headers, "2-61647973", "RECFSGYN043");
    assert.strictEqual(grupo, "RECFSBRA043");
    assert.strictEqual(chamadas.length, 1);
    const pedido = chamadas[0];
    assert.ok(pedido.url.endsWith("/crm/v3/objects/2-61647973/search"));
    assert.deepStrictEqual(pedido.data.filterGroups[0].filters[0], {
      propertyName: "nome_da_turma",
      operator: "EQ",
      value: "RECFSGYN043",
    });
    assert.ok(pedido.data.properties.includes("turmaagrupada"));
    assert.strictEqual(pedido.data.limit, 1);
  });

  await run("FALSE na origem vira ausencia de grupo", async () => {
    respostaTurma = {
      results: [{ id: "1", properties: { nome_da_turma: "REABISAL017", turmaagrupada: "FALSE" } }],
    };
    const grupo = await fetchTurmaAgrupada(headers, "2-61647973", "REABISAL017");
    assert.strictEqual(grupo, null);
  });

  await run("turma sem registro devolve null", async () => {
    respostaTurma = { results: [] };
    const grupo = await fetchTurmaAgrupada(headers, "2-61647973", "NAOEXISTE001");
    assert.strictEqual(grupo, null);
  });

  await run("erro HTTP nao propaga e devolve null", async () => {
    erroTurma = { response: { status: 400, data: { message: "propriedade invalida" } } };
    const warnOriginal = console.warn;
    console.warn = () => {};
    try {
      const grupo = await fetchTurmaAgrupada(headers, "2-61647973", "RECFSGYN043");
      assert.strictEqual(grupo, null);
    } finally {
      console.warn = warnOriginal;
    }
  });

  await run("main resolve o grupo e libera a regra", async () => {
    process.env.HUBSPOT_API_KEY = "teste";
    respostaDeal = {
      properties: { turma: "RECFSGYN043", forma_pagamento: "", createdate: "2026-05-25T12:00:00.000Z" },
    };
    respostaDescontos = { results: [{ id: "10", properties: baseRule({ turma_agrupada: "RECFSBRA043" }) }] };
    respostaTurma = {
      results: [{ id: "1", properties: { nome_da_turma: "RECFSGYN043", turmaagrupada: "RECFSBRA043" } }],
    };

    const resposta = await main({
      parameters: {
        dealId: "123",
        discountsObjectId: "2-70555261",
        turmasObjectId: "2-61647973",
        formaPagamento: "PIX",
        portalId: "51406295",
      },
    });
    assert.strictEqual(resposta.status, "SUCCESS");
    assert.deepStrictEqual(
      resposta.response.categories.map((item) => item.value),
      ["CAT_TESTE"],
    );
    const buscaTurma = chamadas.filter((c) => c.url.includes("2-61647973"));
    assert.strictEqual(buscaTurma.length, 1, "deveria consultar a turma uma vez");
  });

  await run("main nao consulta a turma quando nenhuma regra usa o grupo", async () => {
    process.env.HUBSPOT_API_KEY = "teste";
    respostaDeal = { properties: { turma: "RECFSGYN043" } };
    respostaDescontos = { results: [{ id: "10", properties: baseRule() }] };

    const resposta = await main({
      parameters: {
        dealId: "123",
        discountsObjectId: "2-70555261",
        turmasObjectId: "2-61647973",
        portalId: "51406295",
      },
    });
    assert.strictEqual(resposta.status, "SUCCESS");
    const buscaTurma = chamadas.filter((c) => c.url.includes("2-61647973"));
    assert.strictEqual(buscaTurma.length, 0, "nao deveria consultar a turma");
  });

  await run("main sem turmasObjectId nao quebra e nao libera regra de grupo", async () => {
    process.env.HUBSPOT_API_KEY = "teste";
    respostaDeal = { properties: { turma: "RECFSGYN043" } };
    respostaDescontos = { results: [{ id: "10", properties: baseRule({ turma_agrupada: "RECFSBRA043" }) }] };

    const resposta = await main({
      parameters: { dealId: "123", discountsObjectId: "2-70555261", portalId: "51406295" },
    });
    assert.strictEqual(resposta.status, "SUCCESS");
    assert.deepStrictEqual(resposta.response.categories, []);
    assert.strictEqual(
      chamadas.filter((c) => c.url.includes("2-61647973")).length,
      0,
      "sem objectTypeId nao ha consulta",
    );
  });

  await run("regra de grupo nao derruba os demais criterios quando a leitura falha", async () => {
    erroTurma = { response: { status: 500, data: {} } };
    const resultado = evaluateObjectDiscounts({
      rules: [baseRule({ turma_agrupada: "RECFSBRA043" }), baseRule({ categoria_sei: "OUTRA" })],
      turma: "RECFSGYN043",
      turmaAgrupada: null,
      referencia: "2026-12-04",
    });
    assert.deepStrictEqual(values(resultado), ["OUTRA"]);
  });

  console.log(`\n${passed} testes da turma agrupada passaram.`);
})().catch((error) => {
  console.error("FALHOU:", error.message);
  process.exit(1);
});
