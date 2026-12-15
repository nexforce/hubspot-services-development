"""
Script: associa o serviço ao negócio (deal) encontrado pela action 6.
Cliente: ecom | Workflow: 1952473669 (lista de workflows em ../sumario.md). Action 8.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de serviço (service, 0-162). Roda
quando o serviço interno de Migração é criado.
Fluxo: cria a associação padrão entre serviço e negócio (tipo 794, definido pelo HubSpot).
Entradas (input fields; cadastre na action com estes nomes):
- dealId: ID do negócio, a saída dealId da action 6 (customEcomGetDealByUC.py).
- ucId: ID da UC, a saída ucId da action 1 (customEcomGetUCByService.py). Não é usado na associação, só
  repassado na saída.
Saídas (sempre devolvidas; cadastre na action com estes tipos):
- ucId (texto): o mesmo ID recebido na entrada, como no Node, para as actions seguintes que já usam essa
  saída. É devolvido também quando a associação falha.
- houve_erro (booleano): true quando a associação falhou. Usado na ramificação que notifica o responsável.
- mensagem_erro (texto): o serviço, a etapa que falhou e o motivo. Vazio sem erro.
Não há saída erro_de_dados: serviço sem UC e UC sem negócio já são tratados nas actions 1 e 6, então todo erro
daqui é técnico (HubSpot fora, acesso negado, secret ou dealId faltando, registro excluído no meio do fluxo).
Secret usada: SERVICE_API_TOKEN, com permissão de escrita em serviços e negócios.
Convertido do custom code Node do portal, com quatro mudanças:
- a falha não interrompe mais a action: ela termina sempre com SUCCESS e informa o erro em houve_erro e
  mensagem_erro, como nos outros workflows da ecom. O workflow precisa de uma ramificação em houve_erro;
- o script tenta de novo quando o HubSpot falha. O Node trocava o erro original por um genérico, sem o código
  da resposta, e com isso perdia a nova tentativa que o comentário dele prometia;
- dealId e ID do serviço são validados antes da chamada: vazio ou não numérico vira erro com o motivo;
- o log não imprime mais a resposta inteira da API, só os IDs do serviço e do negócio.
Novas tentativas: associar de novo os mesmos registros não cria associação duplicada, então o script repete em
429, 5XX e falha de rede, dentro de um orçamento de 18 segundos, abaixo do limite de 20 segundos da action.
Logs: toda função que chama a API registra início, fim e erro, com o nome da operação e o tempo gasto, sem a
URL chamada. Nunca registram o token.
"""
import os
import time

import requests

HUBSPOT_BASE_URL = "https://api.hubapi.com"
# Associação padrão de serviço para negócio, definida pelo HubSpot.
SERVICE_TO_DEAL_ASSOCIATION_TYPE_ID = 794
ASSOCIATION_OPERATION = "HubSpot associação do serviço com o negócio"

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


def send_put(operation, url, headers, payload, deadline):
    # Repetir a mesma associação não duplica nada, então é seguro em 429, 5XX e falha de rede. O log só cita tentativas quando há uma nova.
    function_name = "send_put"
    start_time = time.monotonic()
    log(function_name, f"início: {operation}")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        has_next_attempt = attempt < MAX_ATTEMPTS
        next_attempt_note = f"nova tentativa em {RETRY_WAIT_SECONDS}s (tentativa {attempt + 1} de {MAX_ATTEMPTS})"
        attempt_read_timeout = min(READ_TIMEOUT_SECONDS, deadline - time.monotonic() - CONNECT_TIMEOUT_SECONDS)
        if attempt_read_timeout < 1:
            log(function_name, f"fim com erro: sem tempo para {operation} dentro do limite da action, {elapsed_since(start_time)}")
            raise TimeoutError(f"Sem tempo para {operation} dentro do limite da action.")

        try:
            response = requests.put(
                url,
                headers=headers,
                json=payload,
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
    # exemplo, os escopos que faltam). Registro inexistente volta como página HTML 404, sem mensagem útil:
    # nesse caso, e em qualquer corpo que não seja JSON, usa a descrição do status.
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
    return f"HTTP {status_code}: {' | '.join(details)}"


def describe_error(error):
    # Resumo do erro para o log e a mensagem_erro, sem URL nem token.
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return describe_http_error(error.response)
    if isinstance(error, (ValueError, TimeoutError)):
        return str(error)
    # Só o tipo: a mensagem das exceções de rede do requests traz o endereço chamado.
    return type(error).__name__


def hubspot_headers(hubspot_token):
    return {"Authorization": f"Bearer {hubspot_token}"}


def associate_service_with_deal(service_id, deal_id, hubspot_token, deadline):
    function_name = "associate_service_with_deal"
    start_time = time.monotonic()
    log(function_name, f"início: serviço {service_id}, negócio {deal_id}")
    send_put(
        ASSOCIATION_OPERATION,
        f"{HUBSPOT_BASE_URL}/crm/v4/objects/services/{service_id}/associations/deals/{deal_id}",
        headers=hubspot_headers(hubspot_token),
        payload=[
            {
                "associationCategory": "HUBSPOT_DEFINED",
                "associationTypeId": SERVICE_TO_DEAL_ASSOCIATION_TYPE_ID,
            }
        ],
        deadline=deadline,
    )
    log(function_name, f"fim: serviço {service_id} associado ao negócio {deal_id}, {elapsed_since(start_time)}")


def build_output(service_id, unidade_consumidora_id, error_message):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro e mensagem_erro, para a ramificação do workflow
    # notificar o responsável, em vez de interromper a automação.
    if error_message:
        error_message = f"Serviço {service_id or '?'}: {error_message}"
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "ucId": unidade_consumidora_id,
            "houve_erro": bool(error_message),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
        }
    }


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    current_step = "validação das entradas"
    service_id = ""
    unidade_consumidora_id = ""
    try:
        service_id = str(((event or {}).get("object") or {}).get("objectId") or "").strip()
        input_fields = (event or {}).get("inputFields") or {}
        unidade_consumidora_id = str(input_fields.get("ucId") or "").strip()
        deal_id = str(input_fields.get("dealId") or "").strip()
        hubspot_token = os.getenv("SERVICE_API_TOKEN")
        missing_inputs = [] if service_id else ["objectId do serviço"]
        if not deal_id:
            missing_inputs.append("input field dealId")
        if not hubspot_token:
            missing_inputs.append("secret SERVICE_API_TOKEN")
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")
        if not service_id.isdigit():
            raise ValueError(f"objectId do serviço não é numérico: '{service_id[:50]}'")
        if not deal_id.isdigit():
            raise ValueError(f"input field dealId não é numérico: '{deal_id[:50]}'")
        if not unidade_consumidora_id:
            # A associação não depende do ucId, então a falta dele não interrompe: só fica registrada.
            log(function_name, "aviso: input field ucId vazio, a saída ucId também sai vazia")

        current_step = ASSOCIATION_OPERATION
        associate_service_with_deal(service_id, deal_id, hubspot_token, deadline)
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, a automação segue e o erro é notificado.
        error_message = f"{current_step}: {describe_error(error)}"
        log(function_name, f"fim com erro: {error_message}, {elapsed_since(start_time)}")
        return build_output(service_id, unidade_consumidora_id, error_message)

    log(function_name, f"fim: serviço {service_id} associado ao negócio {deal_id}, {elapsed_since(start_time)}")
    return build_output(service_id, unidade_consumidora_id, "")
