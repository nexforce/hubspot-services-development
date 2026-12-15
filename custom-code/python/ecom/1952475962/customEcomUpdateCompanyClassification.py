"""
Script: atualiza a classificação de referência das empresas associadas a um negócio (deal), com a melhor
classificação entre todos os negócios de cada empresa.
Cliente: ecom | Workflow: 1952475962 (lista de workflows em ../sumario.md).
Contexto: custom code action de workflow do HubSpot (Python, beta). Recebe o ID do negócio por input field.
Fluxo: lê as empresas do negócio; para cada empresa, lê todos os negócios associados e a propriedade
classificacao_do_negocio de cada um; grava a melhor em classificacao_de_referencia_da_empresa.
Regra: a ordem, da melhor para a pior, é A1, A2, B, C. Qualquer outro valor é ignorado. Empresa sem nenhum
negócio classificado não é alterada: o valor que ela já tinha continua, como no Node.
Entradas (input fields; cadastre na action com estes nomes):
- deal_id: ID do negócio.
Saídas (sempre devolvidas; cadastre na action com estes tipos):
- empresas_atualizadas (número): quantas empresas foram gravadas.
- empresas_sem_classificacao (número): quantas empresas não tinham nenhum negócio classificado.
- falhas (texto): as falhas separadas por " | ", mesmo nome do Node. Vazio sem erro.
- houve_erro (booleano): true quando houve qualquer falha, mesmo com outras empresas atualizadas. Usado na
  ramificação que notifica o responsável.
- mensagem_erro (texto): o negócio e as falhas. Vazio sem erro.
Não há saída erro_de_dados: negócio sem empresa e empresa sem negócio classificado não são erro, então toda
falha daqui é técnica (HubSpot fora, acesso negado, secret ou deal_id faltando).
Secret usada: HUBSPOT_WORKFLOWS, com leitura de negócios e leitura e escrita de empresas.
Falha parcial: se a leitura de qualquer negócio de uma empresa falha, essa empresa não é gravada, para não
receber uma classificação menor que a correta. As outras empresas seguem.
Convertido do custom code Node do portal, com cinco mudanças:
- os negócios são lidos em lotes de 100, em uma chamada por lote. O Node fazia uma chamada por negócio, uma
  depois da outra, e uma empresa com muitos negócios podia passar do limite de 20 segundos da action;
- o script tenta de novo, uma vez, quando o HubSpot falha. O Node não tentava de novo;
- a falta da secret não interrompe mais a action: ela termina sempre com SUCCESS e informa o erro em
  houve_erro e mensagem_erro, como nos outros workflows da ecom;
- deal_id não numérico vira erro com o motivo, sem chamar a API;
- cada etapa registra log. O Node não registrava nenhum.
Novas tentativas: as leituras e a gravação do mesmo valor podem ser repetidas sem efeito colateral, então o
script repete em 429, 5XX e falha de rede, dentro de um orçamento de 18 segundos, abaixo do limite de 20
segundos da action. As empresas que não couberem no orçamento entram em falhas.
Logs: toda função que chama a API registra início, fim e erro, com o nome da operação e o tempo gasto, sem a
URL chamada. Nunca registram o token.
"""
import os
import time

import requests

HUBSPOT_BASE_URL = "https://api.hubapi.com"
DEAL_CLASSIFICATION_PROPERTY = "classificacao_do_negocio"
COMPANY_CLASSIFICATION_PROPERTY = "classificacao_de_referencia_da_empresa"
# Da melhor para a pior.
CLASSIFICATIONS_BEST_FIRST = ["A1", "A2", "B", "C"]
ASSOCIATIONS_PAGE_SIZE = 500
DEAL_BATCH_SIZE = 100

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 2
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
MAX_ERROR_MESSAGE_LENGTH = 1000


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
    # Todas as chamadas daqui podem ser repetidas sem efeito colateral: são leituras ou a gravação do mesmo valor.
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
    # Ponto e vírgula, porque " | " separa as falhas na saída.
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


def list_associated_ids(from_type, from_id, to_type, hubspot_token, deadline):
    function_name = "list_associated_ids"
    start_time = time.monotonic()
    log(function_name, f"início: {from_type} {from_id} para {to_type}")
    associated_ids = []
    params = {"limit": ASSOCIATIONS_PAGE_SIZE}
    while True:
        page = send_request(
            f"HubSpot associações de {from_type} com {to_type}",
            "GET",
            f"{HUBSPOT_BASE_URL}/crm/v4/objects/{from_type}/{from_id}/associations/{to_type}",
            headers=hubspot_headers(hubspot_token),
            deadline=deadline,
            params=params,
        ).json()
        associated_ids.extend(str(result["toObjectId"]) for result in page.get("results") or [])
        next_page_cursor = ((page.get("paging") or {}).get("next") or {}).get("after")
        if not next_page_cursor:
            break
        params = {"limit": ASSOCIATIONS_PAGE_SIZE, "after": next_page_cursor}
    # Remove repetidos sem mudar a ordem: o lote de leitura não deve receber o mesmo ID duas vezes.
    associated_ids = list(dict.fromkeys(associated_ids))
    log(function_name, f"fim: {len(associated_ids)} {to_type} em {from_type} {from_id}, {elapsed_since(start_time)}")
    return associated_ids


def read_deal_classifications(deal_ids, hubspot_token, deadline):
    function_name = "read_deal_classifications"
    start_time = time.monotonic()
    log(function_name, f"início: {len(deal_ids)} negócios")
    classifications_by_deal_id = {}
    for batch_start in range(0, len(deal_ids), DEAL_BATCH_SIZE):
        batch_ids = deal_ids[batch_start:batch_start + DEAL_BATCH_SIZE]
        body = send_request(
            "HubSpot leitura de negócios em lote",
            "POST",
            f"{HUBSPOT_BASE_URL}/crm/v3/objects/deals/batch/read",
            headers=hubspot_headers(hubspot_token),
            deadline=deadline,
            json_body={
                "properties": [DEAL_CLASSIFICATION_PROPERTY],
                "inputs": [{"id": deal_id} for deal_id in batch_ids],
            },
        ).json()
        for deal in body.get("results") or []:
            classification = (deal.get("properties") or {}).get(DEAL_CLASSIFICATION_PROPERTY)
            classifications_by_deal_id[str(deal["id"])] = str(classification or "").strip()
    # O lote responde com sucesso mesmo quando algum negócio não pôde ser lido, só deixa ele de fora.
    unread_deal_ids = [deal_id for deal_id in deal_ids if deal_id not in classifications_by_deal_id]
    if unread_deal_ids:
        log(function_name, f"fim com erro: {len(unread_deal_ids)} de {len(deal_ids)} negócios não lidos, {elapsed_since(start_time)}")
        raise ValueError(f"{len(unread_deal_ids)} não lidos ({', '.join(unread_deal_ids[:5])})")
    log(function_name, f"fim: {len(classifications_by_deal_id)} negócios lidos, {elapsed_since(start_time)}")
    return list(classifications_by_deal_id.values())


def choose_best_classification(classifications):
    for classification in CLASSIFICATIONS_BEST_FIRST:
        if classification in classifications:
            return classification
    return ""


def update_company_classification(company_id, classification, hubspot_token, deadline):
    function_name = "update_company_classification"
    start_time = time.monotonic()
    log(function_name, f"início: empresa {company_id}, classificação {classification}")
    send_request(
        "HubSpot atualização da empresa",
        "PATCH",
        f"{HUBSPOT_BASE_URL}/crm/v3/objects/companies/{company_id}",
        headers=hubspot_headers(hubspot_token),
        deadline=deadline,
        json_body={"properties": {COMPANY_CLASSIFICATION_PROPERTY: classification}},
    )
    log(function_name, f"fim: empresa {company_id} atualizada, {elapsed_since(start_time)}")


def process_company(company_id, hubspot_token, deadline):
    # Devolve True quando a empresa foi gravada e False quando nenhum negócio dela tem classificação.
    function_name = "process_company"
    current_step = f"negócios da empresa {company_id}"
    try:
        deal_ids = list_associated_ids("companies", company_id, "deals", hubspot_token, deadline)
        current_step = f"leitura dos negócios da empresa {company_id}"
        classifications = read_deal_classifications(deal_ids, hubspot_token, deadline)
        best_classification = choose_best_classification(classifications)
        if not best_classification:
            log(function_name, f"empresa {company_id}: nenhum dos {len(deal_ids)} negócios tem classificação, empresa não alterada")
            return False
        current_step = f"atualização da empresa {company_id}"
        update_company_classification(company_id, best_classification, hubspot_token, deadline)
        return True
    except Exception as error:
        raise RuntimeError(f"{current_step}: {describe_error(error)}") from error


def build_output(deal_id, updated_count, unclassified_count, failures):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro e mensagem_erro, para a ramificação do workflow
    # notificar o responsável, em vez de interromper a automação.
    failures_text = " | ".join(failures)
    error_message = f"Negócio {deal_id or '?'}: {failures_text}" if failures else ""
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "empresas_atualizadas": updated_count,
            "empresas_sem_classificacao": unclassified_count,
            "falhas": failures_text[:MAX_ERROR_MESSAGE_LENGTH],
            "houve_erro": bool(failures),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
        }
    }


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    current_step = "validação das entradas"
    deal_id = ""
    updated_count = 0
    unclassified_count = 0
    failures = []
    try:
        deal_id = str(((event or {}).get("inputFields") or {}).get("deal_id") or "").strip()
        hubspot_token = os.getenv("HUBSPOT_WORKFLOWS")
        missing_inputs = [] if deal_id else ["input field deal_id"]
        if not hubspot_token:
            missing_inputs.append("secret HUBSPOT_WORKFLOWS")
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")
        if not deal_id.isdigit():
            raise ValueError(f"input field deal_id não é numérico: '{deal_id[:50]}'")

        current_step = "empresas do negócio"
        company_ids = list_associated_ids("deals", deal_id, "companies", hubspot_token, deadline)
        if not company_ids:
            log(function_name, f"negócio {deal_id} sem empresa associada, nada a atualizar")

        for company_id in company_ids:
            try:
                if process_company(company_id, hubspot_token, deadline):
                    updated_count += 1
                else:
                    unclassified_count += 1
            except RuntimeError as error:
                # A falha de uma empresa não impede as outras.
                log(function_name, f"falha: {error}")
                failures.append(str(error))
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, a automação segue e o erro é notificado.
        failures.append(f"{current_step}: {describe_error(error)}")
        log(function_name, f"falha: {failures[-1]}")

    result = "fim com erro" if failures else "fim"
    log(
        function_name,
        f"{result}: negócio {deal_id or '?'}, {updated_count} empresas atualizadas, "
        f"{unclassified_count} sem classificação, {len(failures)} falhas, {elapsed_since(start_time)}",
    )
    return build_output(deal_id, updated_count, unclassified_count, failures)
