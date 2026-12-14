"""
Script: lê os contatos associados ao negócio e devolve, em JSON, os contatos que assinam pelo cliente.
Cliente: ecom | Workflow: 1949841216 (lista de workflows em ../sumario.md). Action 3.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de negócio (deal).
Fluxo: lê as associações do negócio com contatos, lê os contatos em lote e monta a saída conforme o
tipo de documento:
- CNPJ: todos os contatos com tipo_de_contato = "Decisor", na saída decisorContacts.
- CPF (qualquer outro valor): o primeiro contato associado, na saída unicPerson.
Entradas:
- o próprio negócio do workflow (event["object"]["objectId"]);
- input field tipo_de_documento (texto): "CNPJ" ou "CPF". Obrigatório. Espaços e maiúsculas/minúsculas são
  ignorados, então "cnpj" também conta como CNPJ.
Saídas (sempre devolvidas; cadastre na action com estes tipos). Os nomes são os mesmos do Node, para não
quebrar as actions seguintes que já usam essas saídas:
- decisorContacts (texto): lista JSON de {email, phone, cpf, firstName, lastName} dos decisores. Vazio
  quando o documento não é CNPJ ou quando a action falha.
- unicPerson (texto): lista JSON com um único {email, phone, cpf, firstName, lastName}. Vazio quando o
  documento é CNPJ ou quando a action falha.
- houve_erro (booleano): true quando falta entrada, não há contato associado, não há decisor num CNPJ ou
  alguma etapa falhou. Usado na ramificação que notifica o responsável.
- mensagem_erro (texto): o negócio, a etapa que falhou e o motivo. Vazio sem erro.
- erro_de_dados (booleano): true quando o erro é algo que o vendedor corrige no negócio, e o workflow abre
  tarefa para ele. Aqui são três casos: negócio sem contato associado, CNPJ sem contato com
  tipo_de_contato = "Decisor" e tipo_de_documento vazio. Qualquer outro erro (HubSpot fora, acesso negado,
  secret faltando, contatos que não puderam ser lidos, resposta inesperada, falha não prevista) é técnico:
  false, e o workflow avisa o TI. Técnico é o padrão: só vira erro de dados o que o código levanta como
  DataError.
Secret usada: UNIDADE_CONSUMIDORA_TOKEN.
Convertido do custom code Node do portal, com cinco mudanças:
- a pessoa única passa a ser o primeiro contato na ordem das associações. O Node pegava o primeiro item da
  leitura em lote, e a API não garante que essa resposta venha na ordem pedida;
- CNPJ sem nenhum contato Decisor agora é erro. O Node devolvia decisorContacts = "[]" com SUCCESS, e a
  falha só aparecia mais adiante no workflow;
- tipo_de_documento vazio agora é erro. O Node tratava vazio como CPF;
- a falha não devolve mais FAIL_CONTINUE: a action termina sempre com SUCCESS e informa o erro em
  houve_erro e mensagem_erro, como nos outros workflows da ecom;
- a leitura em lote vai em blocos de 100 contatos, o limite da API.
Novas tentativas: as duas chamadas são leituras (a leitura em lote é um POST, mas não grava nada), então
o script tenta de novo em 429, 5XX e falha de rede, dentro de um orçamento de 18 segundos, abaixo do
limite de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL chamada.
Nunca registram o token nem os dados dos contatos (e-mail, telefone, CPF, nome): só ids e contagens.
"""
import json
import os
import time

import requests

HUBSPOT_BASE_URL = "https://api.hubapi.com"
ASSOCIATIONS_OPERATION = "HubSpot associações do negócio com contatos"
CONTACTS_OPERATION = "HubSpot leitura dos contatos"

CNPJ_DOCUMENT_TYPE = "CNPJ"
DECISOR_CONTACT_TYPE = "Decisor"
CONTACT_TYPE_PROPERTY = "tipo_de_contato"
# Campo do JSON de saída -> propriedade do contato no HubSpot. Mesmas chaves do Node.
OUTPUT_KEY_TO_PROPERTY = {
    "email": "email",
    "phone": "phone",
    "cpf": "cpf",
    "firstName": "firstname",
    "lastName": "lastname",
}
CONTACT_PROPERTIES = list(OUTPUT_KEY_TO_PROPERTY.values()) + [CONTACT_TYPE_PROPERTY]
BATCH_READ_LIMIT = 100

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 2
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
MAX_ERROR_MESSAGE_LENGTH = 1000


class DataError(ValueError):
    # Erro que o vendedor corrige no negócio. Só as checagens de regra de negócio levantam este tipo;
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


def send_read_request(operation, method, url, headers, deadline, params=None, json_body=None):
    # Leitura: repetir é seguro em 429, 5XX e falha de rede. O log só cita tentativas quando há uma nova.
    function_name = "send_read_request"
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


def get_associated_contact_ids(deal_id, hubspot_token, deadline):
    function_name = "get_associated_contact_ids"
    start_time = time.monotonic()
    log(function_name, f"início: negócio {deal_id}")
    response = send_read_request(
        ASSOCIATIONS_OPERATION,
        "GET",
        f"{HUBSPOT_BASE_URL}/crm/v4/objects/deals/{deal_id}/associations/contacts",
        headers=hubspot_headers(hubspot_token),
        deadline=deadline,
    )
    response_body = response.json()
    contact_ids = []
    for result in response_body.get("results") or []:
        contact_id = str(result.get("toObjectId") or "")
        if contact_id and contact_id not in contact_ids:
            contact_ids.append(contact_id)
    if not contact_ids:
        log(function_name, f"fim com erro: negócio {deal_id} sem contato associado, {elapsed_since(start_time)}")
        raise DataError("Negócio sem contato associado.")
    if (response_body.get("paging") or {}).get("next"):
        # O Node também lia só a primeira página; o aviso deixa o caso visível se um dia acontecer.
        log(function_name, "há mais associações em outra página; usando só a primeira")
    log(function_name, f"fim: {len(contact_ids)} contatos associados ({', '.join(contact_ids)}), {elapsed_since(start_time)}")
    return contact_ids


def get_contacts_properties(contact_ids, hubspot_token, deadline):
    # Devolve {id do contato: propriedades}. A ordem da resposta em lote não é garantida, por isso o
    # resultado é indexado pelo id e a ordem das associações é preservada por quem chama.
    function_name = "get_contacts_properties"
    start_time = time.monotonic()
    log(function_name, f"início: {len(contact_ids)} contatos")
    properties_by_contact_id = {}
    for batch_start in range(0, len(contact_ids), BATCH_READ_LIMIT):
        batch_ids = contact_ids[batch_start:batch_start + BATCH_READ_LIMIT]
        response = send_read_request(
            CONTACTS_OPERATION,
            "POST",
            f"{HUBSPOT_BASE_URL}/crm/v3/objects/contacts/batch/read",
            headers=hubspot_headers(hubspot_token),
            deadline=deadline,
            json_body={
                "inputs": [{"id": contact_id} for contact_id in batch_ids],
                "properties": CONTACT_PROPERTIES,
            },
        )
        response_body = response.json()
        for contact in response_body.get("results") or []:
            contact_id = str(contact.get("id") or "")
            if contact_id:
                properties_by_contact_id[contact_id] = contact.get("properties") or {}
        if response_body.get("errors"):
            # 207: parte dos contatos não foi lida (por exemplo, apagado depois da associação).
            log(function_name, f"{len(response_body['errors'])} contatos não lidos no lote")
    missing_ids = [contact_id for contact_id in contact_ids if contact_id not in properties_by_contact_id]
    if missing_ids:
        log(function_name, f"contatos sem retorno: {', '.join(missing_ids)}")
    if not properties_by_contact_id:
        log(function_name, f"fim com erro: nenhum contato lido, {elapsed_since(start_time)}")
        raise ValueError("Nenhum dos contatos associados pôde ser lido.")
    log(function_name, f"fim: {len(properties_by_contact_id)} contatos lidos, {elapsed_since(start_time)}")
    return properties_by_contact_id


def to_signer(properties):
    # Mesmo formato do Node: propriedade sem valor vira null no JSON.
    return {output_key: properties.get(property_name) for output_key, property_name in OUTPUT_KEY_TO_PROPERTY.items()}


def build_signers(document_type, contact_ids, properties_by_contact_id):
    function_name = "build_signers"
    ordered_contacts = [
        (contact_id, properties_by_contact_id[contact_id])
        for contact_id in contact_ids
        if contact_id in properties_by_contact_id
    ]
    if document_type == CNPJ_DOCUMENT_TYPE:
        decisor_contacts = [
            (contact_id, properties)
            for contact_id, properties in ordered_contacts
            if properties.get(CONTACT_TYPE_PROPERTY) == DECISOR_CONTACT_TYPE
        ]
        if not decisor_contacts:
            raise DataError(f"documento CNPJ sem contato com {CONTACT_TYPE_PROPERTY} = {DECISOR_CONTACT_TYPE}")
        decisor_ids = ", ".join(contact_id for contact_id, _ in decisor_contacts)
        log(function_name, f"CNPJ: {len(decisor_contacts)} decisores ({decisor_ids})")
        return [to_signer(properties) for _, properties in decisor_contacts]

    unique_person_id, unique_person_properties = ordered_contacts[0]
    log(function_name, f"{document_type}: pessoa única, contato {unique_person_id}")
    return [to_signer(unique_person_properties)]


def build_output(deal_id, document_type, signers, error_message, is_data_error=False):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro, mensagem_erro e erro_de_dados, para a ramificação do
    # workflow decidir quem avisar (vendedor ou TI), em vez de interromper a automação.
    if error_message:
        error_message = f"Negócio {deal_id or '?'}: {error_message}"
    # Sem espaços e com acentos, igual ao JSON.stringify do Node.
    signers_json = json.dumps(signers, ensure_ascii=False, separators=(",", ":")) if signers else ""
    is_cnpj = document_type == CNPJ_DOCUMENT_TYPE
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "decisorContacts": signers_json if is_cnpj else "",
            "unicPerson": "" if is_cnpj else signers_json,
            "houve_erro": bool(error_message),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
            "erro_de_dados": bool(error_message) and is_data_error,
        }
    }


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    current_step = "validação das entradas"
    deal_id = ""
    document_type = ""
    try:
        event = event or {}
        deal_id = str((event.get("object") or {}).get("objectId") or "").strip()
        document_type = str((event.get("inputFields") or {}).get("tipo_de_documento") or "").strip().upper()
        hubspot_token = os.getenv("UNIDADE_CONSUMIDORA_TOKEN")
        missing_inputs = [] if deal_id else ["objectId do negócio"]
        if not hubspot_token:
            missing_inputs.append("secret UNIDADE_CONSUMIDORA_TOKEN")
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")
        if not deal_id.isdigit():
            raise ValueError(f"objectId do negócio não é numérico: '{deal_id[:50]}'")
        # Conferido depois das entradas técnicas: o tipo de documento é preenchido pelo vendedor no negócio.
        if not document_type:
            raise DataError("negócio sem tipo de documento (CNPJ ou CPF) preenchido")
        log(function_name, f"negócio {deal_id}, tipo_de_documento {document_type[:20]}")

        current_step = ASSOCIATIONS_OPERATION
        contact_ids = get_associated_contact_ids(deal_id, hubspot_token, deadline)
        current_step = CONTACTS_OPERATION
        properties_by_contact_id = get_contacts_properties(contact_ids, hubspot_token, deadline)
        current_step = "seleção dos contatos"
        signers = build_signers(document_type, contact_ids, properties_by_contact_id)
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, a automação segue e o erro é notificado.
        # O tipo do erro decide quem é avisado: DataError vai para o vendedor, todo o resto para o TI.
        is_data_error = isinstance(error, DataError)
        error_kind = "erro de dados" if is_data_error else "erro técnico"
        error_message = f"{current_step}: {describe_error(error)}"
        log(function_name, f"fim com {error_kind}: {error_message}, {elapsed_since(start_time)}")
        return build_output(deal_id, document_type, [], error_message, is_data_error)

    log(function_name, f"fim: {len(signers)} contatos na saída, {elapsed_since(start_time)}")
    return build_output(deal_id, document_type, signers, "")
