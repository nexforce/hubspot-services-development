"""
Script: busca a Unidade Consumidora (UC) associada ao serviço e devolve o ID dela como saída da action.
Cliente: ecom | Workflow: 1952473669 (lista de workflows em ../sumario.md). Action 1.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de serviço (service, 0-162). Roda
quando o serviço interno de Migração é criado; o workflow associa o serviço ao negócio. A UC é o objeto
personalizado 2-28158895.
Fluxo: lê as associações do serviço com a UC e pega a primeira UC associada.
Entradas: o próprio serviço do workflow (event["object"]["objectId"]); não usa input fields.
Saídas (sempre devolvidas; cadastre na action com estes tipos):
- ucId (texto): ID da UC associada. Mesmo nome do Node, para não quebrar as actions seguintes que já usam
  essa saída. Vazio quando a action falha.
- houve_erro (booleano): true quando não há UC associada ou a busca falhou. Usado na ramificação que
  notifica o responsável.
- mensagem_erro (texto): o serviço, a etapa que falhou e o motivo. Vazio sem erro.
- erro_de_dados (booleano): true quando o erro se corrige no cadastro do serviço. Aqui, o único caso é o
  serviço sem UC associada. Qualquer outro erro (HubSpot fora, acesso negado, secret faltando, resposta
  inesperada) é técnico: false. Só vira erro de dados o que o código levanta como DataError.
Secret usada: SERVICE_API_TOKEN.
Convertido do custom code Node do portal, com três mudanças:
- a falha não interrompe mais a action: ela termina sempre com SUCCESS e informa o erro em houve_erro,
  mensagem_erro e erro_de_dados, como nos outros workflows da ecom. O workflow precisa de uma ramificação
  em houve_erro antes de usar o ucId;
- o Node relançava o erro para o HubSpot repetir a action em 429 e 5XX. Agora a nova tentativa é feita aqui
  dentro, uma vez, e depois disso o erro vai para as saídas;
- o log não imprime mais a resposta inteira da API, só o ID da UC usada e, com mais de uma UC associada,
  quantas são.
Novas tentativas: a chamada é uma leitura, então o script tenta de novo em 429, 5XX e falha de rede, dentro
de um orçamento de 18 segundos, abaixo do limite de 20 segundos da action.
Logs: toda função que chama a API registra início, fim e erro, com o nome da operação e o tempo gasto, sem a
URL chamada. Nunca registram o token.
"""
import os
import time

import requests

HUBSPOT_BASE_URL = "https://api.hubapi.com"
UNIDADE_CONSUMIDORA_OBJECT_TYPE_ID = "2-28158895"
ASSOCIATIONS_OPERATION = "HubSpot associações do serviço com a UC"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 2
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
MAX_ERROR_MESSAGE_LENGTH = 1000


class DataError(ValueError):
    # Erro que se corrige no cadastro do serviço. Só as checagens de regra de negócio levantam este tipo;
    # qualquer outra exceção é tratada como erro técnico.
    pass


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


def send_get(operation, url, headers, deadline, params=None):
    # Leitura: repetir é seguro em 429, 5XX e falha de rede. O log só cita tentativas quando há uma nova.
    function_name = "send_get"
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
            response = requests.get(
                url,
                headers=headers,
                params=params,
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


def get_associated_unidade_consumidora_id(service_id, hubspot_token, deadline):
    function_name = "get_associated_unidade_consumidora_id"
    start_time = time.monotonic()
    log(function_name, f"início: serviço {service_id}")
    response = send_get(
        ASSOCIATIONS_OPERATION,
        f"{HUBSPOT_BASE_URL}/crm/v4/objects/services/{service_id}/associations/{UNIDADE_CONSUMIDORA_OBJECT_TYPE_ID}",
        headers=hubspot_headers(hubspot_token),
        deadline=deadline,
    )
    results = response.json().get("results") or []
    if not results:
        log(function_name, f"fim com erro: serviço {service_id} sem UC associada, {elapsed_since(start_time)}")
        raise DataError("Serviço sem Unidade Consumidora associada.")
    unidade_consumidora_id = str(results[0].get("toObjectId") or "")
    if not unidade_consumidora_id:
        raise ValueError("Associação com a UC veio sem toObjectId.")
    if len(results) > 1:
        log(function_name, f"{len(results)} UCs associadas, usando a primeira ({unidade_consumidora_id})")
    log(function_name, f"fim: UC {unidade_consumidora_id}, {elapsed_since(start_time)}")
    return unidade_consumidora_id


def build_output(service_id, unidade_consumidora_id, error_message, is_data_error=False):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro, mensagem_erro e erro_de_dados, para a ramificação do
    # workflow decidir quem avisar, em vez de interromper a automação.
    if error_message:
        error_message = f"Serviço {service_id or '?'}: {error_message}"
    output_fields = {"hs_execution_state": "SUCCESS", "ucId": unidade_consumidora_id}
    output_fields["houve_erro"] = bool(error_message)
    output_fields["mensagem_erro"] = error_message[:MAX_ERROR_MESSAGE_LENGTH]
    output_fields["erro_de_dados"] = bool(error_message) and is_data_error
    return {"outputFields": output_fields}


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    current_step = "validação das entradas"
    service_id = ""
    try:
        service_id = str(((event or {}).get("object") or {}).get("objectId") or "").strip()
        hubspot_token = os.getenv("SERVICE_API_TOKEN")
        missing_inputs = [] if service_id else ["objectId do serviço"]
        if not hubspot_token:
            missing_inputs.append("secret SERVICE_API_TOKEN")
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")
        if not service_id.isdigit():
            raise ValueError(f"objectId do serviço não é numérico: '{service_id[:50]}'")

        current_step = ASSOCIATIONS_OPERATION
        unidade_consumidora_id = get_associated_unidade_consumidora_id(service_id, hubspot_token, deadline)
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, a automação segue e o erro é notificado.
        # O tipo do erro preenche erro_de_dados: só DataError é erro de dados, todo o resto é técnico.
        is_data_error = isinstance(error, DataError)
        error_kind = "erro de dados" if is_data_error else "erro técnico"
        error_message = f"{current_step}: {describe_error(error)}"
        log(function_name, f"fim com {error_kind}: {error_message}, {elapsed_since(start_time)}")
        return build_output(service_id, "", error_message, is_data_error)

    log(function_name, f"fim: UC {unidade_consumidora_id} devolvida em ucId, {elapsed_since(start_time)}")
    return build_output(service_id, unidade_consumidora_id, "")
