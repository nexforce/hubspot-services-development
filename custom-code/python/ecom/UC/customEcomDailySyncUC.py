"""
Script: sincronização diária da Unidade Consumidora (UC) com a Nexgy (fase, propriedades e comentários).
Cliente: ecom | Grupo: UC | Contexto: custom code action de workflow do HubSpot (Python, beta), objeto
Unidade Consumidora (2-28158895), workflow de sincronização diária com a Nexgy.
Fluxo: consulta a UC na Nexgy pelo nexgy_uc_id; move o card para a fase equivalente à fase da Nexgy;
preenche sigla_do_ativo, codigo_do_ativo, pseudonimo e cnpj quando diferem (o cnpj só quando está vazio
no HubSpot, para preservar a formatação já usada); e cria uma nota para cada comentário da Nexgy que
ainda não virou nota.
Entradas (input fields): hs_object_id, nexgy_uc_id, hs_pipeline_stage.
Saídas (sempre devolvidas, a action nunca termina com exceção):
- hs_execution_state = SUCCESS.
- houve_divergencia_propriedades (texto): "Sim" quando alguma propriedade precisou de atualização, "Não"
  nos demais casos, inclusive UC sem nexgy_uc_id ou removida na Nexgy.
- houve_erro (booleano): true quando alguma etapa falhou. Usado na ramificação do workflow que notifica
  o responsável.
- mensagem_erro (texto): as etapas que falharam e o motivo de cada uma, separados por " | ". Vazio
  quando não houve erro.
Secrets usadas: ACCESS_TOKEN_HUBSPOT (leitura e gravação no HubSpot) e NEXGY_API_KEY (API da Nexgy).
Convertido do custom code em Node, com estas correções:
- Comentários: o Node comparava cada comentário com uma assinatura vazia, que existe em qualquer texto.
  Bastava a UC ter uma nota qualquer para nenhum comentário novo virar nota. Agora cada nota leva o id do
  comentário da Nexgy em texto visível, e um comentário só é ignorado se esse id ou o próprio texto do
  comentário já estiver numa nota (o texto cobre as notas antigas, criadas sem o id).
- Erros: o Node devolvia SUCCESS em qualquer falha e não avisava ninguém. Agora a falha é informada nas
  saídas houve_erro e mensagem_erro, para a ramificação do workflow notificar alguém. A falha de uma
  etapa (fase, propriedades, comentários) não impede as outras: as três rodam, e mensagem_erro lista
  todas as que falharam.
- Propriedades: se a leitura das propriedades atuais falhar, nenhuma propriedade é gravada (o Node
  seguia como se estivessem vazias e sobrescrevia o cnpj). Propriedade recusada pelo HubSpot por valor
  inválido (400) só gera aviso no log, como no Node; outras falhas contam como erro.
- Notas existentes são lidas em lote, não uma chamada por nota, para caber no limite de 20 segundos.
- O texto e o autor do comentário têm < > & escapados antes de entrar na nota.
- A saída houve_divergencia_propriedades é devolvida em todos os casos.
- Removido o código de datas e dropdowns, que não rodava: nenhuma propriedade mapeada usava essas regras.
Não verificado: se o endpoint de comentários da Nexgy pagina (só a primeira página é lida, como no Node)
e o tipo de associação 214 de nota com a UC (mantido do Node).
Novas tentativas: leituras e gravações que repetem o mesmo valor tentam de novo em 429, 5XX e falha de
rede. A criação de nota só tenta de novo quando a conexão nem abriu, para não duplicar a nota. Tudo
dentro de um orçamento de 18 segundos, abaixo do limite de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto. Não registram
secrets nem dados da UC (cnpj, nome, texto dos comentários): só nomes de propriedades, fases e contagens.
"""
import hashlib
import html
import os
import re
import time
import unicodedata

import requests

NEXGY_BASE_URL = "https://api.nexgy.io"
NEXGY_VERSION = "2024-07-19"
UC_OBJECT_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
NOTES_URL = "https://api.hubapi.com/crm/v3/objects/notes"
NOTE_TO_UC_ASSOCIATION_TYPE_ID = 214

NEXGY_UC_OPERATION = "Nexgy consulta da UC"
NEXGY_COMMENTS_OPERATION = "Nexgy consulta dos comentários"
UPDATE_STAGE_OPERATION = "HubSpot troca de fase da UC"
READ_UC_OPERATION = "HubSpot leitura das propriedades da UC"
UPDATE_PROPERTY_OPERATION = "HubSpot gravação de propriedade da UC"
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

STAGE_IDS_BY_NEXGY_PHASE = {
    "envio_para_migracao": "1366354025",
    "envio_da_documentacao": "1366354026",
    "envio_de_documentacao": "1366354026",
    "mapeamento_da_medicao": "1366354489",
    "mapeamento_de_medicao": "1366354489",
    "adequacao_smf": "1366354493",
    "cadastro_da_medicao": "1366354490",
    "cadastro_de_medicao": "1366354490",
    "aguardando_efetivacao_da_migracao": "1366354491",
    "aguardando_efetivacao_de_migracao": "1366354491",
    "finalizacao": "1366354491",
    "aguardando_troca_de_representacao": "1366354492",
    "aguardando_troca_da_representacao": "1366354492",
    "troca_de_representacao_varejista": "1366354492",
    "aprovado": "1061105420",
    "aprovada": "1061105420",
    "ativado": "1061105420",
}

# Campo da Nexgy -> propriedade da UC no HubSpot. Os demais campos da Nexgy não são sincronizados.
HUBSPOT_PROPERTY_BY_NEXGY_FIELD = {
    "assetAcronym": "sigla_do_ativo",
    "assetCode": "codigo_do_ativo",
    "companyName": "pseudonimo",
    "document": "cnpj",
}
CNPJ_PROPERTY = "cnpj"

DEFAULT_COMMENT_AUTHOR = "Sistema Nexgy"
COMMENT_ID_LABEL = "ID do comentário Nexgy:"

HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
WHITESPACE_PATTERN = re.compile(r"\s+")
CNPJ_PATTERN = re.compile(r"(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})")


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


def is_blank(value):
    return value is None or str(value).strip() == ""


def normalize_text(text):
    # Minúsculas, sem acento e com espaços trocados por _, como o Node fazia com a fase da Nexgy.
    without_accents = "".join(
        character for character in unicodedata.normalize("NFD", str(text).lower())
        if unicodedata.category(character) != "Mn"
    )
    return WHITESPACE_PATTERN.sub("_", without_accents)


def format_cnpj(value):
    # 14 dígitos viram 00.000.000/0000-00. Qualquer outra coisa volta como veio, como no Node.
    digits = re.sub(r"\D", "", str(value))
    if len(digits) != 14:
        return str(value).strip()
    return CNPJ_PATTERN.sub(r"\1.\2.\3/\4-\5", digits)


def plain_text(note_body):
    # Texto da nota sem HTML e com espaços normalizados, para comparar com o comentário da Nexgy.
    without_tags = HTML_TAG_PATTERN.sub(" ", note_body or "")
    return WHITESPACE_PATTERN.sub(" ", html.unescape(without_tags)).strip()


def nexgy_headers(api_key):
    return {"Authorization": api_key, "Nexgy-Version": NEXGY_VERSION}


def hubspot_headers(hubspot_token):
    return {"Authorization": f"Bearer {hubspot_token}"}


def fetch_nexgy_uc(nexgy_uc_id, api_key, deadline):
    # Devolve os dados da UC, ou None quando a Nexgy responde 404 (UC inexistente ou removida).
    function_name = "fetch_nexgy_uc"
    start_time = time.monotonic()
    log(function_name, f"início: UC Nexgy {nexgy_uc_id}")
    try:
        response = send_request(
            NEXGY_UC_OPERATION, "GET", f"{NEXGY_BASE_URL}/consumers/{nexgy_uc_id}",
            headers=nexgy_headers(api_key), deadline=deadline,
        )
    except requests.HTTPError as error:
        if error.response is not None and error.response.status_code == 404:
            log(function_name, f"fim: UC Nexgy {nexgy_uc_id} não existe ou foi removida (404), {elapsed_since(start_time)}")
            return None
        log(function_name, f"fim com erro em {NEXGY_UC_OPERATION}: {describe_error(error)}, {elapsed_since(start_time)}")
        raise
    except Exception as error:
        log(function_name, f"fim com erro em {NEXGY_UC_OPERATION}: {describe_error(error)}, {elapsed_since(start_time)}")
        raise

    body = response.json() or {}
    uc_data = body.get("data") or body.get("consumer") or body if isinstance(body, dict) else None
    if not isinstance(uc_data, dict) or not uc_data:
        log(function_name, f"fim: Nexgy respondeu sem dados da UC, {elapsed_since(start_time)}")
        return None
    log(function_name, f"fim: campos recebidos {sorted(uc_data)}, {elapsed_since(start_time)}")
    return uc_data


def sync_stage(uc_object_id, uc_data, current_stage_id, hubspot_token, deadline):
    function_name = "sync_stage"
    start_time = time.monotonic()
    nexgy_phase = uc_data.get("phase") or uc_data.get("status") or ""
    log(function_name, f"início: fase Nexgy '{nexgy_phase}', fase atual HubSpot '{current_stage_id}'")

    if is_blank(nexgy_phase):
        log(function_name, f"fim: UC sem fase na Nexgy, nada a fazer, {elapsed_since(start_time)}")
        return
    normalized_phase = normalize_text(nexgy_phase)
    target_stage_id = STAGE_IDS_BY_NEXGY_PHASE.get(normalized_phase)
    if not target_stage_id:
        log(function_name, f"fim: fase '{normalized_phase}' sem equivalente no HubSpot, nada a fazer, {elapsed_since(start_time)}")
        return
    if target_stage_id == str(current_stage_id or ""):
        log(function_name, f"fim: fase já alinhada ({target_stage_id}), {elapsed_since(start_time)}")
        return

    try:
        send_request(
            UPDATE_STAGE_OPERATION, "PATCH", f"{UC_OBJECT_URL}/{uc_object_id}",
            headers=hubspot_headers(hubspot_token), deadline=deadline,
            json_body={"properties": {"hs_pipeline_stage": target_stage_id}},
        )
    except Exception as error:
        log(function_name, f"fim com erro em {UPDATE_STAGE_OPERATION}: {describe_error(error)}, {elapsed_since(start_time)}")
        raise
    log(function_name, f"fim: card movido de '{current_stage_id}' para '{target_stage_id}', {elapsed_since(start_time)}")


def read_current_properties(uc_object_id, hubspot_token, deadline):
    response = send_request(
        READ_UC_OPERATION, "GET", f"{UC_OBJECT_URL}/{uc_object_id}",
        headers=hubspot_headers(hubspot_token), deadline=deadline,
        params={"properties": ",".join(HUBSPOT_PROPERTY_BY_NEXGY_FIELD.values())},
    )
    return (response.json() or {}).get("properties") or {}


def build_properties_to_update(uc_data, current_properties):
    function_name = "build_properties_to_update"
    properties_to_update = {}
    for nexgy_field, hubspot_property in HUBSPOT_PROPERTY_BY_NEXGY_FIELD.items():
        nexgy_value = uc_data.get(nexgy_field)
        if is_blank(nexgy_value):
            continue
        current_value = current_properties.get(hubspot_property)

        if hubspot_property == CNPJ_PROPERTY:
            if not is_blank(current_value):
                log(function_name, "cnpj já preenchido no HubSpot, formatação preservada")
                continue
            properties_to_update[hubspot_property] = format_cnpj(nexgy_value)
            continue

        new_value = str(nexgy_value).strip()
        if not is_blank(current_value) and str(current_value) == new_value:
            continue
        properties_to_update[hubspot_property] = new_value
    return properties_to_update


def sync_properties(uc_object_id, uc_data, hubspot_token, deadline):
    # Devolve True quando alguma propriedade precisou de atualização (houve divergência).
    function_name = "sync_properties"
    start_time = time.monotonic()
    log(function_name, f"início: UC {uc_object_id}")

    try:
        current_properties = read_current_properties(uc_object_id, hubspot_token, deadline)
    except Exception as error:
        log(function_name, f"fim com erro em {READ_UC_OPERATION}: {describe_error(error)}, nenhuma propriedade gravada, {elapsed_since(start_time)}")
        raise

    properties_to_update = build_properties_to_update(uc_data, current_properties)
    if not properties_to_update:
        log(function_name, f"fim: nenhuma propriedade divergente, {elapsed_since(start_time)}")
        return False

    # Uma gravação por propriedade, como no Node: um valor recusado não impede as demais.
    failed_properties = []
    for hubspot_property, new_value in properties_to_update.items():
        try:
            send_request(
                UPDATE_PROPERTY_OPERATION, "PATCH", f"{UC_OBJECT_URL}/{uc_object_id}",
                headers=hubspot_headers(hubspot_token), deadline=deadline,
                json_body={"properties": {hubspot_property: new_value}},
            )
            log(function_name, f"{hubspot_property} atualizada")
        except requests.HTTPError as error:
            if error.response is not None and error.response.status_code == 400:
                log(function_name, f"aviso: {hubspot_property} recusada pelo HubSpot por valor inválido: {describe_error(error)}")
            else:
                log(function_name, f"{hubspot_property} não gravada: {describe_error(error)}")
                failed_properties.append(hubspot_property)
        except Exception as error:
            log(function_name, f"{hubspot_property} não gravada: {describe_error(error)}")
            failed_properties.append(hubspot_property)

    if failed_properties:
        log(function_name, f"fim com erro: propriedades não gravadas {failed_properties}, {elapsed_since(start_time)}")
        raise RuntimeError(f"Propriedades não gravadas: {failed_properties}")
    log(function_name, f"fim: propriedades divergentes {sorted(properties_to_update)}, {elapsed_since(start_time)}")
    return True


def fetch_nexgy_comments(nexgy_uc_id, api_key, deadline):
    response = send_request(
        NEXGY_COMMENTS_OPERATION, "GET", f"{NEXGY_BASE_URL}/consumers/{nexgy_uc_id}/comments",
        headers=nexgy_headers(api_key), deadline=deadline,
    )
    comments = (response.json() or {}).get("data") or []
    return comments if isinstance(comments, list) else []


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


def sync_comments(uc_object_id, nexgy_uc_id, api_key, hubspot_token, deadline):
    function_name = "sync_comments"
    start_time = time.monotonic()
    log(function_name, f"início: UC Nexgy {nexgy_uc_id}")

    try:
        comments = fetch_nexgy_comments(nexgy_uc_id, api_key, deadline)
        valid_comments = [fields for fields in map(comment_fields, comments) if fields[2]]
        if not valid_comments:
            log(function_name, f"fim: nenhum comentário na Nexgy, {elapsed_since(start_time)}")
            return
        existing_note_texts = fetch_existing_note_texts(uc_object_id, hubspot_token, deadline)
    except Exception as error:
        log(function_name, f"fim com erro: {describe_error(error)}, {elapsed_since(start_time)}")
        raise

    created_count = 0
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
            log(function_name, f"fim com erro em {CREATE_NOTE_OPERATION}: {describe_error(error)}, {created_count} notas criadas antes da falha, {elapsed_since(start_time)}")
            raise
        # Conta a nota recém-criada, para um comentário repetido na mesma execução não virar outra nota.
        existing_note_texts.append(plain_text(note_body))
        created_count += 1

    log(function_name, f"fim: {len(valid_comments)} comentários na Nexgy, {created_count} notas criadas, {elapsed_since(start_time)}")


def build_output(properties_diverged, error_messages, uc_object_id, nexgy_uc_id):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro e mensagem_erro, para a ramificação do workflow
    # notificar alguém, em vez de interromper a automação.
    error_message = ""
    if error_messages:
        error_message = f"UC HubSpot {uc_object_id or '?'}, UC Nexgy {nexgy_uc_id or '?'}: " + " | ".join(error_messages)
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "houve_divergencia_propriedades": "Sim" if properties_diverged else "Não",
            "houve_erro": bool(error_messages),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
        }
    }


def run_sync(input_fields, uc_object_id, nexgy_uc_id, deadline):
    # Devolve (houve divergência de propriedades, lista de mensagens de erro). Nunca lança exceção.
    function_name = "run_sync"
    if not uc_object_id:
        return False, ["Entrada: input field hs_object_id vazio"]
    if not nexgy_uc_id:
        log(function_name, f"UC {uc_object_id} sem nexgy_uc_id, sincronização ignorada")
        return False, []

    hubspot_token = os.getenv("ACCESS_TOKEN_HUBSPOT")
    api_key = os.getenv("NEXGY_API_KEY")
 
    missing_secrets = [name for name, value in (("ACCESS_TOKEN_HUBSPOT", hubspot_token), ("NEXGY_API_KEY", api_key)) if not value]
    if missing_secrets:
        return False, [f"Configuração: secrets não configuradas {missing_secrets}"]

    log(function_name, f"UC HubSpot {uc_object_id}, UC Nexgy {nexgy_uc_id}")
    # Sem os dados da Nexgy não há o que sincronizar: uma falha aqui encerra a execução.
    try:
        uc_data = fetch_nexgy_uc(nexgy_uc_id, api_key, deadline)
    except Exception as error:
        return False, [f"Consulta da UC na Nexgy: {describe_error(error)}"]
    if uc_data is None:
        log(function_name, f"UC Nexgy {nexgy_uc_id} sem dados, sincronização ignorada")
        return False, []

    # As três etapas rodam mesmo que uma falhe; cada falha entra na mensagem de erro.
    error_messages = []
    properties_diverged = False
    try:
        sync_stage(uc_object_id, uc_data, input_fields.get("hs_pipeline_stage"), hubspot_token, deadline)
    except Exception as error:
        error_messages.append(f"Fase: {describe_error(error)}")
    try:
        properties_diverged = sync_properties(uc_object_id, uc_data, hubspot_token, deadline)
    except Exception as error:
        error_messages.append(f"Propriedades: {describe_error(error)}")
    try:
        sync_comments(uc_object_id, nexgy_uc_id, api_key, hubspot_token, deadline)
    except Exception as error:
        error_messages.append(f"Comentários: {describe_error(error)}")
    return properties_diverged, error_messages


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
        properties_diverged, error_messages = run_sync(input_fields, uc_object_id, nexgy_uc_id, deadline)
    except Exception as error:
        # Rede de segurança para erro inesperado do próprio script: a automação segue e o erro é notificado.
        properties_diverged, error_messages = False, [f"Erro inesperado: {describe_error(error)}"]

    if error_messages:
        log(function_name, f"fim com erro: {' | '.join(error_messages)}, {elapsed_since(start_time)}")
    else:
        log(function_name, f"fim: UC {uc_object_id} sincronizada, divergência de propriedades: {properties_diverged}, {elapsed_since(start_time)}")
    return build_output(properties_diverged, error_messages, uc_object_id, nexgy_uc_id)
