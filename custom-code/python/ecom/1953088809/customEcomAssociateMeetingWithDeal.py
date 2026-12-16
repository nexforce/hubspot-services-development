"""
Script: associa a reunião mais recente do contato ao negócio dele e copia o proprietário da reunião para o negócio.
Cliente: ecom | Workflow: 1953088809 (lista de workflows em ../sumario.md). Única action de código.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de contato. Roda 1 minuto depois que o
contato, com pelo menos um negócio, tem uma reunião do tipo Fale com o Especialista.
Fluxo:
1. confere se o contato existe e não foi mesclado em outro;
2. lê as reuniões do contato e fica com a do tipo Fale com o Especialista criada por último;
3. procura o negócio: primeiro o que já está ligado à reunião; se não houver, o único negócio aberto do contato;
4. associa a reunião ao negócio, quando ela ainda não está ligada a ele;
5. grava o proprietário da reunião no negócio, quando é diferente do atual.
Regra: com mais de um negócio possível, o script não escolhe nem grava nada, e devolve AMBIGUOUS. Negócio
arquivado é ignorado.
Entradas (input fields): nenhuma. O contato vem do registro inscrito no workflow.
Saídas (sempre devolvidas; cadastre na action com estes tipos):
- reason (texto): o código do resultado, " | " e o detalhe. A ramificação procura estes textos: mudar um código
  aqui exige mudar lá.
  ASSOCIATED          a reunião foi associada agora e o proprietário está certo.
  ALREADY_ASSOCIATED  a reunião já estava associada e o proprietário está certo.
  MERGED              o contato foi mesclado, arquivado ou não existe.
  NO_MEETING          o contato não tem reunião do tipo Fale com o Especialista.
  NO_DEAL             não há negócio ligado à reunião nem negócio aberto no contato.
  AMBIGUOUS           há mais de um negócio possível.
  FAILED              alguma etapa falhou, inclusive a troca do proprietário, ou a reunião não tem proprietário.
- meetingId (texto): a reunião escolhida.
- dealId (texto): o negócio encontrado.
- dealSource (texto): meeting, quando o negócio já estava ligado à reunião, ou contact.
- associationCreated (booleano): true quando a associação foi criada agora.
- ownerUpdated (booleano): true quando o proprietário do negócio foi trocado.
- updateComplete (booleano): true em ASSOCIATED e ALREADY_ASSOCIATED.
Secret usada: MEETING_ASSOCIATION_TOKEN, com leitura de contatos e reuniões e leitura e escrita de negócios.
Convertido do custom code Node do portal, com as mesmas saídas e os mesmos códigos, e cinco mudanças:
- usa a reunião do tipo Fale com o Especialista criada por último. O Node preferia uma reunião já realizada, de
  qualquer tipo, e por isso ignorava a que o contato acabou de agendar;
- analisa só essa reunião. O Node tentava até cinco e podia associar uma antiga;
- falha ao trocar o proprietário, ou reunião sem proprietário, vira FAILED e gera aviso. O Node terminava como
  sucesso;
- respeita um orçamento de 18 segundos, abaixo do limite de 20 segundos da action. O Node podia passar dele;
- termina sempre com SUCCESS. O Node gravava o código do resultado em hs_execution_state.
Novas tentativas: associar os mesmos registros e gravar o mesmo proprietário não têm efeito colateral quando
repetidos, então o script tenta de novo, uma vez, em 429, 5XX e falha de rede.
Logs: toda função que chama a API registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL
chamada. Registram só IDs, nunca o token nem dados do contato.
"""
import os
import time

import requests

HUBSPOT_BASE_URL = "https://api.hubapi.com"
MEETING_ACTIVITY_TYPE = "Fale com o Especialista"
ASSOCIATIONS_PAGE_SIZE = 500
BATCH_SIZE = 100

RESULT_ASSOCIATED = "ASSOCIATED"
RESULT_ALREADY_ASSOCIATED = "ALREADY_ASSOCIATED"
RESULT_MERGED = "MERGED"
RESULT_NO_MEETING = "NO_MEETING"
RESULT_NO_DEAL = "NO_DEAL"
RESULT_AMBIGUOUS = "AMBIGUOUS"
RESULT_FAILED = "FAILED"
COMPLETE_RESULTS = {RESULT_ASSOCIATED, RESULT_ALREADY_ASSOCIATED}

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 2
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
MAX_REASON_LENGTH = 1000


class WorkflowStop(Exception):
    """Encerra o fluxo com um resultado que não é falha técnica, por exemplo NO_DEAL."""

    def __init__(self, result_code, detail):
        super().__init__(detail)
        self.result_code = result_code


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


def read_records(object_type, record_ids, properties, hubspot_token, deadline):
    # O lote só devolve registros ativos: os arquivados ou excluídos ficam de fora do resultado.
    function_name = "read_records"
    start_time = time.monotonic()
    log(function_name, f"início: {len(record_ids)} {object_type}")
    records = []
    for batch_start in range(0, len(record_ids), BATCH_SIZE):
        body = send_request(
            f"HubSpot leitura de {object_type} em lote",
            "POST",
            f"{HUBSPOT_BASE_URL}/crm/v3/objects/{object_type}/batch/read",
            headers=hubspot_headers(hubspot_token),
            deadline=deadline,
            json_body={
                "properties": properties,
                "inputs": [{"id": record_id} for record_id in record_ids[batch_start:batch_start + BATCH_SIZE]],
            },
        ).json()
        records.extend(body.get("results") or [])
    log(function_name, f"fim: {len(records)} de {len(record_ids)} {object_type} ativos, {elapsed_since(start_time)}")
    return records


def get_property(record, property_name):
    return str((record.get("properties") or {}).get(property_name) or "").strip()


def join_ids(records):
    return ", ".join(str(record["id"]) for record in records)


def ensure_contact_is_active(contact_id, hubspot_token, deadline):
    try:
        contact = send_request(
            "HubSpot leitura do contato",
            "GET",
            f"{HUBSPOT_BASE_URL}/crm/v3/objects/contacts/{contact_id}",
            headers=hubspot_headers(hubspot_token),
            deadline=deadline,
            params={"properties": "hs_object_id"},
        ).json()
    except requests.HTTPError as error:
        if error.response is not None and error.response.status_code == 404:
            raise WorkflowStop(RESULT_MERGED, "contato mesclado, arquivado ou inexistente") from error
        raise
    # Um contato mesclado responde com o ID do contato que ficou.
    if str(contact["id"]) != contact_id:
        raise WorkflowStop(RESULT_MERGED, f"contato mesclado no contato {contact['id']}")


def find_latest_meeting(contact_id, hubspot_token, deadline):
    function_name = "find_latest_meeting"
    meeting_ids = list_associated_ids("contacts", contact_id, "meetings", hubspot_token, deadline)
    if not meeting_ids:
        raise WorkflowStop(RESULT_NO_MEETING, "contato sem reunião associada")
    meetings = read_records("meetings", meeting_ids, ["hubspot_owner_id", "hs_activity_type"], hubspot_token, deadline)
    specialist_meetings = [
        meeting for meeting in meetings if get_property(meeting, "hs_activity_type") == MEETING_ACTIVITY_TYPE
    ]
    if not specialist_meetings:
        raise WorkflowStop(RESULT_NO_MEETING, f"nenhuma das {len(meetings)} reuniões é do tipo {MEETING_ACTIVITY_TYPE}")
    # Sem o Z final, a ordem do texto é a ordem da data, com ou sem milissegundos.
    latest_meeting = max(specialist_meetings, key=lambda meeting: str(meeting.get("createdAt") or "").rstrip("Z"))
    log(function_name, f"reunião {latest_meeting['id']}, criada por último entre {len(specialist_meetings)} do tipo {MEETING_ACTIVITY_TYPE}")
    return latest_meeting


def find_deal(meeting_id, contact_id, hubspot_token, deadline):
    # Devolve o negócio e a origem dele: meeting ou contact.
    deal_properties = ["hubspot_owner_id", "hs_is_closed"]

    meeting_deal_ids = list_associated_ids("meetings", meeting_id, "deals", hubspot_token, deadline)
    if meeting_deal_ids:
        meeting_deals = read_records("deals", meeting_deal_ids, deal_properties, hubspot_token, deadline)
        if len(meeting_deals) == 1:
            return meeting_deals[0], "meeting"
        if len(meeting_deals) > 1:
            raise WorkflowStop(RESULT_AMBIGUOUS, f"reunião ligada a {len(meeting_deals)} negócios ({join_ids(meeting_deals)})")

    contact_deal_ids = list_associated_ids("contacts", contact_id, "deals", hubspot_token, deadline)
    contact_deals = []
    if contact_deal_ids:
        contact_deals = read_records("deals", contact_deal_ids, deal_properties, hubspot_token, deadline)
    open_deals = [deal for deal in contact_deals if get_property(deal, "hs_is_closed") != "true"]
    if len(open_deals) == 1:
        return open_deals[0], "contact"
    if len(open_deals) > 1:
        raise WorkflowStop(
            RESULT_AMBIGUOUS, f"reunião sem negócio e contato com {len(open_deals)} negócios abertos ({join_ids(open_deals)})"
        )
    raise WorkflowStop(RESULT_NO_DEAL, f"reunião sem negócio e nenhum dos {len(contact_deals)} negócios do contato está aberto")


def associate_meeting_with_deal(meeting_id, deal_id, hubspot_token, deadline):
    send_request(
        "HubSpot associação da reunião com o negócio",
        "PUT",
        f"{HUBSPOT_BASE_URL}/crm/v4/objects/meetings/{meeting_id}/associations/default/deals/{deal_id}",
        headers=hubspot_headers(hubspot_token),
        deadline=deadline,
    )


def update_deal_owner(deal_id, owner_id, hubspot_token, deadline):
    send_request(
        "HubSpot atualização do proprietário do negócio",
        "PATCH",
        f"{HUBSPOT_BASE_URL}/crm/v3/objects/deals/{deal_id}",
        headers=hubspot_headers(hubspot_token),
        deadline=deadline,
        json_body={"properties": {"hubspot_owner_id": owner_id}},
    )


def build_output(result_code, detail, progress):
    # Sempre SUCCESS: a ramificação do workflow decide pelo código no começo de reason.
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "reason": f"{result_code} | {detail}"[:MAX_REASON_LENGTH],
            "meetingId": progress["meeting_id"],
            "dealId": progress["deal_id"],
            "dealSource": progress["deal_source"],
            "associationCreated": progress["association_created"],
            "ownerUpdated": progress["owner_updated"],
            "updateComplete": result_code in COMPLETE_RESULTS,
        }
    }


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    current_step = "validação das entradas"
    contact_id = ""
    # O que já foi feito até aqui, para as saídas contarem a verdade mesmo quando uma etapa seguinte falha.
    progress = {"meeting_id": "", "deal_id": "", "deal_source": "", "association_created": False, "owner_updated": False}
    try:
        contact_id = str(((event or {}).get("object") or {}).get("objectId") or "").strip()
        hubspot_token = os.getenv("MEETING_ASSOCIATION_TOKEN")
        missing_inputs = [] if contact_id else ["objectId do contato"]
        if not hubspot_token:
            missing_inputs.append("secret MEETING_ASSOCIATION_TOKEN")
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")
        if not contact_id.isdigit():
            raise ValueError(f"objectId do contato não é numérico: '{contact_id[:50]}'")

        current_step = "leitura do contato"
        ensure_contact_is_active(contact_id, hubspot_token, deadline)

        current_step = "busca da reunião"
        meeting = find_latest_meeting(contact_id, hubspot_token, deadline)
        meeting_id = str(meeting["id"])
        progress["meeting_id"] = meeting_id

        current_step = "busca do negócio"
        deal, progress["deal_source"] = find_deal(meeting_id, contact_id, hubspot_token, deadline)
        deal_id = str(deal["id"])
        progress["deal_id"] = deal_id

        if progress["deal_source"] == "contact":
            current_step = "associação da reunião com o negócio"
            associate_meeting_with_deal(meeting_id, deal_id, hubspot_token, deadline)
            progress["association_created"] = True

        current_step = "atualização do proprietário do negócio"
        meeting_owner_id = get_property(meeting, "hubspot_owner_id")
        if not meeting_owner_id:
            raise ValueError(f"reunião {meeting_id} sem proprietário")
        if get_property(deal, "hubspot_owner_id") != meeting_owner_id:
            update_deal_owner(deal_id, meeting_owner_id, hubspot_token, deadline)
            progress["owner_updated"] = True

        result_code = RESULT_ASSOCIATED if progress["association_created"] else RESULT_ALREADY_ASSOCIATED
        owner_note = "proprietário atualizado" if progress["owner_updated"] else "proprietário já era o mesmo"
        detail = f"reunião {meeting_id}, negócio {deal_id}, {owner_note}"
    except WorkflowStop as stop:
        result_code, detail = stop.result_code, str(stop)
    except Exception as error:
        # Rede de segurança: qualquer falha vira FAILED, e a ramificação avisa o responsável.
        result_code, detail = RESULT_FAILED, f"{current_step}: {describe_error(error)}"

    log(function_name, f"fim: contato {contact_id or '?'}, {result_code}, {detail}, {elapsed_since(start_time)}")
    return build_output(result_code, detail, progress)
