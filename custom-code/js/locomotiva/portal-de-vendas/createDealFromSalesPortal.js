/*
 Custom code de ação de workflow baseado em contato, cliente Locomotiva.
 Ação de criação (4b) da parte 2 da integração (Portal de Vendas → HubSpot). Roda só
 no ramo "o negócio é novo" de um branch nativo do workflow, depois da ação
 resolveDealFromSalesPortal.js: cria a empresa quando ela ainda não existir no
 HubSpot, completa o contato inscrito no workflow com o UUID e o responsável do
 portal, cria o negócio e associa negócio, empresa e contato entre si. Decisões
 registradas no entendimento da parte 2, documento "Locomotiva: entendimento da
 integração Portal de Vendas → HubSpot".
 Gatilho: ramo "negocioExiste = false" do workflow de contato, depois da ação
 resolveDealFromSalesPortal.js. O contato inscrito no workflow é o próprio objeto do
 evento (não precisa de input field para ele). Configure nesta ação os input fields
 uuidNegocio, tituloPortal, valorPortal, probabilidadePortal, previsaoFechamentoPortal,
 funilIdPortal, etapaIdPortal, responsavelIdPortal, contatoIdPortal, empresaIdPortal,
 situacaoPortal e camposExtrasPortal, todos mapeados para os output fields de mesmo nome dessa ação anterior.
 Secrets usadas:
   UF_CONNECT_TOKEN: token de integração do CRM do UF Connect (mesma secret da
     parte 1, createDealOnSalesPortal.js).
   HUBSPOT_TOKEN_PORTAL_VENDAS: private app do HubSpot com leitura e escrita de
     negócios, contatos e empresas (mesma secret da parte 1).
 Ambiente: troque AMBIENTE_ATIVO para 'producao' só depois de preencher o bloco de
 produção em AMBIENTES e o mapa de vendedores em MAPA_VENDEDORES.
 */
const axios = require("axios");

const AMBIENTE_ATIVO = "homologacao";

/*
 Mesmo dicionário de createDealOnSalesPortal.js (parte 1), lido no sentido contrário
 (UUID do portal para ID do HubSpot). Precisa ficar igual nos três scripts desta
 pasta que o usam: cada um é colado isoladamente no HubSpot, sem import entre eles.
 */
const AMBIENTES = {
  homologacao: {
    ufConnectBaseUrl: "https://api-homolog.ufconnect.com.br/api/integracoes/crm/v1",
    // Nome interno das opções de probabilidade_de_fechamento_customizada: "50" na conta de teste.
    prefixoOpcaoProbabilidade: "",
    pipelines: {
      // Aquisição de Receita
      default: {
        ufFunilId: "5cfe63d1-5ccf-4a69-a6b9-a4bac1bca7c4",
        etapas: {
          1376145503: "e162f106-a7c3-45e3-a5ea-332379590c02", // Não contatado
          1376145504: "01070fec-288c-4943-aeff-ea9e9a458093", // Contatado
          1290215507: "2a5de2c4-1549-4792-a13c-faf0840801e3", // Reunião agendada
          1290215508: "5d80669b-e65c-496d-83f3-93a9db06485e", // Reunião concluída
          1290224744: "bbea4227-cc63-443e-8dfc-d89a7fdd1349", // Oportunidade
          1290215504: "7c454c6a-1ec1-496c-8de4-bb9afcb4c317", // Negociação
          contractsent: "a3634189-5d24-476a-9fab-96c9031a71ac", // Fechamento
          1308387863: "5aab6d37-1822-4184-91af-3189dec73471", // Aprovação do Financeiro
          closedwon: "1292155d-b25c-45c3-a9bd-f33c7d1d27a8", // Ganho
          closedlost: "f91157a2-c10a-4ecd-bd49-2a0a5fc11c1e", // Perda
        },
      },
    },
  },
  producao: {
    ufConnectBaseUrl: "",
    // Nome interno das opções de probabilidade_de_fechamento_customizada: "p_50" na produção.
    prefixoOpcaoProbabilidade: "p_",
    pipelines: {
      default: {
        ufFunilId: "",
        etapas: {},
      },
    },
  },
};

/*
 Código de vendedor do Portal de Vendas → ID do owner no HubSpot, por ambiente. Nunca
 guarda e-mail (decisão registrada no entendimento da parte 2). Gerado cruzando a
 planilha SA3 de vendedores do portal com a API de owners de cada conta em 14/12/2026
 (homologação em 8/12/2026); vendedor que
 ganhar owner no HubSpot depois dessa data cai no owner padrão até alguém acrescentar
 a linha dele aqui. Precisa ficar igual ao mapa de syncDealFromSalesPortal.js.
 responsavelId vem do portal como texto com zero à esquerda (6 dígitos, ex. "000126").
 A chave aqui precisa ser esse texto exato, entre aspas: "126" nunca bate com "000126".
 */
const MAPA_VENDEDORES = {
  homologacao: {
    ownerPadrao: "80323987", // Jorge (ID 80323987)
    vendedores: {
      "000126": "106561208", // domínio userfunction.com.br
    },
  },
  producao: {
    ownerPadrao: "93240718", // João (ID 93240718)
    // 43 dos 119 vendedores da planilha SA3 têm owner ativo na conta (o Leopoldo tem dois
    // códigos); os outros 76 caem no owner padrão. 000009 e 000013 foram ligados por nome,
    // porque o e-mail da planilha não é o do owner.
    vendedores: {
      "000002": "88776639",
      "000003": "88776725",
      "000004": "88776730",
      "000005": "88776723",
      "000009": "88776724", // e-mail da planilha difere do owner; confirmado pelo operador
      "000011": "88776751",
      "000013": "88776753", // e-mail da planilha difere do owner; confirmado pelo operador
      "000016": "88776736",
      "000017": "88776762",
      "000018": "88776749",
      "000019": "88776728",
      "000021": "88776717",
      "000022": "88776759",
      "000026": "88776726",
      "000029": "88776744",
      "000037": "88776750",
      "000058": "88776721",
      "000070": "88776742",
      "000072": "88776741",
      "000073": "88776735",
      "000074": "88776758",
      "000076": "88776733",
      "000088": "88776763",
      "000089": "88776756",
      "000090": "88776715",
      "000091": "92958522",
      "000094": "88776752",
      "000096": "88776755",
      "000100": "88776722",
      "000102": "88776718",
      "000107": "88776738",
      "000108": "88776734",
      "000110": "88776747",
      "000113": "88776729",
      "000119": "88776716",
      "000121": "88776743",
      "000122": "88776761",
      "000123": "88776739",
      "000126": "103650338",
      "000127": "88776734",
      "000128": "88776746",
      "000130": "88776731",
      "000131": "103650339",
    },
  },
};

const HUBSPOT_BASE_URL = "https://api.hubapi.com";
const PROPRIEDADE_ID_PORTAL = "id_do_portal_de_vendas";
// Probabilidade de fechamento do negócio no HubSpot: lista de seleção com as mesmas opções
// fixas do portal (0, 5, 20, 50, 70, 90 e 100). O nome interno de cada opção é o número com
// o prefixo do ambiente (prefixoOpcaoProbabilidade em AMBIENTES): "p_50" na produção, "50"
// na conta de teste.
const PROPRIEDADE_PROBABILIDADE = "probabilidade_de_fechamento_customizada";
const OPCOES_PROBABILIDADE = [0, 5, 20, 50, 70, 90, 100];
const TIMEOUT_REQUISICAO_MS = 8000;
const PRIMARY_COMPANY_ASSOCIATION_TYPE_ID = 5; // deal → empresa principal (mesmo valor da parte 1)

/*
 Campos extras do negócio: campo do portal (bloco camposExtras) ↔ propriedade de negócio
 do HubSpot, conforme a planilha de de-para da Locomotiva. Tipos:
   lista: seleção única; o valor é o nome interno da opção, igual no HubSpot e no portal.
   listaMultipla: caixas de seleção no HubSpot, seleção única no portal; vai só a
     primeira opção marcada.
   texto, numero (volume, texto livre no HubSpot), data (AAAA-MM-DD).
 Precisa ficar igual nos três scripts desta pasta que o usam: createDealOnSalesPortal.js,
 syncDealFromSalesPortal.js e createDealFromSalesPortal.js.
 */
const CAMPOS_EXTRAS_NEGOCIO = [
  { campoPortal: "cr6_dealtp", propriedade: "dealtype", tipo: "lista" },
  { campoPortal: "cr6_rotulo", propriedade: "rotulo_do_negocio", tipo: "lista" },
  { campoPortal: "cr6_segatu", propriedade: "segmento_de_industria_lista", tipo: "lista" },
  { campoPortal: "cr6_portcl", propriedade: "porte_do_cliente", tipo: "lista" },
  { campoPortal: "cr6_notas", propriedade: "lembretes_principais", tipo: "texto" },
  { campoPortal: "cr6_arecon", propriedade: "area_do_contato", tipo: "lista" },
  { campoPortal: "cr6_priori", propriedade: "prioridade_da_negocio", tipo: "lista" },
  { campoPortal: "cr6_fampro", propriedade: "familia_do_produto", tipo: "listaMultipla" },
  { campoPortal: "cr6_marca", propriedade: "marca_do_produto", tipo: "listaMultipla" },
  { campoPortal: "cr6_prazpg", propriedade: "frequencia_de_pagamento", tipo: "lista" },
  { campoPortal: "cr6_um", propriedade: "unidade_de_medida", tipo: "listaMultipla" },
  { campoPortal: "cr6_volume", propriedade: "volume", tipo: "numero" },
  { campoPortal: "cr6_tpfret", propriedade: "tipo_de_frete", tipo: "lista" },
  { campoPortal: "cr6_iderp", propriedade: "id_pedido_protheus", tipo: "texto" },
  { campoPortal: "cr6_pgzfin", propriedade: "prazo_de_pagamento_final", tipo: "lista" },
  { campoPortal: "cr6_aprofi", propriedade: "aprovacao_do_financeiro", tipo: "lista" },
  { campoPortal: "cr6_dtganh", propriedade: "data_de_fechamento", tipo: "data" },
  { campoPortal: "cr6_dtentr", propriedade: "data_de_entrega", tipo: "data" },
  { campoPortal: "cr6_mtvper", propriedade: "motivo_de_perda_lista", tipo: "lista" },
  { campoPortal: "cr6_dtperd", propriedade: "data_de_perda", tipo: "data" },
  { campoPortal: "cr6_statpd", propriedade: "status_do_pedido", tipo: "texto" },
  { campoPortal: "cr6_coderp", propriedade: "codigo_protheus", tipo: "texto" },
];

// Campo situacao do portal (fora de camposExtras) → status_do_negocio no HubSpot.
const PROPRIEDADE_STATUS_NEGOCIO = "status_do_negocio";
const SITUACAO_PORTAL_PARA_HUBSPOT = { aberto: "Open", ganho: "Won", perdido: "Lost" };

// Erro de validação de dados: interrompe o fluxo com uma mensagem legível no workflow.
class ErroDeValidacao extends Error {}

function validarConfiguracaoDoAmbiente() {
  const ambiente = AMBIENTES[AMBIENTE_ATIVO];
  const mapaVendedores = MAPA_VENDEDORES[AMBIENTE_ATIVO];
  if (!ambiente || !mapaVendedores) {
    throw new ErroDeValidacao(`Ambiente "${AMBIENTE_ATIVO}" não existe em AMBIENTES ou MAPA_VENDEDORES.`);
  }
  if (!ambiente.ufConnectBaseUrl) {
    throw new ErroDeValidacao(`Ambiente "${AMBIENTE_ATIVO}" sem ufConnectBaseUrl preenchida.`);
  }
  if (!mapaVendedores.ownerPadrao) {
    throw new ErroDeValidacao(`Ambiente "${AMBIENTE_ATIVO}" sem ownerPadrao em MAPA_VENDEDORES.`);
  }
  return { ambiente, mapaVendedores };
}

function textoOuVazio(valor) {
  return typeof valor === "string" ? valor.trim() : "";
}

function descreverErroHttp(error, origem) {
  if (error instanceof ErroDeValidacao) return error.message;
  const status = error.response?.status;
  const erroDoPortal = error.response?.data?.error;
  if (erroDoPortal) {
    const campo = erroDoPortal.details?.campo ? ` (campo ${erroDoPortal.details.campo})` : "";
    return `${origem} HTTP ${status} ${erroDoPortal.code}: ${erroDoPortal.message}${campo}. requestId ${erroDoPortal.requestId}`;
  }
  const tipoDaResposta = String(error.response?.headers?.["content-type"] || "");
  if (tipoDaResposta.includes("text/html")) {
    return `${origem} HTTP ${status}: o endereço respondeu com uma página HTML, não com a API. Confira ufConnectBaseUrl.`;
  }
  const mensagemHubspot = error.response?.data?.message;
  if (status) return `${origem} HTTP ${status}: ${mensagemHubspot || error.message}`;
  return `${origem}: ${error.message}`;
}

function responderAoWorkflow(callback, resultado) {
  if (typeof callback === "function") callback(resultado);
  return resultado;
}

function criarClienteHubspot(token) {
  return axios.create({
    baseURL: HUBSPOT_BASE_URL,
    timeout: TIMEOUT_REQUISICAO_MS,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
  });
}

function criarClientePortal(baseUrl, token) {
  return axios.create({
    baseURL: baseUrl,
    timeout: TIMEOUT_REQUISICAO_MS,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
  });
}

/*
 Acha o pipeline e a etapa do HubSpot a partir dos UUIDs do portal, varrendo
 AMBIENTES (mesma lógica inversa em todos os scripts desta pasta que a usam).
 */
function resolverPipelineEEtapa(ambiente, funilIdPortal, etapaIdPortal) {
  for (const [pipelineId, pipeline] of Object.entries(ambiente.pipelines)) {
    if (pipeline.ufFunilId !== funilIdPortal) continue;
    for (const [dealstageId, ufEtapaId] of Object.entries(pipeline.etapas)) {
      if (ufEtapaId === etapaIdPortal) return { pipelineId, dealstageId };
    }
  }
  return null;
}

// Código vazio ou fora do mapa: usa o owner padrão do ambiente.
function resolverOwner(mapaVendedores, codigoVendedor) {
  const codigo = textoOuVazio(String(codigoVendedor ?? ""));
  const ownerMapeado = codigo ? mapaVendedores.vendedores[codigo] : undefined;
  return ownerMapeado || mapaVendedores.ownerPadrao;
}

/*
 Normaliza telefone do portal para o formato completo que o HubSpot espera: DDI
 (55, padrão Brasil) + DDD + 9 (celular) + número local. Mesma regra de
 syncDealFromSalesPortal.js (precisa ficar igual nos dois): sem DDD no número, não
 há como recuperá-lo só a partir do telefone (não existe outro campo com DDD ou
 cidade), então envia como veio do portal, sem tentar completar. Com DDD: adiciona
 o DDI se faltar, e insere o 9 em número local de 8 dígitos que comece em 6 a 9
 (padrão de celular antigo, de antes da nona casa obrigatória); número local
 começando em 2 a 5 é fixo e fica como está.
 */
function normalizarTelefonePortal(telefonePortal) {
  const bruto = textoOuVazio(telefonePortal);
  if (!bruto) return "";
  const digitos = bruto.replace(/\D/g, "");

  let semDdi = digitos;
  if (digitos.length >= 12 && digitos.startsWith("55")) {
    semDdi = digitos.slice(2);
  }

  if (semDdi.length === 8 || semDdi.length === 9) {
    console.log(`Telefone "${bruto}": sem DDD reconhecível, enviado como veio do portal.`);
    return bruto;
  }

  if (semDdi.length === 10) {
    const ddd = semDdi.slice(0, 2);
    const local = semDdi.slice(2);
    if (/^[6-9]/.test(local)) semDdi = `${ddd}9${local}`;
  }

  if (semDdi.length !== 10 && semDdi.length !== 11) {
    console.log(`Telefone "${bruto}": formato não reconhecido, enviado como veio do portal.`);
    return bruto;
  }

  return `55${semDdi}`;
}

function converterValorDoPortal(valorPortal) {
  const texto = textoOuVazio(String(valorPortal ?? ""));
  if (!texto) return null;
  const numero = Number(texto);
  if (!Number.isFinite(numero)) throw new ErroDeValidacao(`Valor do negócio no portal inválido: "${texto}".`);
  return String(numero);
}

// O portal guarda a probabilidade de 0 a 100 como texto ("50.00"); no HubSpot ela vira a opção
// de PROPRIEDADE_PROBABILIDADE com o prefixo do ambiente ("p_50" na produção, "50" no teste).
// Valor fora das opções é recusado aqui, com mensagem clara, em vez de o HubSpot recusar o
// negócio inteiro.
function converterProbabilidadeDoPortal(probabilidadePortal, ambiente) {
  const texto = textoOuVazio(String(probabilidadePortal ?? ""));
  if (!texto) return null;
  const numero = Number(texto);
  if (!OPCOES_PROBABILIDADE.includes(numero)) {
    throw new ErroDeValidacao(
      `Probabilidade do negócio no portal fora das opções do HubSpot (${OPCOES_PROBABILIDADE.join(", ")}): "${texto}".`
    );
  }
  return `${ambiente.prefixoOpcaoProbabilidade}${numero}`;
}

function converterDataDoPortal(previsaoFechamentoPortal) {
  const texto = textoOuVazio(String(previsaoFechamentoPortal ?? ""));
  if (!texto) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(texto)) return texto;
  throw new ErroDeValidacao(`Previsão de fechamento do portal em formato desconhecido: "${texto}".`);
}

function lerCamposExtrasPortal(camposExtrasPortal) {
  const texto = textoOuVazio(camposExtrasPortal);
  if (!texto) return {};
  try {
    const camposExtras = JSON.parse(texto);
    return camposExtras && typeof camposExtras === "object" ? camposExtras : {};
  } catch (error) {
    throw new ErroDeValidacao("camposExtrasPortal não é um JSON válido: confira o mapeamento do input field.");
  }
}

/*
 Opções válidas das propriedades de lista, lidas do HubSpot a cada execução. Precisa do
 escopo crm.schemas.deals.read no private app; sem ele, segue sem validar e uma opção
 desconhecida faz o HubSpot recusar a gravação do negócio.
 */
async function buscarOpcoesDasListas(hubspot) {
  const nomes = CAMPOS_EXTRAS_NEGOCIO
    .filter((campo) => campo.tipo === "lista" || campo.tipo === "listaMultipla")
    .map((campo) => campo.propriedade)
    .concat(PROPRIEDADE_STATUS_NEGOCIO);
  try {
    const resposta = await hubspot.post("/crm/v3/properties/deals/batch/read", {
      archived: false,
      inputs: nomes.map((name) => ({ name })),
    });
    return new Map(
      (resposta.data.results || []).map((propriedade) => [
        propriedade.name,
        new Set((propriedade.options || []).map((opcao) => opcao.value)),
      ])
    );
  } catch (error) {
    if (error.response?.status === 403) {
      console.log("Sem permissão para ler as opções das listas (crm.schemas.deals.read); segue sem validar.");
      return null;
    }
    throw error;
  }
}

/*
 Converte a situação e os campos extras do portal em propriedades do negócio. Campo vazio
 no portal não apaga nada no HubSpot. Opção de lista ou data inválida é ignorada com
 aviso no log, sem parar a ação: o portal de homologação tem valores de teste soltos
 (ex. "asd", "1") que o HubSpot recusaria.
 */
function montarPropriedadesExtras(inputFields, opcoesDasListas) {
  const propriedades = {};
  const aceitaOpcao = (propriedade, valor) => !opcoesDasListas || Boolean(opcoesDasListas.get(propriedade)?.has(valor));

  const situacao = textoOuVazio(inputFields.situacaoPortal);
  const statusNegocio = SITUACAO_PORTAL_PARA_HUBSPOT[situacao];
  if (statusNegocio && aceitaOpcao(PROPRIEDADE_STATUS_NEGOCIO, statusNegocio)) {
    propriedades[PROPRIEDADE_STATUS_NEGOCIO] = statusNegocio;
  } else if (situacao) {
    console.log(`Situação "${situacao}" do portal sem status correspondente no HubSpot; ignorada.`);
  }

  const camposExtras = lerCamposExtrasPortal(inputFields.camposExtrasPortal);
  for (const { campoPortal, propriedade, tipo } of CAMPOS_EXTRAS_NEGOCIO) {
    const valor = textoOuVazio(String(camposExtras[campoPortal] ?? ""));
    if (!valor) continue;
    if ((tipo === "lista" || tipo === "listaMultipla") && !aceitaOpcao(propriedade, valor)) {
      console.log(`${campoPortal} = "${valor}" não é opção de ${propriedade} no HubSpot; ignorado.`);
      continue;
    }
    if (tipo === "data" && !/^\d{4}-\d{2}-\d{2}$/.test(valor)) {
      console.log(`${campoPortal} = "${valor}" não está no formato AAAA-MM-DD; ignorado.`);
      continue;
    }
    propriedades[propriedade] = valor;
  }
  return propriedades;
}

function montarPropriedadesNegocio(inputFields, uuidNegocio, ambiente, mapaVendedores) {
  const titulo = textoOuVazio(inputFields.tituloPortal);
  if (!titulo) throw new ErroDeValidacao("tituloPortal vazio: o negócio no portal está sem título.");

  const funilIdPortal = textoOuVazio(inputFields.funilIdPortal);
  const etapaIdPortal = textoOuVazio(inputFields.etapaIdPortal);
  const pipelineEEtapa = resolverPipelineEEtapa(ambiente, funilIdPortal, etapaIdPortal);
  if (!pipelineEEtapa) {
    throw new ErroDeValidacao(
      `Etapa "${etapaIdPortal}" do funil "${funilIdPortal}" não tem correspondência em AMBIENTES (${AMBIENTE_ATIVO}).`
    );
  }

  const propriedades = {
    dealname: titulo,
    pipeline: pipelineEEtapa.pipelineId,
    dealstage: pipelineEEtapa.dealstageId,
    hubspot_owner_id: resolverOwner(mapaVendedores, inputFields.responsavelIdPortal),
    [PROPRIEDADE_ID_PORTAL]: uuidNegocio,
  };
  const valor = converterValorDoPortal(inputFields.valorPortal);
  if (valor !== null) propriedades.amount = valor;
  const probabilidade = converterProbabilidadeDoPortal(inputFields.probabilidadePortal, ambiente);
  if (probabilidade !== null) propriedades[PROPRIEDADE_PROBABILIDADE] = probabilidade;
  const previsaoFechamento = converterDataDoPortal(inputFields.previsaoFechamentoPortal);
  if (previsaoFechamento !== null) propriedades.previsao_de_fechamento = previsaoFechamento;

  return propriedades;
}

// Único registro do HubSpot com esse UUID do portal, ou null.
async function buscarPorIdDoPortal(hubspot, tipoDeObjeto, uuidDoPortal) {
  const resposta = await hubspot.post(`/crm/v3/objects/${tipoDeObjeto}/search`, {
    filterGroups: [{ filters: [{ propertyName: PROPRIEDADE_ID_PORTAL, operator: "EQ", value: uuidDoPortal }] }],
    properties: ["hs_object_id"],
    limit: 1,
  });
  const resultados = resposta.data.results || [];
  return resultados.length > 0 ? String(resultados[0].id) : null;
}

async function buscarRegistroHubspot(hubspot, tipoDeObjeto, objetoId, propriedades) {
  const resposta = await hubspot.get(`/crm/v3/objects/${tipoDeObjeto}/${objetoId}`, {
    params: { properties: propriedades.join(",") },
  });
  return resposta.data.properties;
}

/*
 Sem empresaId no negócio do portal: segue sem empresa. Com empresaId: reaproveita a
 empresa já ligada a esse UUID no HubSpot, ou cria.
 */
async function garantirEmpresa({ hubspot, portal, empresaIdPortal }) {
  if (!empresaIdPortal) return null;

  const empresaExistente = await buscarPorIdDoPortal(hubspot, "companies", empresaIdPortal);
  if (empresaExistente) {
    console.log(`Empresa: já existe no HubSpot (${empresaExistente}), portal ${empresaIdPortal}.`);
    return empresaExistente;
  }

  const resposta = await portal.get(`/empresas/${empresaIdPortal}`);
  const empresaPortal = resposta.data?.data || {};
  const razaoSocial = textoOuVazio(empresaPortal.razaoSocial);
  if (!razaoSocial) {
    throw new ErroDeValidacao(`Empresa "${empresaIdPortal}" do portal sem razaoSocial (obrigatória no HubSpot como name).`);
  }
  const propriedades = { name: razaoSocial, [PROPRIEDADE_ID_PORTAL]: empresaIdPortal };
  const nomeFantasia = textoOuVazio(empresaPortal.nomeFantasia);
  if (nomeFantasia) propriedades.nome_fantasia = nomeFantasia;

  const criada = await hubspot.post("/crm/v3/objects/companies", { properties: propriedades });
  const empresaId = String(criada.data.id);
  console.log(`Empresa: criada no HubSpot (${empresaId}), portal ${empresaIdPortal}.`);
  return empresaId;
}

/*
 O contato já existe no HubSpot: é o inscrito no workflow. Grava o UUID do portal e
 aplica o responsável só na primeira execução. Se o contato já estiver ligado a outro
 UUID do portal, para com erro em vez de sobrescrever (o portal não permite um contato
 vinculado a dois contatos do HubSpot).
 */
async function completarContatoInscrito({ hubspot, portal, contatoId, contatoIdPortal, mapaVendedores }) {
  const propriedadesAtuais = await buscarRegistroHubspot(hubspot, "contacts", contatoId, [PROPRIEDADE_ID_PORTAL]);
  const uuidAtual = textoOuVazio(propriedadesAtuais[PROPRIEDADE_ID_PORTAL]);

  if (uuidAtual && uuidAtual !== contatoIdPortal) {
    throw new ErroDeValidacao(
      `Contato ${contatoId} já tem ${PROPRIEDADE_ID_PORTAL} "${uuidAtual}", diferente do contato "${contatoIdPortal}" deste negócio.`
    );
  }
  if (uuidAtual === contatoIdPortal) {
    console.log(`Contato ${contatoId}: já ligado ao portal (${contatoIdPortal}). Nada a fazer.`);
    return;
  }

  const resposta = await portal.get(`/contatos/${contatoIdPortal}`);
  const contatoPortal = resposta.data?.data || {};
  const propriedades = {
    [PROPRIEDADE_ID_PORTAL]: contatoIdPortal,
    hubspot_owner_id: resolverOwner(mapaVendedores, contatoPortal.responsavelId),
  };
  const nome = textoOuVazio(contatoPortal.nome);
  if (nome) propriedades.firstname = nome;
  const telefone = normalizarTelefonePortal(contatoPortal.telefone);
  if (telefone) propriedades.phone = telefone;
  const email = textoOuVazio(contatoPortal.email);
  if (email) propriedades.email = email;

  await hubspot.patch(`/crm/v3/objects/contacts/${contatoId}`, { properties: propriedades });
  console.log(`Contato ${contatoId}: ligado ao portal (${contatoIdPortal}), dados e responsável aplicados.`);
}

/*
 Associação rotulada (ex.: empresa principal do negócio), quando o tipo padrão não
 marca a associação da forma exigida.
 */
async function associarComTipo(hubspot, objetoOrigem, idOrigem, objetoDestino, idDestino, associationTypeId) {
  await hubspot.put(`/crm/v4/objects/${objetoOrigem}/${idOrigem}/associations/${objetoDestino}/${idDestino}`, [
    { associationCategory: "HUBSPOT_DEFINED", associationTypeId },
  ]);
}

// Associação padrão (sem rótulo) entre dois tipos de objeto.
async function associarPadrao(hubspot, objetoOrigem, idOrigem, objetoDestino, idDestino) {
  await hubspot.put(`/crm/v4/objects/${objetoOrigem}/${idOrigem}/associations/default/${objetoDestino}/${idDestino}`);
}

exports.main = async (event, callback) => {
  const contatoId = String(event.object.objectId);
  const inputFields = event.inputFields || {};
  const uuidNegocio = textoOuVazio(inputFields.uuidNegocio);
  const contatoIdPortal = textoOuVazio(inputFields.contatoIdPortal);
  const empresaIdPortal = textoOuVazio(inputFields.empresaIdPortal);
  let etapaAtual = "configuração";

  try {
    const { ambiente, mapaVendedores } = validarConfiguracaoDoAmbiente();
    const hubspotToken = process.env.HUBSPOT_TOKEN_PORTAL_VENDAS;
    const ufConnectToken = process.env.UF_CONNECT_TOKEN;
    if (!hubspotToken || !ufConnectToken) {
      throw new ErroDeValidacao("Secret HUBSPOT_TOKEN_PORTAL_VENDAS ou UF_CONNECT_TOKEN não configurada na ação.");
    }
    if (!uuidNegocio) {
      throw new ErroDeValidacao("uuidNegocio ausente: configure o input field mapeado para resolveDealFromSalesPortal.js.");
    }
    if (!contatoIdPortal) {
      throw new ErroDeValidacao("contatoIdPortal ausente: o negócio no portal está sem contato vinculado.");
    }

    const hubspot = criarClienteHubspot(hubspotToken);
    const portal = criarClientePortal(ambiente.ufConnectBaseUrl, ufConnectToken);
    console.log(`Negócio ${uuidNegocio}: início da criação (ambiente ${AMBIENTE_ATIVO}, contato ${contatoId}).`);

    /*
     Monta e valida tudo antes da primeira escrita, para não criar nada pela metade
     quando faltar um dado obrigatório (mesmo cuidado da parte 1).
     */
    etapaAtual = "montagem das propriedades do negócio";
    const propriedadesNegocio = montarPropriedadesNegocio(inputFields, uuidNegocio, ambiente, mapaVendedores);

    etapaAtual = "campos extras do negócio";
    const opcoesDasListas = await buscarOpcoesDasListas(hubspot);
    Object.assign(propriedadesNegocio, montarPropriedadesExtras(inputFields, opcoesDasListas));

    etapaAtual = "empresa no HubSpot";
    const empresaId = await garantirEmpresa({ hubspot, portal, empresaIdPortal });

    etapaAtual = "contato inscrito no HubSpot";
    await completarContatoInscrito({ hubspot, portal, contatoId, contatoIdPortal, mapaVendedores });

    etapaAtual = "criação do negócio no HubSpot";
    const negocioCriado = await hubspot.post("/crm/v3/objects/deals", { properties: propriedadesNegocio });
    const negocioId = String(negocioCriado.data.id);

    etapaAtual = "associações no HubSpot";
    if (empresaId) {
      await associarComTipo(hubspot, "deals", negocioId, "companies", empresaId, PRIMARY_COMPANY_ASSOCIATION_TYPE_ID);
      await associarPadrao(hubspot, "contacts", contatoId, "companies", empresaId);
    }
    await associarPadrao(hubspot, "deals", negocioId, "contacts", contatoId);

    console.log(`Negócio ${uuidNegocio}: criado no HubSpot (${negocioId}).`);
    return responderAoWorkflow(callback, { outputFields: { status: "sucesso", negocioId, mensagemErro: "" } });
  } catch (error) {
    const origem = `Falha em ${etapaAtual}`;
    const mensagemErro = descreverErroHttp(error, origem);
    console.error(`Negócio ${uuidNegocio || "(uuid ausente)"}: ${mensagemErro}`);
    // Lança de novo para o HubSpot marcar a ação como falha, com a mensagem no histórico.
    throw new Error(mensagemErro.slice(0, 500));
  }
};
