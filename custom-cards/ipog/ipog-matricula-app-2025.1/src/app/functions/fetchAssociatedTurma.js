// Busca a turma (objeto customizado) associada ao negócio no HubSpot: resolve
// a associação deal -> turma e lê as propriedades da turma encontrada. Roda
// no clique do botão "Atualizar dados de turma" do card "Plano Financeiro"
// (custom-cards/ipog/ipog-matricula-app-2025.1/src/app/cards/MatriculaAppCard.jsx)
// e alimenta tanto o bloco de Detalhes da Turma quanto a simulação do plano
// financeiro. Com syncDealProperties, também grava no negócio a identidade da
// turma associada (turmaidentificador, turmacodigo e turma), que é o que o
// checkout usa para chamar a API de disciplinas. classObjectId varia por
// portal (sandbox/produção) e é definido pelo card. Usa a secret
// HUBSPOT_API_KEY do portal.
const axios = require("axios");

// Grava no negócio a identidade da turma associada. turmaidentificador precisa
// acompanhar a associação: é ele que o checkout envia à API de disciplinas.
// turmacodigo é o par numérico usado na matrícula. Com mais de uma turma
// associada não grava nada, porque não há como saber qual vale.
async function syncDealTurma({ dealId, turmaCount, turmaProperties, headers }) {
  if (turmaCount > 1) {
    return {
      applied: false,
      reason:
        "Mais de uma turma associada ao negócio. Nada foi gravado para não escolher a turma errada.",
    };
  }

  const identificador = String(turmaProperties.nome_da_turma || "").trim();
  const codigo = String(turmaProperties.id_da_turma || "").trim();

  if (!identificador && !codigo) {
    return {
      applied: false,
      reason: "Turma associada sem nome_da_turma e sem id_da_turma.",
    };
  }

  const dealProperties = {};
  if (identificador) {
    dealProperties.turmaidentificador = identificador;
    dealProperties.turma = identificador;
  }
  if (codigo) {
    dealProperties.turmacodigo = codigo;
  }

  try {
    await axios({
      method: "PATCH",
      url: `https://api.hubapi.com/crm/v3/objects/deals/${dealId}`,
      headers,
      data: { properties: dealProperties },
    });
    console.log(`Negócio ${dealId} sincronizado com a turma:`, dealProperties);
    return { applied: true, properties: dealProperties };
  } catch (error) {
    console.error("Erro ao sincronizar a turma no negócio:", error.message);
    if (error.response) {
      console.error("Detalhes:", error.response.data);
    }
    return {
      applied: false,
      reason:
        error.response?.data?.message ||
        error.message ||
        "Erro ao gravar a turma no negócio.",
    };
  }
}

exports.main = async (context = {}) => {
  console.log("Fetch Associated Turma - Context:", context);
  const { parameters } = context;
  const { dealId, classObjectId } = parameters;
  const syncDealProperties = parameters?.syncDealProperties === true;

  const apiKey = process.env.HUBSPOT_API_KEY;

  if (!apiKey) {
    return {
      status: "ERROR",
      origin: "SISTEMA",
      message: "HUBSPOT_API_KEY não configurada.",
    };
  }

  if (!dealId) {
    return {
      status: "ERROR",
      origin: "SISTEMA",
      message: "dealId é obrigatório.",
    };
  }

  const headers = {
    Authorization: `Bearer ${apiKey}`,
    "Content-Type": "application/json",
  };

  try {
    console.log(`Buscando associação de turma para deal ${dealId}...`);
    const associationUrl = `https://api.hubapi.com/crm/v4/objects/deals/${dealId}/associations/${classObjectId}`;

    const associationResponse = await axios({
      method: "GET",
      url: associationUrl,
      headers,
    });

    console.log("Resposta da associação:", associationResponse.data);

    if (
      !associationResponse.data.results ||
      associationResponse.data.results.length === 0
    ) {
      return {
        status: "ERROR",
        origin: "HUBSPOT",
        message: "Nenhuma turma associada a este negócio.",
      };
    }

    const turmasAssociadas = associationResponse.data.results;
    const turmaId = turmasAssociadas[0].toObjectId;
    console.log(`Turma associada encontrada: ${turmaId}`);

    const turmaUrl = `https://api.hubapi.com/crm/v3/objects/${classObjectId}/${turmaId}`;

    const turmaResponse = await axios({
      method: "GET",
      url: turmaUrl,
      headers,
      params: {
        properties:
          "unidadeensino,id_da_turma,id_do_curso,nome_da_turma,unidade_name,unidade,modalidade_da_turma,nivel_de_interesse,nome_do_curso,data_de_inauguracao,databasegeracaoparcelas,numero_de_vagas,numero_de_vagas_disponiveis,dataprevisaofinalizacao",
      },
    });

    console.log("Dados da turma:", turmaResponse.data);

    const turmaProperties = turmaResponse.data.properties || {};

    const sync = syncDealProperties
      ? await syncDealTurma({
          dealId,
          turmaCount: turmasAssociadas.length,
          turmaProperties,
          headers,
        })
      : { applied: false, reason: "Sincronização não solicitada." };

    return {
      status: "SUCCESS",
      response: {
        toObjectId: turmaResponse.data.id,
        properties: turmaProperties,
        sync,
      },
    };
  } catch (error) {
    console.error("Erro ao buscar turma associada:", error.message);

    if (error.response) {
      console.error("Detalhes do erro:", error.response.data);
    }

    const errorMessage =
      error.response?.data?.message ||
      error.message ||
      "Erro desconhecido ao buscar turma.";

    return {
      status: "ERROR",
      origin: "HUBSPOT",
      message: `Erro ao buscar turma: ${errorMessage}`,
    };
  }
};
