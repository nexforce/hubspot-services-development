"""
PENDÊNCIAS COM A NEXGY (levantadas em 2026-12-14; este script não funciona por completo até resolver):
1. Chave de API da /v1. A chave atual (secret NEXGY_API_KEY) só funciona na API legada, versão 2024-07-19
   (header Nexgy-Version, rota /consumers). Na /v1 ela responde 401 "Chave de API inválida". É na /v1 que
   ficam a etapa da migração (status do caso: /v1/pipelines, /v1/cases, /v1/cases/{caseId}/status-history)
   e os comentários (/v1/cases/{caseId}/comments). Pedir leitura em pipelines, cases (com comments e
   status-history), service-points, notes e attributes.
2. Qual pipeline e qual registro (case ou opportunity) representam a migração da UC, e qual campo liga esse
   registro à UC (service point).
3. Confirmar que os comentários que eram da UC agora são os comentários desse caso.
4. Se a versão 2024-07-19 (/consumers) tem data para ser desativada.
Situação hoje (testado em 2026-12-14): GET /consumers/{id} responde 200, mas não traz a etapa (testadas 31 UCs
das 7 fases de migração); GET /consumers/{id}/comments responde 404 "Cannot GET" (a rota não existe).
Efeito: este script trata o 404 como "UC não existe na Nexgy", então toda execução termina sem erro
(houve_erro = false), nenhuma nota é criada e o log diz, sem razão, que a UC foi removida na Nexgy.
Com a chave e a resposta do item 2, este script precisa ser reescrito para a /v1.

Script: cria na Unidade Consumidora (UC) uma nota para cada comentário da UC na Nexgy que ainda não virou nota.
Cliente: ecom | Workflow: 1948814964, "[Python][UC - Migração] Validação diária de dados com a Nexgy"
(lista de workflows em ../sumario.md). Action 2 de 2: a action 1, customEcomSyncNexgyUCData.py,
sincroniza a fase e as propriedades. Esta action não depende das saídas da action 1 e roda mesmo que
ela falhe.
Contexto: custom code action de workflow do HubSpot (Python, beta), objeto Unidade Consumidora
(2-28158895), workflow de sincronização diária com a Nexgy.
Chamada externa: Nexgy GET /consumers/{nexgy_uc_id}/comments (a única desta action).
Fluxo: consulta os comentários na Nexgy; lê as notas já associadas à UC; cria uma nota para cada
comentário que ainda não está numa nota. Cada nota leva o id do comentário da Nexgy em texto visível, e
um comentário só é ignorado se esse id ou o próprio texto dele já estiver numa nota (o texto cobre as
notas antigas, criadas sem o id).
Entradas (input fields): hs_object_id, nexgy_uc_id.
Saídas (sempre devolvidas, a action nunca termina com exceção; cadastre na action com estes tipos):
- quantidade_comentarios_nexgy (número): comentários com texto encontrados na Nexgy.
- quantidade_notas_criadas (número): notas criadas nesta execução, inclusive as criadas antes de uma falha.
- houve_erro (booleano): true quando alguma etapa falhou. Usado na ramificação que notifica o responsável.
- mensagem_erro (texto): a etapa que falhou e o motivo. Vazio sem erro.
Secrets usadas: ACCESS_TOKEN_HUBSPOT (leitura de notas e criação de nota no HubSpot) e NEXGY_API_KEY
(API da Nexgy).
Origem: parte de comentários de customEcomDailySyncUC.py, que fazia também a fase e as propriedades numa
action só. As regras são as mesmas daquele script: UC sem nexgy_uc_id ou que a Nexgy não encontra (404)
não é erro; o texto e o autor do comentário têm < > & escapados antes de entrar na nota.
Não verificado: se o endpoint de comentários da Nexgy pagina (só a primeira página é lida, como no Node)
e o tipo de associação 214 de nota com a UC (mantido do Node).
Novas tentativas: as leituras tentam de novo em 429, 5XX e falha de rede. A criação de nota só tenta de
novo em 429 e quando a conexão nem abriu, para não duplicar a nota. Tudo dentro de um orçamento de 18
segundos, abaixo do limite de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto. Não registram
secrets nem o texto dos comentários: só contagens.
"""
import hashlib
import html
import os
import re
import time

import requests

NEXGY_BASE_URL = "https://api.nexgy.io"
NEXGY_VERSION = "2024-07-19"
UC_OBJECT_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
NOTES_URL = "https://api.hubapi.com/crm/v3/objects/notes"
NOTE_TO_UC_ASSOCIATION_TYPE_ID = 214

NEXGY_COMMENTS_OPERATION = "Nexgy consulta dos comentários"
NOTE_ASSOCIATIONS_OPERATION = "HubSpot leitura das notas associadas"
READ_NOTES_OPERATION = "HubSpot leitura do texto das notas"
CREATE_NOTE_OPERATION = "HubSpot criação de nota"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 5
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 1
NOTES_BATCH_SIZE = 100
MAX_ERROR_MESSAGE_LENGTH = 1000
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
# 429 é o único status em que a nota com certeza não foi criada.
CREATE_NOTE_RETRY_STATUS_CODES = {429}

DEFAULT_COMMENT_AUTHOR = "Sistema Nexgy"
COMMENT_ID_LABEL = "ID do comentário Nexgy:"

HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
WHITESPACE_PATTERN = re.compile(r"\s+")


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
    if 400 <= status_code < 500:
        return "pedido recusado"
    return "o pedido pode ter sido processado"


def send_request(operation, method, url, headers, deadline, json_body=None, params=None,
                 retry_status_codes=TRANSIENT_STATUS_CODES, retry_after_read_failure=True):
    # Só repete quando é seguro: status em retry_status_codes, conexão que não abriu e, se
    # retry_after_read_failure, falta de resposta. O log só cita tentativas quando há uma nova.
    function_name = "send_request"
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
                json=json_body,
                params=params,
                timeout=(CONNECT_TIMEOUT_SECONDS, attempt_read_timeout),
            )
        except requests.ConnectTimeout as error:
            # A conexão nem abriu, então o pedido não chegou ao servidor: repetir é seguro.
            if not has_next_attempt:
                log(function_name, f"fim com erro: {operation} sem conexão ({type(error).__name__}) após {attempt} tentativas, {elapsed_since(start_time)}")
                raise
            log(function_name, f"{operation}: conexão não abriu ({type(error).__name__}), {next_attempt_note}")
        except (requests.ConnectionError, requests.Timeout) as error:
            if not retry_after_read_failure:
                log(
                    function_name,
                    f"fim com erro: {operation} sem resposta ({type(error).__name__}, o pedido pode ter sido "
                    f"processado, sem nova tentativa), {elapsed_since(start_time)}",
                )
                raise
            if not has_next_attempt:
                log(function_name, f"fim com erro: {operation} sem resposta ({type(error).__name__}) após {attempt} tentativas, {elapsed_since(start_time)}")
                raise
            log(function_name, f"{operation}: sem resposta ({type(error).__name__}), {next_attempt_note}")
        else:
            status_code = response.status_code
            if response.ok:
                log(function_name, f"fim: {operation} respondeu {status_code}, {elapsed_since(start_time)}")
                return response
            if status_code in retry_status_codes and has_next_attempt:
                log(function_name, f"{operation}: resposta {status_code}, {next_attempt_note}")
            else:
                if status_code in retry_status_codes:
                    reason = f"após {attempt} tentativas"
                else:
                    reason = f"{describe_no_retry_reason(status_code)}, sem nova tentativa"
                log(function_name, f"fim com erro: {operation} respondeu {status_code} ({reason}), {elapsed_since(start_time)}")
                response.raise_for_status()
        time.sleep(RETRY_WAIT_SECONDS)


def describe_error(error):
    # Resumo do erro para o log, sem URL nem token. Para erro HTTP, inclui o status e o começo da resposta.
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"HTTP {error.response.status_code}: {error.response.text[:300]}"
    # Erros do requests trazem a URL no texto: só o tipo. Os erros lançados por este script têm texto próprio.
    if isinstance(error, requests.RequestException) or not str(error):
        return type(error).__name__
    return f"{type(error).__name__}: {error}"


def plain_text(note_body):
    # Texto da nota sem HTML e com espaços normalizados, para comparar com o comentário da Nexgy.
    without_tags = HTML_TAG_PATTERN.sub(" ", note_body or "")
    return WHITESPACE_PATTERN.sub(" ", html.unescape(without_tags)).strip()


def nexgy_headers(api_key):
    return {"Authorization": api_key, "Nexgy-Version": NEXGY_VERSION}


def hubspot_headers(hubspot_token):
    return {"Authorization": f"Bearer {hubspot_token}"}


def fetch_nexgy_comments(nexgy_uc_id, api_key, deadline):
    # Devolve a lista de comentários, ou None quando a Nexgy responde 404 (UC inexistente ou removida).
    function_name = "fetch_nexgy_comments"
    start_time = time.monotonic()
    log(function_name, f"início: UC Nexgy {nexgy_uc_id}")
    try:
        response = send_request(
            NEXGY_COMMENTS_OPERATION, "GET", f"{NEXGY_BASE_URL}/consumers/{nexgy_uc_id}/comments",
            headers=nexgy_headers(api_key), deadline=deadline,
        )
    except requests.HTTPError as error:
        if error.response is not None and error.response.status_code == 404:
            log(function_name, f"fim: UC Nexgy {nexgy_uc_id} não existe ou foi removida (404), {elapsed_since(start_time)}")
            return None
        log(function_name, f"fim com erro em {NEXGY_COMMENTS_OPERATION}: {describe_error(error)}, {elapsed_since(start_time)}")
        raise
    except Exception as error:
        log(function_name, f"fim com erro em {NEXGY_COMMENTS_OPERATION}: {describe_error(error)}, {elapsed_since(start_time)}")
        raise
    comments = (response.json() or {}).get("data") or []
    comments = comments if isinstance(comments, list) else []
    log(function_name, f"fim: {len(comments)} comentários recebidos, {elapsed_since(start_time)}")
    return comments


def fetch_existing_note_texts(uc_object_id, hubspot_token, deadline):
    # Ids de todas as notas associadas (com paginação) e depois o texto delas em lotes de 100.
    note_ids = []
    after = None
    while True:
        params = {"limit": 500}
        if after:
            params["after"] = after
        response = send_request(
            NOTE_ASSOCIATIONS_OPERATION, "GET", f"{UC_OBJECT_URL}/{uc_object_id}/associations/notes",
            headers=hubspot_headers(hubspot_token), deadline=deadline, params=params,
        )
        body = response.json() or {}
        note_ids += [str(result["id"]) for result in body.get("results") or [] if result.get("id")]
        after = ((body.get("paging") or {}).get("next") or {}).get("after")
        if not after:
            break

    note_texts = []
    unique_note_ids = list(dict.fromkeys(note_ids))
    for batch_start in range(0, len(unique_note_ids), NOTES_BATCH_SIZE):
        batch_ids = unique_note_ids[batch_start:batch_start + NOTES_BATCH_SIZE]
        # Leitura em lote usa POST, mas não muda nada: repetir é seguro.
        response = send_request(
            READ_NOTES_OPERATION, "POST", f"{NOTES_URL}/batch/read",
            headers=hubspot_headers(hubspot_token), deadline=deadline,
            json_body={"properties": ["hs_note_body"], "inputs": [{"id": note_id} for note_id in batch_ids]},
        )
        for note in (response.json() or {}).get("results") or []:
            note_body = (note.get("properties") or {}).get("hs_note_body")
            if note_body:
                note_texts.append(plain_text(note_body))
    return note_texts


def comment_fields(comment):
    text = str(comment.get("content") or comment.get("text") or "").strip()
    owner = comment.get("owner") if isinstance(comment.get("owner"), dict) else {}
    author = (
        owner.get("name") or comment.get("data_owner_name") or comment.get("actor_name")
        or comment.get("author") or DEFAULT_COMMENT_AUTHOR
    )
    comment_id = str(comment.get("id") or hashlib.md5(text.encode("utf-8")).hexdigest())
    return comment_id, str(author), text


def build_note_body(comment_id, author, text):
    return (
        "<b>Sincronização Diária Nexgy</b><br><br>"
        f"<b>Autor:</b> {html.escape(author)}<br>"
        f"<b>Comentário:</b> {html.escape(text)}<br><br>"
        f"{COMMENT_ID_LABEL} {html.escape(comment_id)}"
    )


def sync_comments(uc_object_id, nexgy_uc_id, api_key, hubspot_token, deadline, result):
    # Preenche result["comment_count"] e result["created_count"] conforme avança, para que as saídas
    # reflitam o que foi feito mesmo quando uma etapa falha no meio.
    function_name = "sync_comments"
    start_time = time.monotonic()
    log(function_name, f"início: UC Nexgy {nexgy_uc_id}")

    try:
        comments = fetch_nexgy_comments(nexgy_uc_id, api_key, deadline)
        if comments is None:
            log(function_name, f"fim: UC não encontrada na Nexgy, nada a fazer, {elapsed_since(start_time)}")
            return
        valid_comments = [fields for fields in map(comment_fields, comments) if fields[2]]
        result["comment_count"] = len(valid_comments)
        if not valid_comments:
            log(function_name, f"fim: nenhum comentário na Nexgy, {elapsed_since(start_time)}")
            return
        existing_note_texts = fetch_existing_note_texts(uc_object_id, hubspot_token, deadline)
    except Exception as error:
        log(function_name, f"fim com erro: {describe_error(error)}, {elapsed_since(start_time)}")
        raise

    for comment_id, author, text in valid_comments:
        # As duas marcas ficam no fim da nota: a nova termina com o id, a antiga (Node) com o comentário.
        # Comparar pelo fim evita que o id 12 case com 123 ou que o comentário "ok" case com "ok, feito".
        comment_marker = f"{COMMENT_ID_LABEL} {comment_id}"
        legacy_marker = f"Comentário: {plain_text(html.escape(text))}"
        already_synced = any(
            note_text.endswith(comment_marker) or note_text.endswith(legacy_marker)
            for note_text in existing_note_texts
        )
        if already_synced:
            continue
        note_body = build_note_body(comment_id, author, text)
        try:
            send_request(
                CREATE_NOTE_OPERATION, "POST", NOTES_URL,
                headers=hubspot_headers(hubspot_token), deadline=deadline,
                json_body={
                    "properties": {"hs_note_body": note_body},
                    "associations": [{
                        "to": {"id": uc_object_id},
                        "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": NOTE_TO_UC_ASSOCIATION_TYPE_ID}],
                    }],
                },
                retry_status_codes=CREATE_NOTE_RETRY_STATUS_CODES,
                retry_after_read_failure=False,
            )
        except Exception as error:
            log(function_name, f"fim com erro em {CREATE_NOTE_OPERATION}: {describe_error(error)}, {result['created_count']} notas criadas antes da falha, {elapsed_since(start_time)}")
            raise
        # Conta a nota recém-criada, para um comentário repetido na mesma execução não virar outra nota.
        existing_note_texts.append(plain_text(note_body))
        result["created_count"] += 1

    log(function_name, f"fim: {len(valid_comments)} comentários na Nexgy, {result['created_count']} notas criadas, {elapsed_since(start_time)}")


def new_result():
    return {"comment_count": 0, "created_count": 0, "error_messages": []}


def run_sync(uc_object_id, nexgy_uc_id, deadline):
    # Devolve o resultado da sincronização. Nunca lança exceção: a falha entra em error_messages.
    function_name = "run_sync"
    result = new_result()
    if not uc_object_id:
        result["error_messages"].append("Entrada: input field hs_object_id vazio")
        return result
    if not nexgy_uc_id:
        log(function_name, f"UC {uc_object_id} sem nexgy_uc_id, sincronização ignorada")
        return result

    hubspot_token = os.getenv("ACCESS_TOKEN_HUBSPOT")
    api_key = os.getenv("NEXGY_API_KEY")
    missing_secrets = [name for name, value in (("ACCESS_TOKEN_HUBSPOT", hubspot_token), ("NEXGY_API_KEY", api_key)) if not value]
    if missing_secrets:
        result["error_messages"].append(f"Configuração: secrets não configuradas {missing_secrets}")
        return result

    log(function_name, f"UC HubSpot {uc_object_id}, UC Nexgy {nexgy_uc_id}")
    try:
        sync_comments(uc_object_id, nexgy_uc_id, api_key, hubspot_token, deadline, result)
    except Exception as error:
        result["error_messages"].append(f"Comentários: {describe_error(error)}")
    return result


def build_output(result, uc_object_id, nexgy_uc_id):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro e mensagem_erro, para a ramificação do workflow
    # notificar alguém, em vez de interromper a automação.
    error_messages = result["error_messages"]
    error_message = ""
    if error_messages:
        error_message = f"UC HubSpot {uc_object_id or '?'}, UC Nexgy {nexgy_uc_id or '?'}: " + " | ".join(error_messages)
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "quantidade_comentarios_nexgy": result["comment_count"],
            "quantidade_notas_criadas": result["created_count"],
            "houve_erro": bool(error_messages),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
        }
    }


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    uc_object_id = ""
    nexgy_uc_id = ""
    try:
        input_fields = event.get("inputFields") or {}
        uc_object_id = str(input_fields.get("hs_object_id") or (event.get("object") or {}).get("objectId") or "").strip()
        nexgy_uc_id = str(input_fields.get("nexgy_uc_id") or "").strip()
        result = run_sync(uc_object_id, nexgy_uc_id, deadline)
    except Exception as error:
        # Rede de segurança para erro inesperado do próprio script: a automação segue e o erro é notificado.
        result = new_result()
        result["error_messages"].append(f"Erro inesperado: {describe_error(error)}")

    if result["error_messages"]:
        log(function_name, f"fim com erro: {' | '.join(result['error_messages'])}, {elapsed_since(start_time)}")
    else:
        log(
            function_name,
            f"fim: UC {uc_object_id}, {result['comment_count']} comentários na Nexgy, "
            f"{result['created_count']} notas criadas, {elapsed_since(start_time)}",
        )
    return build_output(result, uc_object_id, nexgy_uc_id)
