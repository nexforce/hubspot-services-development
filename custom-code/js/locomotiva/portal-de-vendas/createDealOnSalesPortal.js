// Custom code de ação de workflow baseado em negócio (deal), cliente Locomotiva.
// Cria o negócio no Portal de Vendas (CRM do UF Connect), com os campos extras do de-para
// (CAMPOS_EXTRAS_NEGOCIO). Antes, garante que a empresa
// e o contato associados ao negócio existam no portal, porque o negócio exige o UUID
// do contato e aceita o UUID da empresa. Cada UUID retornado pelo portal é gravado na
// propriedade id_do_portal_de_vendas do registro correspondente no HubSpot.
// Gatilho: workflow de negócio, na criação do negócio, no pipeline Aquisição de Receita.
// Secrets usadas:
//   UF_CONNECT_TOKEN: token de integração do CRM do UF Connect (escopos de leitura e
//     escrita de empresas, contatos e negócios).
//   HUBSPOT_TOKEN_PORTAL_VENDAS: private app do HubSpot com leitura e escrita de negócios, contatos
//     e empresas (lê os associados e grava os UUIDs de volta).
// Ambiente: troque AMBIENTE_ATIVO para 'producao' só depois de preencher o bloco de
// produção em AMBIENTES. O script se recusa a rodar com dados de ambiente incompletos.
const axios = require("axios");

const AMBIENTE_ATIVO = "homologacao";

// Dados que mudam entre a conta de teste (homologação) e a de produção.
// pipelines: chave = ID interno do pipeline no HubSpot.
//   ufFunilId: UUID do funil no Portal de Vendas.
//   etapas: chave = ID interno da etapa no HubSpot, valor = UUID da etapa no portal.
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
    // Preencher com a URL da API de produção fornecida pela User Function.
    ufConnectBaseUrl: "",
    // Nome interno das opções de probabilidade_de_fechamento_customizada: "p_50" na produção.
    prefixoOpcaoProbabilidade: "p_",
    pipelines: {
      // Aquisição de Receita. Preencher com os UUIDs do Portal de Vendas de produção
      // e com os IDs de etapa da conta de produção do HubSpot.
      default: {
        ufFunilId: "",
        etapas: {},
      },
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
const PRIMARY_COMPANY_ASSOCIATION_TYPE_ID = 5; // deal → empresa principal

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

// status_do_negocio não vai na criação: o portal recusa situacao no POST /negocios
// (HTTP 422 FIELD_NOT_WRITABLE, testado em homologação em 21/12/2026) e cria sempre
// como "aberto". A situação só volta do portal para o HubSpot, na parte 2.

// Limites de tamanho dos campos de texto, conforme o contrato da API do portal.
const LIMITES = {
  razaoSocial: 50,
  nomeFantasia: 80,
  nomeContato: 50,
  telefone: 15,
  email: 80,
  titulo: 50,
};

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
  for (const [pipelineId, pipeline] of Object.entries(ambiente.pipelines)) {
    if (!pipeline.ufFunilId || Object.keys(pipeline.etapas).length === 0) {
      throw new ErroDeValidacao(
        `Ambiente "${AMBIENTE_ATIVO}" com o pipeline "${pipelineId}" incompleto (funil ou etapas vazios).`
      );
    }
  }
  return ambiente;
}

function textoOuVazio(valor) {
  return typeof valor === "string" ? valor.trim() : "";
}

function validarTamanho(nomeDoCampo, valor, limite) {
  if (valor.length > limite) {
    throw new ErroDeValidacao(
      `${nomeDoCampo} tem ${valor.length} caracteres; o Portal de Vendas aceita no máximo ${limite}.`
    );
  }
}

// Chave nova a cada execução. A proteção contra duplicidade é o id_do_portal_de_vendas:
// o script só cria quando essa propriedade está vazia no HubSpot.
function gerarChaveDeIdempotencia(recurso, hubspotId) {
  return `hubspot:${AMBIENTE_ATIVO}:${recurso}:${hubspotId}:${Date.now()}`;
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

// O runtime atual de custom code do HubSpot chama main só com o evento e lê o retorno;
// o runtime antigo passava um callback. Responde nos dois formatos.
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

async function buscarRegistroHubspot(hubspot, tipoDeObjeto, objetoId, propriedades) {
  const resposta = await hubspot.get(`/crm/v3/objects/${tipoDeObjeto}/${objetoId}`, {
    params: { properties: propriedades.join(",") },
  });
  return resposta.data.properties;
}

async function gravarIdDoPortalNoHubspot(hubspot, tipoDeObjeto, objetoId, uuidDoPortal) {
  await hubspot.patch(`/crm/v3/objects/${tipoDeObjeto}/${objetoId}`, {
    properties: { [PROPRIEDADE_ID_PORTAL]: uuidDoPortal },
  });
  console.log(`${tipoDeObjeto} ${objetoId}: ${PROPRIEDADE_ID_PORTAL} gravado (${uuidDoPortal}).`);
}

async function listarAssociacoes(hubspot, negocioId, tipoDeObjeto) {
  const resposta = await hubspot.get(
    `/crm/v4/objects/deals/${negocioId}/associations/${tipoDeObjeto}`
  );
  return resposta.data.results || [];
}

// Empresa principal do negócio; sem empresa principal, a primeira associada.
async function escolherEmpresaDoNegocio(hubspot, negocioId) {
  const associacoes = await listarAssociacoes(hubspot, negocioId, "companies");
  if (associacoes.length === 0) return null;
  const principal = associacoes.find((associacao) =>
    (associacao.associationTypes || []).some(
      (tipo) => tipo.typeId === PRIMARY_COMPANY_ASSOCIATION_TYPE_ID
    )
  );
  return String((principal || associacoes[0]).toObjectId);
}

// O HubSpot não marca contato principal no negócio: usa o primeiro associado.
async function escolherContatoDoNegocio(hubspot, negocioId) {
  const associacoes = await listarAssociacoes(hubspot, negocioId, "contacts");
  if (associacoes.length > 1) {
    console.log(`Negócio com ${associacoes.length} contatos; usando o primeiro (${associacoes[0].toObjectId}).`);
  }
  return associacoes.length > 0 ? String(associacoes[0].toObjectId) : null;
}

// Confirma no portal que o UUID gravado no HubSpot existe. A busca é só pelo UUID.
async function confirmarNoPortalPorUuid(portal, recurso, uuid) {
  try {
    const resposta = await portal.get(`/${recurso}/${uuid}`);
    return resposta.data?.data?.id === uuid;
  } catch (error) {
    if (error.response?.status === 404) return false;
    throw error;
  }
}

async function criarNoPortal(portal, recurso, hubspotId, corpo) {
  const resposta = await portal.post(`/${recurso}`, corpo, {
    headers: { "Idempotency-Key": gerarChaveDeIdempotencia(recurso, hubspotId) },
  });
  const uuidCriado = resposta.data?.data?.id;
  if (!PADRAO_UUID.test(uuidCriado || "")) {
    throw new Error(`Portal de Vendas não devolveu um UUID válido ao criar ${recurso}.`);
  }
  console.log(`${recurso}: criado no portal (${uuidCriado}), operacaoId ${resposta.data.meta?.operacaoId}.`);
  return uuidCriado;
}

// Devolve o UUID do registro no portal. Com id_do_portal_de_vendas preenchido, confirma
// esse UUID no portal e o reaproveita, sem criar outro. Vazio, cria o registro e grava
// o UUID retornado no HubSpot.
async function garantirRegistroNoPortal({ hubspot, portal, tipoDeObjeto, recurso, hubspotId, uuidAtual, montarCorpo }) {
  const uuidGravado = textoOuVazio(uuidAtual);
  if (uuidGravado) {
    if (!PADRAO_UUID.test(uuidGravado)) {
      throw new ErroDeValidacao(
        `${tipoDeObjeto} ${hubspotId} tem ${PROPRIEDADE_ID_PORTAL} fora do formato UUID: "${uuidGravado}".`
      );
    }
    const existeNoPortal = await confirmarNoPortalPorUuid(portal, recurso, uuidGravado);
    if (!existeNoPortal) {
      throw new ErroDeValidacao(
        `${tipoDeObjeto} ${hubspotId} tem ${PROPRIEDADE_ID_PORTAL} "${uuidGravado}", que não existe no portal (${recurso}).`
      );
    }
    console.log(`${tipoDeObjeto} ${hubspotId}: já existe no portal (${uuidGravado}).`);
    return uuidGravado;
  }

  const uuidCriado = await criarNoPortal(portal, recurso, hubspotId, montarCorpo());
  await gravarIdDoPortalNoHubspot(hubspot, tipoDeObjeto, hubspotId, uuidCriado);
  return uuidCriado;
}

function montarCorpoEmpresa(empresaId, propriedadesEmpresa) {
  const razaoSocial = textoOuVazio(propriedadesEmpresa.name);
  const nomeFantasia = textoOuVazio(propriedadesEmpresa.nome_fantasia);
  if (!razaoSocial) {
    throw new ErroDeValidacao(`Empresa ${empresaId} sem nome (obrigatório no portal como razão social).`);
  }
  validarTamanho(`Nome da empresa ${empresaId}`, razaoSocial, LIMITES.razaoSocial);
  validarTamanho(`Nome fantasia da empresa ${empresaId}`, nomeFantasia, LIMITES.nomeFantasia);

  const corpo = { razaoSocial, idExterno: empresaId };
  if (nomeFantasia) corpo.nomeFantasia = nomeFantasia;
  return corpo;
}

function montarCorpoContato(contatoId, propriedadesContato, uuidEmpresa) {
  const nome = [textoOuVazio(propriedadesContato.firstname), textoOuVazio(propriedadesContato.lastname)]
    .filter(Boolean)
    .join(" ");
  const telefone = textoOuVazio(propriedadesContato.phone).replace(/\D/g, "");
  const email = textoOuVazio(propriedadesContato.email);

  const camposFaltando = [];
  if (!nome) camposFaltando.push("nome");
  if (!telefone) camposFaltando.push("telefone");
  if (!email) camposFaltando.push("e-mail");
  if (camposFaltando.length > 0) {
    throw new ErroDeValidacao(
      `Contato ${contatoId} sem ${camposFaltando.join(", ")} (obrigatório no portal).`
    );
  }
  validarTamanho(`Nome do contato ${contatoId}`, nome, LIMITES.nomeContato);
  validarTamanho(`Telefone do contato ${contatoId}`, telefone, LIMITES.telefone);
  validarTamanho(`E-mail do contato ${contatoId}`, email, LIMITES.email);

  const corpo = { nome, telefone, email, idExterno: contatoId };
  if (uuidEmpresa) corpo.empresaId = uuidEmpresa;
  return corpo;
}

// Valor monetário no formato do portal: ponto decimal, duas casas, sem milhar.
function formatarValor(valorBruto) {
  if (valorBruto === null || valorBruto === undefined || valorBruto === "") return null;
  const numero = Number(valorBruto);
  if (!Number.isFinite(numero)) throw new ErroDeValidacao(`Valor do negócio inválido: "${valorBruto}".`);
  return numero.toFixed(2);
}

// No HubSpot a probabilidade é a opção de PROPRIEDADE_PROBABILIDADE ("p_50" na produção, "50"
// no teste); o portal recebe o número de 0 a 100 como texto com duas casas decimais ("50.00").
// O portal só aceita as opções fixas de OPCOES_PROBABILIDADE e recusa outras com HTTP 422
// INVALID_OPTION, então uma opção desconhecida para aqui, com mensagem clara.
function formatarProbabilidade(opcaoBruta, ambiente) {
  const texto = textoOuVazio(String(opcaoBruta ?? ""));
  if (!texto) return null;
  const prefixo = ambiente.prefixoOpcaoProbabilidade;
  const semPrefixo = prefixo && texto.startsWith(prefixo) ? texto.slice(prefixo.length) : texto;
  const numero = /^\d+$/.test(semPrefixo) ? Number(semPrefixo) : NaN;
  if (!OPCOES_PROBABILIDADE.includes(numero)) {
    throw new ErroDeValidacao(
      `Probabilidade do negócio fora das opções do portal (${OPCOES_PROBABILIDADE.join(", ")}): "${texto}".`
    );
  }
  return numero.toFixed(2);
}

// Propriedades de data do negócio são do tipo seletor de data (só data, gravada à
// meia-noite UTC). A API do HubSpot devolve "AAAA-MM-DD", às vezes com a hora; os 10
// primeiros caracteres são sempre o dia escolhido, sem efeito de fuso.
function formatarData(dataBruta, nomeDoCampo) {
  const texto = textoOuVazio(String(dataBruta ?? ""));
  if (!texto) return null;
  if (/^\d{4}-\d{2}-\d{2}/.test(texto)) return texto.slice(0, 10);
  throw new ErroDeValidacao(`${nomeDoCampo} em formato desconhecido: "${texto}".`);
}

// Caixas de seleção do HubSpot guardam as opções separadas por ";". O portal aceita uma.
function primeiraOpcaoMarcada(valorBruto) {
  return textoOuVazio(valorBruto).split(";").map((opcao) => opcao.trim()).find(Boolean) || "";
}

// Volume de Compra é texto livre no HubSpot e número no portal ("10.25"). Aceita ponto ou
// vírgula como separador decimal ("1.234,5" vira "1234.50"). Valor não numérico não é
// enviado e não impede a criação do negócio.
function converterVolumeParaPortal(volumeBruto, negocioId) {
  const texto = textoOuVazio(volumeBruto);
  if (!texto) return null;
  const normalizado = texto.includes(",") ? texto.replace(/\./g, "").replace(",", ".") : texto;
  const numero = Number(normalizado);
  if (!Number.isFinite(numero)) {
    console.log(`Negócio ${negocioId}: volume "${texto}" não é numérico; não enviado ao portal.`);
    return null;
  }
  return numero.toFixed(2);
}

// Monta o bloco camposExtras só com os campos preenchidos no HubSpot.
function montarCamposExtras(negocioId, propriedadesNegocio) {
  const camposExtras = {};
  for (const { campoPortal, propriedade, tipo } of CAMPOS_EXTRAS_NEGOCIO) {
    const valorBruto = propriedadesNegocio[propriedade];
    let valor = null;
    if (tipo === "listaMultipla") valor = primeiraOpcaoMarcada(valorBruto) || null;
    else if (tipo === "numero") valor = converterVolumeParaPortal(valorBruto, negocioId);
    else if (tipo === "data") valor = formatarData(valorBruto, `Propriedade ${propriedade}`);
    else valor = textoOuVazio(valorBruto) || null;
    if (valor !== null) camposExtras[campoPortal] = valor;
  }
  return camposExtras;
}

function montarCorpoNegocio(negocioId, propriedadesNegocio, ambiente, uuidContato, uuidEmpresa) {
  const titulo = textoOuVazio(propriedadesNegocio.dealname);
  if (!titulo) throw new ErroDeValidacao(`Negócio ${negocioId} sem nome (obrigatório no portal como título).`);
  validarTamanho(`Nome do negócio ${negocioId}`, titulo, LIMITES.titulo);

  const pipelineId = textoOuVazio(propriedadesNegocio.pipeline);
  const etapaHubspotId = textoOuVazio(propriedadesNegocio.dealstage);
  const pipeline = ambiente.pipelines[pipelineId];
  if (!pipeline) {
    throw new ErroDeValidacao(`Pipeline "${pipelineId}" não tem funil correspondente no portal (${AMBIENTE_ATIVO}).`);
  }
  const ufEtapaId = pipeline.etapas[etapaHubspotId];
  if (!ufEtapaId) {
    throw new ErroDeValidacao(`Etapa "${etapaHubspotId}" não tem etapa correspondente no portal (${AMBIENTE_ATIVO}).`);
  }

  const corpo = {
    contatoId: uuidContato,
    titulo,
    funilId: pipeline.ufFunilId,
    etapaId: ufEtapaId,
    idExterno: negocioId,
  };
  if (uuidEmpresa) corpo.empresaId = uuidEmpresa;

  const valor = formatarValor(propriedadesNegocio.amount);
  if (valor !== null) corpo.valor = valor;
  const probabilidade = formatarProbabilidade(propriedadesNegocio[PROPRIEDADE_PROBABILIDADE], ambiente);
  if (probabilidade !== null) corpo.probabilidade = probabilidade;
  const previsaoFechamento = formatarData(propriedadesNegocio.previsao_de_fechamento, "Previsão de fechamento");
  if (previsaoFechamento !== null) corpo.previsaoFechamento = previsaoFechamento;

  const camposExtras = montarCamposExtras(negocioId, propriedadesNegocio);
  if (Object.keys(camposExtras).length > 0) corpo.camposExtras = camposExtras;

  return corpo;
}

exports.main = async (event, callback) => {
  const negocioId = String(event.object.objectId);
  let etapaAtual = "configuração";

  try {
    const ambiente = validarConfiguracaoDoAmbiente();
    const hubspotToken = process.env.HUBSPOT_TOKEN_PORTAL_VENDAS;
    const ufConnectToken = process.env.UF_CONNECT_TOKEN;
    if (!hubspotToken || !ufConnectToken) {
      throw new ErroDeValidacao("Secret HUBSPOT_TOKEN_PORTAL_VENDAS ou UF_CONNECT_TOKEN não configurada na ação.");
    }
    const hubspot = criarClienteHubspot(hubspotToken);
    const portal = criarClientePortal(ambiente.ufConnectBaseUrl, ufConnectToken);
    console.log(`Negócio ${negocioId}: início da integração (ambiente ${AMBIENTE_ATIVO}).`);

    etapaAtual = "leitura do negócio no HubSpot";
    const propriedadesNegocio = await buscarRegistroHubspot(hubspot, "deals", negocioId, [
      "dealname", "amount", PROPRIEDADE_PROBABILIDADE, "previsao_de_fechamento",
      "pipeline", "dealstage", PROPRIEDADE_ID_PORTAL,
      ...CAMPOS_EXTRAS_NEGOCIO.map((campo) => campo.propriedade),
    ]);

    // Só cria: negócio que já tem UUID do portal não é enviado de novo.
    const uuidNegocioExistente = textoOuVazio(propriedadesNegocio[PROPRIEDADE_ID_PORTAL]);
    if (uuidNegocioExistente) {
      console.log(`Negócio ${negocioId}: já existe no portal (${uuidNegocioExistente}). Nada a fazer.`);
      return responderAoWorkflow(callback, {
        outputFields: { status: "ignorado", uuidNegocioPortal: uuidNegocioExistente, mensagemErro: "" },
      });
    }

    etapaAtual = "leitura das associações no HubSpot";
    const [empresaId, contatoId] = await Promise.all([
      escolherEmpresaDoNegocio(hubspot, negocioId),
      escolherContatoDoNegocio(hubspot, negocioId),
    ]);
    if (!contatoId) {
      throw new ErroDeValidacao(`Negócio ${negocioId} sem contato associado (obrigatório no portal).`);
    }

    // Lê tudo e monta os corpos antes da primeira escrita, para não criar nada pela
    // metade quando faltar um dado obrigatório.
    etapaAtual = "leitura da empresa e do contato no HubSpot";
    const [propriedadesEmpresa, propriedadesContato] = await Promise.all([
      empresaId
        ? buscarRegistroHubspot(hubspot, "companies", empresaId, ["name", "nome_fantasia", PROPRIEDADE_ID_PORTAL])
        : Promise.resolve(null),
      buscarRegistroHubspot(hubspot, "contacts", contatoId, ["firstname", "lastname", "phone", "email", PROPRIEDADE_ID_PORTAL]),
    ]);
    if (propriedadesEmpresa && !textoOuVazio(propriedadesEmpresa[PROPRIEDADE_ID_PORTAL])) {
      montarCorpoEmpresa(empresaId, propriedadesEmpresa);
    }
    if (!textoOuVazio(propriedadesContato[PROPRIEDADE_ID_PORTAL])) {
      montarCorpoContato(contatoId, propriedadesContato, null);
    }
    // UUID provisório só para validar o negócio; o real vem depois da criação do contato.
    montarCorpoNegocio(negocioId, propriedadesNegocio, ambiente, "00000000-0000-4000-8000-000000000000", null);

    let uuidEmpresa = null;
    if (empresaId) {
      etapaAtual = "empresa no Portal de Vendas";
      uuidEmpresa = await garantirRegistroNoPortal({
        hubspot, portal, tipoDeObjeto: "companies", recurso: "empresas", hubspotId: empresaId,
        uuidAtual: propriedadesEmpresa[PROPRIEDADE_ID_PORTAL],
        montarCorpo: () => montarCorpoEmpresa(empresaId, propriedadesEmpresa),
      });
    } else {
      console.log(`Negócio ${negocioId}: sem empresa associada; segue sem empresaId.`);
    }

    etapaAtual = "contato no Portal de Vendas";
    const uuidContato = await garantirRegistroNoPortal({
      hubspot, portal, tipoDeObjeto: "contacts", recurso: "contatos", hubspotId: contatoId,
      uuidAtual: propriedadesContato[PROPRIEDADE_ID_PORTAL],
      montarCorpo: () => montarCorpoContato(contatoId, propriedadesContato, uuidEmpresa),
    });

    etapaAtual = "negócio no Portal de Vendas";
    const uuidNegocio = await garantirRegistroNoPortal({
      hubspot, portal, tipoDeObjeto: "deals", recurso: "negocios", hubspotId: negocioId,
      uuidAtual: "",
      montarCorpo: () => montarCorpoNegocio(negocioId, propriedadesNegocio, ambiente, uuidContato, uuidEmpresa),
    });

    console.log(`Negócio ${negocioId}: integração concluída.`);
    return responderAoWorkflow(callback, {
      outputFields: { status: "sucesso", uuidNegocioPortal: uuidNegocio, mensagemErro: "" },
    });
  } catch (error) {
    const origem = `Falha em ${etapaAtual}`;
    const mensagemErro = descreverErroHttp(error, origem);
    console.error(`Negócio ${negocioId}: ${mensagemErro}`);
    // Lança de novo para o HubSpot marcar a ação como falha, com a mensagem no histórico.
    // Devolver status "erro" como resultado normal fazia a execução aparecer como sucesso.
    throw new Error(mensagemErro.slice(0, 500));
  }
};
