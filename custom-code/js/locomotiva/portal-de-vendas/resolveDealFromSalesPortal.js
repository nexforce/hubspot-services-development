/*
 Custom code de ação de workflow baseado em contato, cliente Locomotiva.
 Primeiro passo da parte 2 da integração (Portal de Vendas → HubSpot): só lê dados,
 nunca escreve. Recebe o UUID do negócio que veio no webhook do portal, confirma que
 o negócio existe lá e descobre se ele já existe no HubSpot. Devolve também a situação
 (situacaoPortal) e o bloco camposExtras em JSON (camposExtrasPortal). O resultado alimenta um
 branch nativo do workflow (campo de saída negocioExiste), que decide entre a ação de
 atualização (syncDealFromSalesPortal.js) e a de criação (createDealFromSalesPortal.js).
 Gatilho: workflow de contato, gatilho "When a webhook is received". Nesta ação,
 configure um input field chamado uuidNegocio, mapeado para o campo uuid_negocio do
 payload do webhook.
 Secrets usadas:
   UF_CONNECT_TOKEN: token de integração do CRM do UF Connect (mesma secret da
     parte 1, createDealOnSalesPortal.js).
   HUBSPOT_TOKEN_PORTAL_VENDAS: private app do HubSpot com leitura de negócios (mesma
     secret da parte 1).
 Ambiente: troque AMBIENTE_ATIVO para 'producao' só depois de preencher o bloco de
 produção em AMBIENTES.
 */
const axios = require("axios");

const AMBIENTE_ATIVO = "homologacao";

/*
 Mesmo dicionário de createDealOnSalesPortal.js (parte 1). Os dois scripts leem o
 pipeline/etapa em sentidos opostos, mas o conteúdo precisa ficar igual nos dois:
 cada script é colado isoladamente no HubSpot, sem import entre eles, então uma
 mudança de ambiente ou de etapa tem que ser repetida à mão nos dois lugares.
 */
const AMBIENTES = {
  homologacao: {
    ufConnectBaseUrl: "https://api-homolog.ufconnect.com.br/api/integracoes/crm/v1",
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
    // Preencher com a URL da API de produção fornecida pela User Function.
    ufConnectBaseUrl: "",
    pipelines: {
      default: {
        ufFunilId: "",
        etapas: {},
      },
    },
  },
};

const HUBSPOT_BASE_URL = "https://api.hubapi.com";
const PROPRIEDADE_ID_PORTAL = "id_do_portal_de_vendas";
const TIMEOUT_REQUISICAO_MS = 8000;
const PADRAO_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// Erro de validação de dados: interrompe o fluxo com uma mensagem legível no workflow.
class ErroDeValidacao extends Error {}

function validarConfiguracaoDoAmbiente() {
  const ambiente = AMBIENTES[AMBIENTE_ATIVO];
  if (!ambiente) {
    throw new ErroDeValidacao(`Ambiente "${AMBIENTE_ATIVO}" não existe em AMBIENTES.`);
  }
  if (!ambiente.ufConnectBaseUrl) {
    throw new ErroDeValidacao(`Ambiente "${AMBIENTE_ATIVO}" sem ufConnectBaseUrl preenchida.`);
  }
  return ambiente;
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
  // Resposta em HTML em vez de JSON: o endereço chamado é um site, não a API.
  const tipoDaResposta = String(error.response?.headers?.["content-type"] || "");
  if (tipoDaResposta.includes("text/html")) {
    return `${origem} HTTP ${status}: o endereço respondeu com uma página HTML, não com a API. Confira ufConnectBaseUrl.`;
  }
  const mensagemHubspot = error.response?.data?.message;
  if (status) return `${origem} HTTP ${status}: ${mensagemHubspot || error.message}`;
  return `${origem}: ${error.message}`;
}

/*
 O runtime atual de custom code do HubSpot chama main só com o evento e lê o retorno;
 o runtime antigo passava um callback. Responde nos dois formatos.
 */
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

async function buscarNegocioNoPortal(portal, uuidNegocio) {
  try {
    const resposta = await portal.get(`/negocios/${uuidNegocio}`);
    return resposta.data?.data || {};
  } catch (error) {
    if (error.response?.status === 404) {
      throw new ErroDeValidacao(`Negócio "${uuidNegocio}" não existe no Portal de Vendas.`);
    }
    throw error;
  }
}

/*
 Único negócio no HubSpot com esse UUID do portal, ou null. A busca é sempre por
 id_do_portal_de_vendas: o portal não aceita busca pelo idExterno (ver parte 1).
 */
async function buscarNegocioNoHubspot(hubspot, uuidNegocio) {
  const resposta = await hubspot.post("/crm/v3/objects/deals/search", {
    filterGroups: [{ filters: [{ propertyName: PROPRIEDADE_ID_PORTAL, operator: "EQ", value: uuidNegocio }] }],
    properties: ["hs_object_id"],
    limit: 1,
  });
  const resultados = resposta.data.results || [];
  return resultados.length > 0 ? String(resultados[0].id) : null;
}

exports.main = async (event, callback) => {
  const uuidNegocio = textoOuVazio(event.inputFields?.uuidNegocio);
  let etapaAtual = "configuração";

  /*
   Forma completa dos output fields de sucesso, para que as ações seguintes do workflow
   sempre encontrem os campos que esperam mapear. No erro a ação termina com falha e
   não devolve campos: assim o branch nunca lê um negocioExiste falso.
   */
  const respostaVazia = {
    status: "erro", negocioExiste: false, negocioId: "", uuidNegocio,
    tituloPortal: "", valorPortal: "", probabilidadePortal: "", previsaoFechamentoPortal: "",
    funilIdPortal: "", etapaIdPortal: "", responsavelIdPortal: "", contatoIdPortal: "", empresaIdPortal: "",
    situacaoPortal: "", camposExtrasPortal: "{}",
    mensagemErro: "",
  };

  try {
    const ambiente = validarConfiguracaoDoAmbiente();
    const hubspotToken = process.env.HUBSPOT_TOKEN_PORTAL_VENDAS;
    const ufConnectToken = process.env.UF_CONNECT_TOKEN;
    if (!hubspotToken || !ufConnectToken) {
      throw new ErroDeValidacao("Secret HUBSPOT_TOKEN_PORTAL_VENDAS ou UF_CONNECT_TOKEN não configurada na ação.");
    }
    if (!uuidNegocio || !PADRAO_UUID.test(uuidNegocio)) {
      throw new ErroDeValidacao(`uuidNegocio ausente ou fora do formato UUID: "${uuidNegocio}".`);
    }

    const hubspot = criarClienteHubspot(hubspotToken);
    const portal = criarClientePortal(ambiente.ufConnectBaseUrl, ufConnectToken);
    console.log(`Negócio ${uuidNegocio}: início da verificação (ambiente ${AMBIENTE_ATIVO}).`);

    etapaAtual = "leitura do negócio no Portal de Vendas";
    const negocioPortal = await buscarNegocioNoPortal(portal, uuidNegocio);

    etapaAtual = "busca do negócio no HubSpot";
    const negocioId = await buscarNegocioNoHubspot(hubspot, uuidNegocio);

    console.log(
      negocioId
        ? `Negócio ${uuidNegocio}: já existe no HubSpot (${negocioId}). Segue para a ação de atualização.`
        : `Negócio ${uuidNegocio}: novo. Segue para a ação de criação.`
    );

    return responderAoWorkflow(callback, {
      outputFields: {
        ...respostaVazia,
        status: "ok",
        negocioExiste: Boolean(negocioId),
        negocioId: negocioId || "",
        tituloPortal: textoOuVazio(negocioPortal.titulo),
        valorPortal: String(negocioPortal.valor ?? ""),
        probabilidadePortal: String(negocioPortal.probabilidade ?? ""),
        previsaoFechamentoPortal: String(negocioPortal.previsaoFechamento ?? ""),
        funilIdPortal: textoOuVazio(negocioPortal.funilId),
        etapaIdPortal: textoOuVazio(negocioPortal.etapaId),
        responsavelIdPortal: String(negocioPortal.responsavelId ?? ""),
        contatoIdPortal: textoOuVazio(negocioPortal.contatoId),
        empresaIdPortal: textoOuVazio(negocioPortal.empresaId),
        situacaoPortal: textoOuVazio(negocioPortal.situacao),
        // Bloco camposExtras inteiro em JSON: um só output field em vez de um por campo.
        camposExtrasPortal: JSON.stringify(negocioPortal.camposExtras || {}),
        mensagemErro: "",
      },
    });
  } catch (error) {
    const origem = `Falha em ${etapaAtual}`;
    const mensagemErro = descreverErroHttp(error, origem);
    console.error(`Negócio ${uuidNegocio || "(uuid ausente)"}: ${mensagemErro}`);
    // Lança de novo para o HubSpot marcar a ação como falha, com a mensagem no histórico.
    throw new Error(mensagemErro.slice(0, 500));
  }
};
