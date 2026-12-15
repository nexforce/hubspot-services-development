// Action 1 de 3 da integracao Veolia -> Uplog: monta os dados.
// Cliente Veolia, conta HubSpot 43565069 (plano STANDARD, sem sandbox).
// Workflow de negocio 1922904599 ([DEV] Integracao UPLOG). Esta action roda primeiro,
// antes de createUplogGenerator.js (action 2) e createUplogContract.js (action 3).
//
// O que faz: le no HubSpot o negocio, o contato, a empresa, os locais de coleta e os
// itens de linha de cada local; resolve a unidade pela propriedade
// unidade_de_atendimento; e monta os payloads do gerador e do contrato. Nao chama a
// Uplog. Se faltar dado obrigatorio, a action falha e as actions 2 e 3 nao enviam nada.
//
// Roteamento por unidade: o value interno de unidade_de_atendimento e comparado com
// UNIT_MAP. PMA Sul = Florianopolis, Serquip = Alagoas (values verificados na live do
// portal). O codigoCnpj do contrato continua vindo de codigo_da_unidade_da_veolia.
//
// Secret usada (nome, valor nunca no codigo):
//   HUBSPOT_TOKEN_PRODUCAO_VEOLIA (leitura do negocio, contato, empresa e locais de coleta)
//
// Campos de entrada: nenhum. O id do negocio vem do evento.
// Campos de saida (todos string), usados como entrada pelas actions 2 e 3:
//   uplog_unidade           unidade resolvida (floripa ou alagoas)
//   uplog_payload_gerador   JSON do gerador
//   uplog_payload_contrato  JSON do contrato
// O HubSpot limita cada saida de texto a 65.000 caracteres. Acima disso a action falha
// com PAYLOAD_TOO_LARGE, antes de qualquer envio para a Uplog.
//
// Runtime: Node 24, CommonJS. Usa fetch nativo.
//
// As chaves de UNIT_MAP (floripa, alagoas) precisam bater com as de UNIT_BASE_URL em
// createUplogGenerator.js e createUplogContract.js.

const HUBSPOT_BASE_URL = "https://api.hubapi.com";

// Nome da secret que guarda o token do HubSpot (conta Veolia).
const HUBSPOT_TOKEN_ENV = "HUBSPOT_TOKEN_PRODUCAO_VEOLIA";

// Limite do HubSpot para um campo de saida do tipo string.
const MAX_OUTPUT_CHARS = 65000;

const DEAL_PROPERTIES = [
  "cpf",
  "cnpj",
  "veo_commercialname__c",
  "nome_fantasia",
  "codigo_cliente",
  "status",
  "codigo_da_unidade_da_veolia",
  "unidade_de_atendimento",
  "hs_object_id",
  "observacao",
  "titulo",
  "e_mail_de_contato",
  "endereco",
  "logadouro",
  "numero",
  "complemento",
  "distrito",
  "bairro",
  "cidade",
  "estado_regiao",
];

const CONTACT_PROPERTIES = ["firstname", "lastname", "email", "phone"];

const COMPANY_PROPERTIES = ["billingpostalcode"];

// Objeto customizado "Locais de Coleta" (objectTypeId confirmado na live do portal).
const COLLECTION_SITE_OBJECT_TYPE_ID = "2-71880835";

// Associacao Local de Coleta -> Itens de linha, confirmada na live do portal.
const COLLECTION_SITE_LINE_ITEM_TYPE_ID = 84;

const LINE_ITEM_OBJECT_TYPE = "line_items";

// Propriedades do item de linha usadas para montar os residuos.
const LINE_ITEM_PROPERTIES = ["codigo_do_residuo", "frequencia_coleta", "name"];

const COLLECTION_SITE_PROPERTIES = [
  "titulo",
  "cep",
  "logadouro",
  "numero",
  "complemento",
  "bairro",
  "cidade",
  "estado_regiao",
  "observacao",
  "status",
  "distrito",
];

// Mapa de "Frequencia de coleta" do HubSpot para o codigo numerico da Uplog.
// As chaves sao exatamente os internal values da propriedade frequencia_coleta
// (objeto line_items), com acento e caixa originais, sem normalizacao.
// O de/para preve tambem o codigo 5 (Sequencia), mas esse valor nao existe no enum
// atual da propriedade.
const FREQUENCY_CODE_MAP = {
  "Conforme solicitação": "1",
  "Diária": "2",
  "Semanal": "3,0",
  "Mensal": "4,0",
};

// Mapa unidade -> value interno da propriedade unidade_de_atendimento do negocio.
// As chaves de unidade batem com as de UNIT_BASE_URL nas actions 2 e 3.
const ROUTING_PROPERTY = "unidade_de_atendimento";
const UNIT_MAP = {
  floripa: "PMA Sul",
  alagoas: "Serquip",
};

// Converte estado por extenso (ex.: "Santa Catarina") para a sigla de 2 letras.
const STATE_ACRONYMS = {
  acre: "AC",
  alagoas: "AL",
  amapa: "AP",
  amazonas: "AM",
  bahia: "BA",
  ceara: "CE",
  "distrito federal": "DF",
  "espirito santo": "ES",
  goias: "GO",
  maranhao: "MA",
  "mato grosso": "MT",
  "mato grosso do sul": "MS",
  "minas gerais": "MG",
  para: "PA",
  paraiba: "PB",
  parana: "PR",
  pernambuco: "PE",
  piaui: "PI",
  "rio de janeiro": "RJ",
  "rio grande do norte": "RN",
  "rio grande do sul": "RS",
  rondonia: "RO",
  roraima: "RR",
  "santa catarina": "SC",
  "sao paulo": "SP",
  sergipe: "SE",
  tocantins: "TO",
};

class UplogError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "UplogError";
    this.code = code;
  }
}

// Log de sucesso de cada etapa, no formato "[funcao] mensagem", seguido de uma linha
// em branco. Nunca recebe token, cpf, cnpj, e-mail, telefone ou endpoint.
function logInfo(functionName, message) {
  console.log(`[${functionName}] ${message}\n`);
}

function resolveFrequencyCode(value) {
  const key = String(value || "").trim();
  const code = FREQUENCY_CODE_MAP[key];
  if (!code) {
    return { code: "", mapped: false };
  }
  return { code, mapped: true };
}

function resolveUnit(dealUnitValue) {
  const configuredUnits = Object.keys(UNIT_MAP).filter(
    (unitKey) => String(UNIT_MAP[unitKey] || "").trim() !== "",
  );
  if (configuredUnits.length === 0) {
    throw new UplogError(
      "UNIT_MAP_EMPTY",
      "UNIT_MAP esta vazio no codigo. Preencha os values reais de unidade_de_atendimento antes de executar.",
    );
  }
  const normalizedDealUnit = dealUnitValue ? String(dealUnitValue).trim() : "";
  const matchedUnit = configuredUnits.find(
    (unitKey) => String(UNIT_MAP[unitKey]).trim() === normalizedDealUnit,
  );
  if (!matchedUnit) {
    throw new UplogError(
      "UNIT_NOT_RESOLVED",
      `unidade nao resolvida para unidade_de_atendimento='${normalizedDealUnit}'. Confira o valor da propriedade e o UNIT_MAP no codigo.`,
    );
  }
  return matchedUnit;
}

function toUf(value) {
  if (!value) {
    return "";
  }
  const trimmed = String(value).trim();
  if (trimmed.length === 2) {
    return trimmed.toUpperCase();
  }
  const normalized = trimmed
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "");
  return STATE_ACRONYMS[normalized] || trimmed;
}

function firstNonEmpty(...values) {
  const found = values.find((value) => value !== undefined && value !== null && String(value).trim() !== "");
  return found === undefined ? "" : String(found).trim();
}

// Remove qualquer formatacao de CPF/CNPJ, deixando so os digitos, que e o formato
// esperado pela Uplog.
function onlyDigits(value) {
  if (value === undefined || value === null) {
    return "";
  }
  return String(value).replace(/\D/g, "");
}

function buildResiduos(lineItems, siteId) {
  // Cada residuo e um item de linha associado ao local de coleta, com o codigo do
  // residuo e a frequencia convertida para o codigo numerico da Uplog. Item sem
  // codigo_do_residuo ou com frequencia fora do FREQUENCY_CODE_MAP vira problema:
  // buildContractPayload junta os problemas de todos os locais e falha a action.
  const residuos = [];
  const problems = [];
  (lineItems || []).forEach((lineItem) => {
    const properties = lineItem.properties || {};
    const itemLabel = `item de linha ${lineItem.id} ('${properties.name || ""}') do local ${siteId}`;
    const residueCode = properties.codigo_do_residuo;
    if (residueCode === undefined || residueCode === null || String(residueCode).trim() === "") {
      problems.push(`${itemLabel} sem codigo_do_residuo`);
      return;
    }
    const frequency = resolveFrequencyCode(properties.frequencia_coleta);
    if (!frequency.mapped) {
      problems.push(`${itemLabel} com frequencia_coleta '${properties.frequencia_coleta || ""}' sem mapeamento`);
      return;
    }
    residuos.push({
      codigoResiduo: String(residueCode).trim(),
      frequencia: frequency.code,
    });
  });
  if (problems.length === 0) {
    logInfo("buildResiduos", `local ${siteId}: ${residuos.length} residuo(s) montado(s)`);
  }
  return { residuos, problems };
}

async function hubspotFetch(path, token, options) {
  const response = await fetch(`${HUBSPOT_BASE_URL}${path}`, {
    method: (options && options.method) || "GET",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: options && options.body ? JSON.stringify(options.body) : undefined,
  });
  if (!response.ok) {
    const errorBody = await response.text();
    throw new UplogError(
      "HUBSPOT_READ_FAILED",
      `falha ao ler o HubSpot (HTTP ${response.status}): ${errorBody.slice(0, 300)}`,
    );
  }
  return response.json();
}

async function fetchDeal(dealId, token) {
  const query = new URLSearchParams({ properties: DEAL_PROPERTIES.join(",") });
  const deal = await hubspotFetch(`/crm/v3/objects/deals/${dealId}?${query}`, token);
  const properties = deal.properties || {};
  logInfo(
    "fetchDeal",
    `negocio ${dealId} lido; ${ROUTING_PROPERTY}='${properties[ROUTING_PROPERTY] || ""}'`,
  );
  return properties;
}

async function fetchPrimaryContact(dealId, token) {
  const associations = await hubspotFetch(
    `/crm/v3/objects/deals/${dealId}/associations/contacts`,
    token,
  );
  const results = (associations && associations.results) || [];
  if (results.length === 0) {
    throw new UplogError(
      "MISSING_CONTACT",
      `negocio ${dealId} sem contato associado. Associe um contato ao negocio antes de enviar para a Uplog.`,
    );
  }
  // Prefere o contato marcado como primario; senao, o primeiro da lista.
  const primary = results.find((association) => {
    const labels = association.associationTypes || association.labels || [];
    const typeIds = association.associationTypeId !== undefined ? [association.associationTypeId] : [];
    return [...labels, ...typeIds].some((label) => {
      const text = typeof label === "string" ? label : JSON.stringify(label || {});
      return text.toLowerCase().includes("primary");
    });
  });
  const contactId = (primary || results[0]).toObjectId || (primary || results[0]).id;
  if (!contactId) {
    throw new UplogError("MISSING_CONTACT", `negocio ${dealId} tem associacao de contato sem id.`);
  }
  const query = new URLSearchParams({ properties: CONTACT_PROPERTIES.join(",") });
  const contact = await hubspotFetch(`/crm/v3/objects/contacts/${contactId}?${query}`, token);
  logInfo(
    "fetchPrimaryContact",
    `contato ${contactId} lido (${primary ? "marcado como primario" : "primeiro da lista"}, ${results.length} contato(s) associado(s))`,
  );
  return contact.properties || {};
}

async function fetchCompanyPostalCode(dealId, token) {
  const associations = await hubspotFetch(
    `/crm/v3/objects/deals/${dealId}/associations/companies`,
    token,
  );
  const results = (associations && associations.results) || [];
  if (results.length === 0) {
    throw new UplogError(
      "MISSING_COMPANY",
      `negocio ${dealId} sem empresa associada. Associe a empresa ao negocio antes de enviar para a Uplog.`,
    );
  }
  const companyId = results[0].toObjectId || results[0].id;
  const query = new URLSearchParams({ properties: COMPANY_PROPERTIES.join(",") });
  const company = await hubspotFetch(`/crm/v3/objects/companies/${companyId}?${query}`, token);
  const postalCode = (company.properties && company.properties.billingpostalcode) || "";
  logInfo(
    "fetchCompanyPostalCode",
    `empresa ${companyId} lida (${results.length} empresa(s) associada(s)); billingpostalcode preenchido=${postalCode ? "sim" : "nao"}`,
  );
  return postalCode;
}

async function fetchLineItemIdsForSite(siteId, token) {
  const associations = await hubspotFetch(
    `/crm/v4/objects/${COLLECTION_SITE_OBJECT_TYPE_ID}/${siteId}/associations/${LINE_ITEM_OBJECT_TYPE}`,
    token,
  );
  const results = (associations && associations.results) || [];
  return results
    .filter((association) => {
      const types = association.associationTypes || [];
      if (types.length === 0) {
        return true;
      }
      return types.some((type) => Number(type.typeId) === COLLECTION_SITE_LINE_ITEM_TYPE_ID);
    })
    .map((association) => association.toObjectId)
    .filter(Boolean);
}

async function fetchLineItemsByIds(ids, token) {
  if (ids.length === 0) {
    return {};
  }
  const result = await hubspotFetch(`/crm/v3/objects/${LINE_ITEM_OBJECT_TYPE}/batch/read`, token, {
    method: "POST",
    body: {
      inputs: ids.map((id) => ({ id: String(id) })),
      properties: LINE_ITEM_PROPERTIES,
    },
  });
  const byId = {};
  ((result && result.results) || []).forEach((item) => {
    byId[String(item.id)] = item.properties || {};
  });
  logInfo("fetchLineItemsByIds", `${Object.keys(byId).length} de ${ids.length} item(ns) de linha lido(s) em lote`);
  return byId;
}

async function fetchCollectionSites(dealId, token) {
  const associations = await hubspotFetch(
    `/crm/v3/objects/deals/${dealId}/associations/${COLLECTION_SITE_OBJECT_TYPE_ID}`,
    token,
  );
  const results = (associations && associations.results) || [];
  if (results.length === 0) {
    throw new UplogError(
      "MISSING_COLLECTION_SITES",
      `negocio ${dealId} sem local de coleta associado. Associe ao menos um local de coleta antes de enviar para a Uplog.`,
    );
  }
  const query = new URLSearchParams({ properties: COLLECTION_SITE_PROPERTIES.join(",") });
  const sites = await Promise.all(
    results.map(async (association) => {
      const siteId = association.toObjectId || association.id;
      const site = await hubspotFetch(`/crm/v3/objects/${COLLECTION_SITE_OBJECT_TYPE_ID}/${siteId}?${query}`, token);
      const lineItemIds = await fetchLineItemIdsForSite(siteId, token);
      return { id: String(siteId), properties: site.properties || {}, lineItemIds };
    }),
  );

  // Uma unica leitura em lote cobre os itens de linha de todos os locais de coleta.
  const allLineItemIds = [...new Set(sites.flatMap((site) => site.lineItemIds.map((id) => String(id))))];
  const lineItemsById = await fetchLineItemsByIds(allLineItemIds, token);

  const lineItemCountBySite = sites.map((site) => `${site.id}=${site.lineItemIds.length}`).join(", ");
  logInfo(
    "fetchCollectionSites",
    `${sites.length} local(is) de coleta lido(s); itens de linha por local: ${lineItemCountBySite}`,
  );

  return sites.map((site) => ({
    id: site.id,
    properties: site.properties,
    lineItems: site.lineItemIds
      .filter((id) => lineItemsById[String(id)])
      .map((id) => ({ id: String(id), properties: lineItemsById[String(id)] })),
  }));
}

function buildGeneratorPayload(deal) {
  // cpf/cnpj podem vir formatados do HubSpot; onlyDigits remove a formatacao antes
  // de decidir qual dos dois esta preenchido.
  const cnpjCpf = firstNonEmpty(onlyDigits(deal.cpf), onlyDigits(deal.cnpj));
  if (!cnpjCpf) {
    throw new UplogError(
      "MISSING_DOCUMENT",
      "negocio sem cpf nem cnpj. Preencha um dos dois antes de enviar para a Uplog.",
    );
  }
  // Loga so o tipo e a quantidade de digitos do documento, nunca o numero.
  const documentType = onlyDigits(deal.cpf) ? "cpf" : "cnpj";
  logInfo("buildGeneratorPayload", `documento do gerador: ${documentType} com ${cnpjCpf.length} digitos`);
  return {
    cnpjCpf,
    razaoSocial: deal.veo_commercialname__c || "",
    nomeFantasia: deal.nome_fantasia || "",
    codigoCliente: deal.codigo_cliente || "",
    status: deal.status || "",
  };
}

function buildContractPayload(deal, contact, companyPostalCode, collectionSites) {
  // codigoCliente reutiliza o mesmo valor do gerador (decisao confirmada).
  const contactName = firstNonEmpty(contact.firstname, contact.lastname, contact.email);

  const residuosBySite = {};
  const lineItemProblems = [];
  collectionSites.forEach((site) => {
    const built = buildResiduos(site.lineItems, site.id);
    residuosBySite[site.id] = built.residuos;
    lineItemProblems.push(...built.problems);
  });
  if (lineItemProblems.length > 0) {
    throw new UplogError(
      "INVALID_LINE_ITEMS",
      `${lineItemProblems.length} item(ns) de linha com problema: ${lineItemProblems.join("; ")}.`,
    );
  }

  return {
    codigoCliente: deal.codigo_cliente || "",
    codigoCnpj: deal.codigo_da_unidade_da_veolia || "",
    codigoContrato: deal.hs_object_id || "",
    nome: contactName,
    email: contact.email || "",
    telefone: contact.phone || "",
    status: deal.status || "",
    observacao: deal.observacao || "",
    localFatura: {
      codigoLocal: deal.endereco || "",
      titulo: deal.titulo || "",
      email: deal.e_mail_de_contato || "",
      // CEP so com digitos: o HubSpot guarda com traco (ex.: 88000-000), a Uplog espera 88000000.
      cep: onlyDigits(companyPostalCode),
      logradouro: deal.logadouro || "",
      numero: Number(deal.numero) || 0,
      complemento: deal.complemento || "",
      distrito: deal.distrito || "",
      bairro: deal.bairro || "",
      cidade: deal.cidade || "",
      uf: toUf(deal.estado_regiao),
      observacao: deal.observacao || "",
    },
    locaisDeColeta: collectionSites.map((site) => ({
      codigoLocal: String(site.id),
      titulo: site.properties.titulo || "",
      // Premissa: nesta fase o local de coleta reaproveita o e-mail do contato do negocio.
      email: contact.email || "",
      cep: onlyDigits(site.properties.cep),
      distrito: site.properties.distrito || "",
      logradouro: site.properties.logadouro || "",
      numero: site.properties.numero || "",
      complemento: site.properties.complemento || "",
      bairro: site.properties.bairro || "",
      cidade: site.properties.cidade || "",
      uf: toUf(site.properties.estado_regiao),
      observacao: site.properties.observacao || "",
      status: site.properties.status || "",
      residuos: residuosBySite[site.id],
    })),
  };
}

// Serializa o payload em JSON compacto e confere o limite de saida do HubSpot.
function serializeOutput(fieldName, payload) {
  const serialized = JSON.stringify(payload);
  if (serialized.length > MAX_OUTPUT_CHARS) {
    throw new UplogError(
      "PAYLOAD_TOO_LARGE",
      `${fieldName} tem ${serialized.length} caracteres, acima do limite de ${MAX_OUTPUT_CHARS} do HubSpot para um campo de saida.`,
    );
  }
  logInfo("serializeOutput", `${fieldName} com ${serialized.length} caracteres`);
  return serialized;
}

exports.main = async (event) => {
  let unit = "";

  try {
    const token = process.env[HUBSPOT_TOKEN_ENV];
    if (!token) {
      throw new UplogError(
        "MISSING_HUBSPOT_TOKEN",
        `${HUBSPOT_TOKEN_ENV} ausente. Configure a secret com o token do HubSpot da conta Veolia.`,
      );
    }

    const dealId =
      (event && event.object && event.object.objectId) ||
      (event && event.objectId) ||
      (event && event.object && event.object.id);
    if (!dealId) {
      throw new UplogError("MISSING_DEAL_ID", "nao foi possivel identificar o negocio no evento.");
    }
    logInfo("main", `inicio da montagem dos dados do negocio ${dealId}`);

    const deal = await fetchDeal(dealId, token);

    // A unidade e resolvida logo depois da leitura do negocio: se nao casar com o
    // mapa, a action para aqui, sem ler o resto.
    unit = resolveUnit(deal[ROUTING_PROPERTY]);
    logInfo("main", `unidade resolvida=${unit}`);

    const contact = await fetchPrimaryContact(dealId, token);
    const companyPostalCode = await fetchCompanyPostalCode(dealId, token);
    const collectionSites = await fetchCollectionSites(dealId, token);

    const generatorPayload = buildGeneratorPayload(deal);
    const contractPayload = buildContractPayload(deal, contact, companyPostalCode, collectionSites);

    const outputFields = {
      uplog_unidade: unit,
      uplog_payload_gerador: serializeOutput("uplog_payload_gerador", generatorPayload),
      uplog_payload_contrato: serializeOutput("uplog_payload_contrato", contractPayload),
    };

    logInfo(
      "main",
      `dados montados. unidade=${unit} locais=${contractPayload.locaisDeColeta.length}`,
    );
    return { outputFields };
  } catch (error) {
    const code = error && error.code ? error.code : "UNEXPECTED_ERROR";
    const message = error && error.message ? error.message : String(error);
    console.error(`[main] erro [${code}]: ${message}\n`);
    // A action falha de verdade no historico do workflow; as actions 2 e 3 nao recebem
    // payload e recusam o envio.
    throw new Error(`unidade=${unit || "-"} [${code}] ${String(message).slice(0, 500)}`);
  }
};
