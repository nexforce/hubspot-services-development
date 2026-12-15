// Action 3 de 3 da integracao Veolia -> Uplog: cria o contrato.
// Cliente Veolia, conta HubSpot 43565069 (plano STANDARD, sem sandbox).
// Workflow de negocio 1922904599 ([DEV] Integracao UPLOG). Roda depois de
// buildUplogPayloads.js (action 1) e createUplogGenerator.js (action 2).
//
// O que faz: faz login na Uplog da unidade recebida e envia o payload do contrato (local de fatura, locais de
// coleta e residuos) montado pela action 1. Nao le nem grava nada no HubSpot.
//
// Ambiente: trocado manualmente na constante UPLOG_ENVIRONMENT logo abaixo ("hom" ou
// "prod"). Precisa ter o mesmo valor em createUplogGenerator.js.
//
// Secrets usadas (nomes, valores nunca no codigo):
//   UPLOG_HOMOLOGACAO_USERNAME / UPLOG_HOMOLOGACAO_PASSWORD (login da Uplog, homologacao)
//   UPLOG_PROD_USERNAME / UPLOG_PROD_PASSWORD (login da Uplog, producao)
//   UPLOG_<UNIDADE>_BASE_URL_HOMOLOGACAO / _PRODUCAO
//
// Campos de entrada (configurados na action):
//   uplog_unidade            unidade resolvida (action 1)
//   uplog_payload_contrato   JSON do contrato (action 1)
// Campo de saida (string):
//   uplog_contrato_id   id devolvido pela Uplog (ex.: 20840)
//
// Em qualquer falha a action lanca excecao. Para reagir ao resultado, use uma
// ramificacao pelo sucesso ou falha desta action no workflow.
//
// Runtime: Node 24, CommonJS. Usa fetch nativo.
//
// O login e o envio com nova tentativa (loginToUplog, interpretUplogResponse,
// isAuthenticationFailure, postUplog), UPLOG_ENVIRONMENT, ENV_CONFIG e UNIT_BASE_URL sao copias dos de
// createUplogGenerator.js: uma mudanca em qualquer um deles precisa ser feita nos dois
// arquivos.

// Ambiente ativo da integracao. Alterar manualmente aqui antes de colar no portal.
const UPLOG_ENVIRONMENT = "hom";

const CONTRACT_PATH = "/wp-json/api/v11/contrato";

const ENV_CONFIG = {
  hom: {
    username: process.env.UPLOG_HOMOLOGACAO_USERNAME,
    password: process.env.UPLOG_HOMOLOGACAO_PASSWORD,
  },
  prod: {
    username: process.env.UPLOG_PROD_USERNAME,
    password: process.env.UPLOG_PROD_PASSWORD,
  },
};

// Base URL por unidade e ambiente. As chaves batem com UNIT_MAP da action 1.
const UNIT_BASE_URL = {
  floripa: {
    hom: process.env.UPLOG_FLORIPA_BASE_URL_HOMOLOGACAO,
    prod: process.env.UPLOG_FLORIPA_BASE_URL_PRODUCAO,
  },
  alagoas: {
    hom: process.env.UPLOG_ALAGOAS_BASE_URL_HOMOLOGACAO,
    prod: process.env.UPLOG_ALAGOAS_BASE_URL_PRODUCAO,
  },
};

const MAX_ATTEMPTS = 3;
const RETRY_BASE_DELAY_MS = 500;

class UplogError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "UplogError";
    this.code = code;
  }
}

// Log de sucesso de cada etapa, no formato "[funcao] mensagem", seguido de uma linha
// em branco. Nunca recebe token, senha ou endpoint. Dados do cliente so aparecem no log
// do payload enviado, em main.
function logInfo(functionName, message) {
  console.log(`[${functionName}] ${message}\n`);
}

function delay(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

function isTransientStatus(status) {
  return status === 429 || status >= 500;
}

function resolveEnvironment() {
  const environment = String(UPLOG_ENVIRONMENT).trim().toLowerCase();
  if (environment !== "hom" && environment !== "prod") {
    throw new UplogError("INVALID_ENVIRONMENT", `UPLOG_ENVIRONMENT invalido: '${environment}'. Use 'hom' ou 'prod'.`);
  }
  return environment;
}

function resolveCredentials(unit, environment) {
  if (!UNIT_BASE_URL[unit]) {
    throw new UplogError("UNIT_NOT_RESOLVED", `unidade '${unit || ""}' recebida da action 1 nao existe em UNIT_BASE_URL.`);
  }
  const login = ENV_CONFIG[environment];
  const credentials = {
    baseUrl: UNIT_BASE_URL[unit][environment],
    username: login && login.username,
    password: login && login.password,
  };
  const missing = ["baseUrl", "username", "password"].filter((field) => !credentials[field]);
  if (missing.length > 0) {
    throw new UplogError(
      "MISSING_CREDENTIALS",
      `credenciais ausentes para a unidade '${unit}' no ambiente '${environment}': ${missing.join(", ")}.`,
    );
  }
  return {
    baseUrl: credentials.baseUrl.replace(/\/+$/, ""),
    username: credentials.username,
    password: credentials.password,
  };
}

function parsePayload(fieldName, rawValue) {
  if (!rawValue || String(rawValue).trim() === "") {
    throw new UplogError("MISSING_PAYLOAD", `${fieldName} vazio. Confira se a action 1 terminou com sucesso e se o campo de entrada esta configurado.`);
  }
  try {
    return JSON.parse(rawValue);
  } catch (parseError) {
    throw new UplogError("INVALID_PAYLOAD", `${fieldName} nao e um JSON valido: ${parseError.message}`);
  }
}

async function loginToUplog(credentials) {
  // Login e POST com JSON { username, password } no corpo. GET com query string
  // retorna 404 na API real, por isso nao e usado.
  const response = await fetch(`${credentials.baseUrl}/wp-json/jwt-auth/v1/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: credentials.username, password: credentials.password }),
  });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 || response.status === 403) {
    throw new UplogError(
      "UPLOG_LOGIN_FAILED",
      `credencial da Uplog recusada (HTTP ${response.status}): ${body.code || ""} ${body.message || ""}`.trim(),
    );
  }
  if (!response.ok || !body.token) {
    throw new UplogError(
      "UPLOG_LOGIN_FAILED",
      `login na Uplog falhou (HTTP ${response.status}): ${body.code || ""} ${body.message || ""}`.trim(),
    );
  }
  logInfo("loginToUplog", `login na Uplog OK (HTTP ${response.status})`);
  return body.token;
}

function interpretUplogResponse(body) {
  // Sucesso e qualquer "response" truthy: o booleano true ou o id numerico do
  // registro criado. Erro traz response: false, e corpo vazio tambem conta como falha.
  const rawResponse = body ? body.response : undefined;
  return {
    ok: Boolean(rawResponse),
    recordId:
      rawResponse !== undefined && rawResponse !== null && typeof rawResponse !== "boolean"
        ? String(rawResponse)
        : "",
    code: body && body.code !== undefined ? String(body.code) : "",
    message: body && body.message !== undefined ? String(body.message) : "",
    status: body && body.data && body.data.status !== undefined ? body.data.status : null,
  };
}

// Diz se a Uplog recusou o token. Ela devolve token invalido como HTTP 403 com code
// jwt_auth_*, e erro de cadastro como HTTP 401 com code proprio (ex.: CI01, C02, GI02).
// Por isso o status sozinho nao basta: um 401 com code proprio nao e falha de login.
function isAuthenticationFailure(status, body) {
  if (status !== 401 && status !== 403) {
    return false;
  }
  const errorCode = body && body.code ? String(body.code) : "";
  return errorCode === "" || errorCode.startsWith("jwt_auth_");
}

// Executa um POST de negocio na Uplog. Reautentica UMA vez quando o token e recusado,
// aplica backoff em 429/5xx com no maximo 3 tentativas, e para sem loop em erro de cadastro.
async function postUplog(credentials, path, payload, getToken, stepName) {
  let token = await getToken();
  let reauthenticated = false;
  let attempt = 0;

  while (attempt < MAX_ATTEMPTS) {
    attempt += 1;
    const response = await fetch(`${credentials.baseUrl}${path}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    logInfo("postUplog", `${stepName} tentativa ${attempt}/${MAX_ATTEMPTS}: HTTP ${response.status}`);

    if (isTransientStatus(response.status)) {
      if (attempt < MAX_ATTEMPTS) {
        logInfo("postUplog", `${stepName} HTTP ${response.status} temporario; nova tentativa em ${RETRY_BASE_DELAY_MS * attempt} ms`);
        await delay(RETRY_BASE_DELAY_MS * attempt);
        continue;
      }
      const errorText = await response.text();
      throw new UplogError(
        "UPLOG_TRANSIENT_EXHAUSTED",
        `Uplog respondeu HTTP ${response.status} apos ${MAX_ATTEMPTS} tentativas: ${errorText.slice(0, 300)}`,
      );
    }

    const body = await response.json().catch(() => ({}));

    if (isAuthenticationFailure(response.status, body)) {
      if (!reauthenticated) {
        logInfo("postUplog", `${stepName} teve o token recusado (HTTP ${response.status}); reautenticando uma vez`);
        reauthenticated = true;
        token = await getToken(true);
        attempt = 0;
        continue;
      }
      throw new UplogError(
        "UPLOG_UNAUTHORIZED",
        `Uplog rejeitou a autenticacao (HTTP ${response.status}) apos reautenticar: ${body.code || ""} ${body.message || ""}`.trim(),
      );
    }

    const interpreted = interpretUplogResponse(body);
    if (interpreted.status !== null && isTransientStatus(Number(interpreted.status)) && attempt < MAX_ATTEMPTS) {
      logInfo("postUplog", `${stepName} data.status ${interpreted.status} temporario; nova tentativa em ${RETRY_BASE_DELAY_MS * attempt} ms`);
      await delay(RETRY_BASE_DELAY_MS * attempt);
      continue;
    }

    return { httpStatus: response.status, interpreted };
  }

  throw new UplogError("UPLOG_UNEXPECTED", "envio para a Uplog terminou sem resposta.");
}

exports.main = async (event) => {
  const inputFields = (event && event.inputFields) || {};
  const unit = String(inputFields.uplog_unidade || "").trim();

  try {
    // Esta action so roda no caminho de sucesso da ramificacao posta depois da
    // action 2 no workflow: o contrato so e enviado depois de um gerador confirmado.
    const environment = resolveEnvironment();
    const credentials = resolveCredentials(unit, environment);
    const contractPayload = parsePayload("uplog_payload_contrato", inputFields.uplog_payload_contrato);
    const siteCount = Array.isArray(contractPayload.locaisDeColeta) ? contractPayload.locaisDeColeta.length : 0;
    logInfo("main", `inicio do envio do contrato; unidade=${unit} ambiente=${environment} locais=${siteCount}`);
    // JSON.stringify, nunca console.log(objeto): o Node trunca estruturas aninhadas a
    // partir do terceiro nivel e esconderia locaisDeColeta[].residuos.
    logInfo("main", `Payload de contrato: ${JSON.stringify(contractPayload, null, 2)}`);

    let cachedToken = null;
    const getToken = async (forceRefresh) => {
      if (forceRefresh || !cachedToken) {
        cachedToken = await loginToUplog(credentials);
      }
      return cachedToken;
    };

    const result = await postUplog(credentials, CONTRACT_PATH, contractPayload, getToken, "contrato");
    if (!result.interpreted.ok) {
      throw new UplogError(
        "UPLOG_CONTRACT_FAILED",
        `contrato nao confirmado (HTTP ${result.httpStatus}, code ${result.interpreted.code || "-"}, message ${result.interpreted.message || "-"}, data.status ${result.interpreted.status ?? "-"}).`,
      );
    }
    logInfo(
      "main",
      `contrato criado na Uplog (HTTP ${result.httpStatus}, data.status ${result.interpreted.status ?? "-"})`,
    );
    logInfo("main", `Uplog OK. unidade=${unit} gerador=true contrato=true locais=${siteCount}`);

    return {
      outputFields: {
        uplog_contrato_id: result.interpreted.recordId,
      },
    };
  } catch (error) {
    const code = error && error.code ? error.code : "UNEXPECTED_ERROR";
    const message = error && error.message ? error.message : String(error);
    console.error(`[main] erro [${code}]: ${message}\n`);
    // A action falha de verdade no historico do workflow. Com a action 2 em verde e
    // esta em vermelho, o gerador ja existe na Uplog e o contrato precisa de
    // acompanhamento manual.
    throw new Error(`unidade=${unit || "-"} contrato=false [${code}] ${String(message).slice(0, 500)}`);
  }
};
