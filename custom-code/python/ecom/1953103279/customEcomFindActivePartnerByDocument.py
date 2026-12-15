"""
Script: procura um parceiro em aberto com o mesmo CPF ou CNPJ informado no formulário e devolve o tipo do documento.
Cliente: ecom | Workflow: 1953103279 (lista de workflows em ../sumario.md). Action 56, a primeira do workflow.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de contato. Roda quando o contato envia o
formulário de parceiros. Se já há parceiro em aberto, o workflow avisa o responsável; se não há, segue para criar um.
Regra: parceiro em aberto é o do objeto personalizado 2-28091991 em qualquer etapa, menos Desqualificado. O script
confere só o tamanho do documento; os dígitos verificadores são conferidos na etapa Validação Inicial.
- CPF: 11 números.
- CNPJ: 12 letras ou números e 2 números no fim. Só com números e 13 dígitos, completa o zero inicial.
- Ponto, traço, barra e espaço são ignorados na entrada. No parceiro, a propriedade cnpj guarda o texto como foi
  digitado, então a busca procura o documento só com os caracteres, com a pontuação padrão e como veio no formulário.
Entradas (input fields; cadastre na action com estes nomes):
- cpf_ou_cnpj_do_parceiro: a propriedade de mesmo nome do contato (CPF ou CNPJ do Parceiro).
Saídas (cadastre na action com estes tipos):
- documentType (enumeração com as opções CNPJ e CPF): o tipo do documento. Não é devolvida em INVALID_DOCUMENT.
- isActivePartner (booleano): true só em FOUND. A ramificação da action 58 compara este valor com true.
- reason (texto): o código do resultado, " | " e o detalhe. Mudar um código aqui exige mudar a ramificação.
  FOUND             há parceiro em aberto com este documento.
  NOT_FOUND         a busca funcionou e não há parceiro em aberto com este documento.
  INVALID_DOCUMENT  documento vazio ou que não tem formato de CPF nem de CNPJ. Nada foi procurado.
  FAILED            a busca não funcionou, então não se sabe se o parceiro existe. Não crie parceiro neste caso.
Secret usada: ACCESS_TOKEN_HUBSPOT, com leitura do objeto personalizado de parceiros.
Convertido do custom code Node do portal, com quatro correções:
- procura só na propriedade cnpj. O Node procurava também em cpf_ou_cnpj_do_parceiro_, que não existe no parceiro, e
  num nome provisório (Q-05). O HubSpot recusava a busca inteira com erro 400, e nenhum parceiro era encontrado;
- encontra o parceiro com ou sem pontuação no documento. O Node só achava o texto idêntico;
- descobre o tipo sem contar a pontuação. O Node dava CPF para CNPJ com pontuação, e CNPJ para CPF com pontuação;
- separa falha de parceiro não encontrado, em reason, e devolve isActivePartner como booleano, não como Sim ou Não.
Novas tentativas: a busca é só leitura, então o script tenta de novo, uma vez, em 429, 5XX e falha de rede.
Logs: registram início, fim e erro da chamada à API, com o tempo gasto, e só IDs de parceiro. Nunca o token nem o
documento.
"""
import os
import re
import time

import requests

HUBSPOT_BASE_URL = "https://api.hubapi.com"
PARTNER_OBJECT_TYPE_ID = "2-28091991"
PARTNER_DOCUMENT_PROPERTY = "cnpj"
DISQUALIFIED_STAGE_ID = "1311273992"
SEARCH_LIMIT = 10

RESULT_FOUND = "FOUND"
RESULT_NOT_FOUND = "NOT_FOUND"
RESULT_INVALID_DOCUMENT = "INVALID_DOCUMENT"
RESULT_FAILED = "FAILED"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 2
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
MAX_REASON_LENGTH = 1000


def log(function_name, message):
    print(f"[{function_name}] {message}")


def elapsed_since(start_time):
    return f"{time.monotonic() - start_time:.2f}s"


def describe_no_retry_reason(status_code):
    if status_code in (400, 422):
        return "erro nos dados enviados"
    if status_code in (401, 403):
        return "acesso negado"
    if status_code == 404:
        return "registro não encontrado"
    if status_code >= 500:
        return "erro no servidor do HubSpot"
    return "pedido recusado"


def send_request(operation, method, url, headers, deadline, params=None, json_body=None):
    # Todas as chamadas daqui podem ser repetidas sem efeito colateral: são leituras.
    function_name = "send_request"
    start_time = time.monotonic()
    log(function_name, f"início: {operation}")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        has_next_attempt = attempt < MAX_ATTEMPTS
        next_attempt_note = f"nova tentativa em {RETRY_WAIT_SECONDS}s (tentativa {attempt + 1} de {MAX_ATTEMPTS})"
        attempt_read_timeout = min(READ_TIMEOUT_SECONDS, deadline - time.monotonic() - CONNECT_TIMEOUT_SECONDS)
        if attempt_read_timeout < 1:
            log(function_name, f"fim com erro: sem tempo para {operation} dentro do limite da action, {elapsed_since(start_time)}")
            raise TimeoutError("sem tempo dentro do limite da action")

        try:
            response = requests.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
                timeout=(CONNECT_TIMEOUT_SECONDS, attempt_read_timeout),
            )
        except (requests.ConnectionError, requests.Timeout) as error:
            if not has_next_attempt:
                log(function_name, f"fim com erro: {operation} sem resposta ({type(error).__name__}) após {attempt} tentativas, {elapsed_since(start_time)}")
                raise
            log(function_name, f"{operation}: sem resposta ({type(error).__name__}), {next_attempt_note}")
        else:
            status_code = response.status_code
            if response.ok:
                log(function_name, f"fim: {operation} respondeu {status_code}, {elapsed_since(start_time)}")
                return response
            if status_code in TRANSIENT_STATUS_CODES and has_next_attempt:
                log(function_name, f"{operation}: resposta {status_code}, {next_attempt_note}")
            else:
                if status_code in TRANSIENT_STATUS_CODES:
                    reason = f"após {attempt} tentativas"
                else:
                    reason = f"{describe_no_retry_reason(status_code)}, sem nova tentativa"
                log(function_name, f"fim com erro: {operation} respondeu {status_code} ({reason}), {elapsed_since(start_time)}")
                response.raise_for_status()
        time.sleep(RETRY_WAIT_SECONDS)


def describe_http_error(response):
    # O HubSpot responde em JSON com message, category, correlationId e, às vezes, errors[].message (por
    # exemplo, os escopos que faltam). Em qualquer corpo que não seja JSON, usa a descrição do status.
    status_code = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not body.get("message"):
        return f"HTTP {status_code}: {describe_no_retry_reason(status_code)}"
    details = [str(body["message"])]
    for detail in body.get("errors") or []:
        detail_message = isinstance(detail, dict) and detail.get("message")
        if detail_message and detail_message not in details:
            details.append(str(detail_message))
        # context traz o que faltou, por exemplo {"requiredGranularScopes": [...]} num 403 de escopo.
        detail_context = isinstance(detail, dict) and detail.get("context")
        if isinstance(detail_context, dict):
            for context_name, context_values in detail_context.items():
                if isinstance(context_values, list):
                    context_values = ", ".join(str(value) for value in context_values)
                details.append(f"{context_name}: {context_values}")
    if body.get("category"):
        details.append(f"categoria {body['category']}")
    if body.get("correlationId"):
        details.append(f"correlationId {body['correlationId']}")
    # Ponto e vírgula, porque " | " separa o código dos detalhes na saída reason, e a ramificação o procura.
    return f"HTTP {status_code}: {'; '.join(details)}"


def describe_error(error):
    # Resumo do erro para o log e as saídas, sem URL nem token.
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return describe_http_error(error.response)
    # Resposta que não é JSON também é ValueError no requests, mas a mensagem dela não ajuda quem lê.
    if isinstance(error, requests.RequestException):
        return type(error).__name__
    if isinstance(error, (ValueError, TimeoutError)):
        return str(error)
    return type(error).__name__


def hubspot_headers(hubspot_token):
    return {"Authorization": f"Bearer {hubspot_token}"}


def identify_document(raw_document):
    # Devolve o tipo e o documento sem pontuação, ou tipo vazio quando o formato não é de CPF nem de CNPJ.
    document = re.sub(r"[.\-/\s]", "", raw_document)
    if re.fullmatch(r"[0-9]{11}", document):
        return "CPF", document
    if re.fullmatch(r"[0-9]{13}", document):
        document = document.zfill(14)
    if re.fullmatch(r"[A-Za-z0-9]{12}[0-9]{2}", document):
        return "CNPJ", document
    return "", document


def build_document_variants(document_type, document, raw_document):
    variants = [document, raw_document]
    if document_type == "CPF":
        variants.append(f"{document[:3]}.{document[3:6]}.{document[6:9]}-{document[9:]}")
    else:
        variants.append(f"{document[:2]}.{document[2:5]}.{document[5:8]}/{document[8:12]}-{document[12:]}")
        if document.isdigit() and document.startswith("0"):
            variants.append(document[1:])
    # O operador IN do HubSpot exige texto em minúsculas e não diferencia maiúsculas no valor guardado.
    return list(dict.fromkeys(variant.lower() for variant in variants))


def search_open_partners(document_variants, hubspot_token, deadline):
    # Devolve os IDs dos parceiros em aberto, do mais recente para o mais antigo.
    body = send_request(
        "HubSpot busca de parceiro pelo documento",
        "POST",
        f"{HUBSPOT_BASE_URL}/crm/v3/objects/{PARTNER_OBJECT_TYPE_ID}/search",
        headers=hubspot_headers(hubspot_token),
        deadline=deadline,
        json_body={
            "filterGroups": [
                {
                    "filters": [
                        {"propertyName": PARTNER_DOCUMENT_PROPERTY, "operator": "IN", "values": document_variants},
                        {"propertyName": "hs_pipeline_stage", "operator": "NOT_IN", "values": [DISQUALIFIED_STAGE_ID]},
                    ]
                }
            ],
            "properties": ["hs_pipeline_stage"],
            "sorts": [{"propertyName": "hs_createdate", "direction": "DESCENDING"}],
            "limit": SEARCH_LIMIT,
        },
    ).json()
    return [str(partner["id"]) for partner in body["results"]]


def build_output(result_code, detail, document_type):
    # Sempre SUCCESS: a ramificação do workflow decide por isActivePartner e pelo código no começo de reason.
    output_fields = {
        "hs_execution_state": "SUCCESS",
        "isActivePartner": result_code == RESULT_FOUND,
        "reason": f"{result_code} | {detail}"[:MAX_REASON_LENGTH],
    }
    if document_type:
        output_fields["documentType"] = document_type
    return {"outputFields": output_fields}


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    document_type = ""
    try:
        input_fields = (event or {}).get("inputFields") or {}
        raw_document = str(input_fields.get("cpf_ou_cnpj_do_parceiro") or "").strip()
        document_type, document = identify_document(raw_document)
        if not document_type:
            result_code = RESULT_INVALID_DOCUMENT
            detail = f"documento com {len(document)} caracteres, sem pontuação" if document else "documento vazio"
        else:
            hubspot_token = os.getenv("ACCESS_TOKEN_HUBSPOT")
            if not hubspot_token:
                raise ValueError("faltando secret ACCESS_TOKEN_HUBSPOT")
            document_variants = build_document_variants(document_type, document, raw_document)
            partner_ids = search_open_partners(document_variants, hubspot_token, deadline)
            if partner_ids:
                result_code, detail = RESULT_FOUND, f"{document_type}, parceiro em aberto: {', '.join(partner_ids)}"
            else:
                result_code, detail = RESULT_NOT_FOUND, f"{document_type}, nenhum parceiro em aberto"
    except Exception as error:
        # Rede de segurança: qualquer falha vira FAILED, para a ramificação não tratar como parceiro novo.
        result_code, detail = RESULT_FAILED, f"busca do parceiro: {describe_error(error)}"

    log(function_name, f"fim: {result_code}, {detail}, {elapsed_since(start_time)}")
    return build_output(result_code, detail, document_type)
