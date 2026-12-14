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
Efeito: a fase do card nunca muda (nexgy_fase vem vazio); só as propriedades são sincronizadas.
Com a chave e a resposta do item 2, este script precisa ser reescrito para a /v1.

Script: sincroniza a fase e as propriedades da Unidade Consumidora (UC) com os dados da UC na Nexgy.
Cliente: ecom | Workflow: 1948814964, "[Python][UC - Migração] Validação diária de dados com a Nexgy"
(lista de workflows em ../sumario.md). Action 1 de 2: a action 2, customEcomSyncNexgyUCComments.py,
sincroniza os comentários.
Contexto: custom code action de workflow do HubSpot (Python, beta), objeto Unidade Consumidora
(2-28158895), workflow de sincronização diária com a Nexgy.
Chamada externa: Nexgy GET /consumers/{nexgy_uc_id} (a única desta action).
Fluxo: consulta a UC na Nexgy; move o card para a fase equivalente à fase da Nexgy; preenche
sigla_do_ativo, codigo_do_ativo, pseudonimo e cnpj quando diferem (o cnpj só quando está vazio no
HubSpot, para preservar a formatação já usada).
Entradas (input fields): hs_object_id, nexgy_uc_id, hs_pipeline_stage.
Saídas (sempre devolvidas, a action nunca termina com exceção; cadastre na action com estes tipos):
- nexgy_uc_encontrada (booleano): true quando a Nexgy devolveu os dados da UC.
- nexgy_fase (texto): fase da UC na Nexgy, como veio. Vazio quando a UC não foi encontrada.
- fase_alterada (booleano): true quando o card mudou de fase nesta execução.
- fase_hubspot (texto): id da fase do card depois da sincronização (a nova, se mudou; a atual, se não).
- houve_divergencia_propriedades (texto): "Sim" quando alguma propriedade precisou de atualização, "Não"
  nos demais casos, inclusive UC sem nexgy_uc_id ou não encontrada na Nexgy.
- propriedades_atualizadas (texto): nomes das propriedades gravadas, separados por vírgula.
- nexgy_sigla_do_ativo, nexgy_codigo_do_ativo, nexgy_pseudonimo, nexgy_cnpj (texto): valores da Nexgy
  (o cnpj formatado como 00.000.000/0000-00). Vazios quando a Nexgy não os tem.
- houve_erro (booleano): true quando alguma etapa falhou. Usado na ramificação que notifica o responsável.
- mensagem_erro (texto): as etapas que falharam e o motivo, separados por " | ". Vazio sem erro.
Secrets usadas: ACCESS_TOKEN_HUBSPOT (leitura e gravação no HubSpot) e NEXGY_API_KEY (API da Nexgy).
Origem: parte de fase e propriedades de customEcomDailySyncUC.py, que fazia também os comentários numa
action só. As regras são as mesmas daquele script: a falha da fase não impede as propriedades; se a
leitura das propriedades atuais falhar, nenhuma propriedade é gravada; propriedade recusada pelo HubSpot
por valor inválido (400) só gera aviso no log; UC sem nexgy_uc_id ou que a Nexgy não encontra (404) não é
erro.
Novas tentativas: leituras e gravações repetem o mesmo valor e tentam de novo em 429, 5XX e falha de
rede, dentro de um orçamento de 18 segundos, abaixo do limite de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto. Não registram
secrets nem dados da UC (cnpj, nome): só nomes de propriedades, fases e contagens.
"""
import os
import re
import time
import unicodedata

import requests

NEXGY_BASE_URL = "https://api.nexgy.io"
NEXGY_VERSION = "2024-07-19"
UC_OBJECT_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"

NEXGY_UC_OPERATION = "Nexgy consulta da UC"
UPDATE_STAGE_OPERATION = "HubSpot troca de fase da UC"
READ_UC_OPERATION = "HubSpot leitura das propriedades da UC"
UPDATE_PROPERTY_OPERATION = "HubSpot gravação de propriedade da UC"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 5
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 1
MAX_ERROR_MESSAGE_LENGTH = 1000
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}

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


def nexgy_phase_of(uc_data):
    return str(uc_data.get("phase") or uc_data.get("status") or "").strip()


def sync_stage(uc_object_id, uc_data, current_stage_id, hubspot_token, deadline):
    # Devolve o id da fase de destino quando o card foi movido, ou None quando não precisou mudar.
    function_name = "sync_stage"
    start_time = time.monotonic()
    nexgy_phase = nexgy_phase_of(uc_data)
    log(function_name, f"início: fase Nexgy '{nexgy_phase}', fase atual HubSpot '{current_stage_id}'")

    if is_blank(nexgy_phase):
        log(function_name, f"fim: UC sem fase na Nexgy, nada a fazer, {elapsed_since(start_time)}")
        return None
    normalized_phase = normalize_text(nexgy_phase)
    target_stage_id = STAGE_IDS_BY_NEXGY_PHASE.get(normalized_phase)
    if not target_stage_id:
        log(function_name, f"fim: fase '{normalized_phase}' sem equivalente no HubSpot, nada a fazer, {elapsed_since(start_time)}")
        return None
    if target_stage_id == str(current_stage_id or ""):
        log(function_name, f"fim: fase já alinhada ({target_stage_id}), {elapsed_since(start_time)}")
        return None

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
    return target_stage_id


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


def sync_properties(uc_object_id, uc_data, hubspot_token, deadline, updated_properties):
    # Preenche updated_properties com as propriedades gravadas, mesmo quando outra falha depois.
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
            updated_properties.append(hubspot_property)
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


def nexgy_value_outputs(uc_data):
    # Valores da Nexgy expostos para as próximas actions do workflow, com o nome da propriedade do HubSpot.
    outputs = {}
    for nexgy_field, hubspot_property in HUBSPOT_PROPERTY_BY_NEXGY_FIELD.items():
        value = (uc_data or {}).get(nexgy_field)
        if is_blank(value):
            outputs[f"nexgy_{hubspot_property}"] = ""
        elif hubspot_property == CNPJ_PROPERTY:
            outputs[f"nexgy_{hubspot_property}"] = format_cnpj(value)
        else:
            outputs[f"nexgy_{hubspot_property}"] = str(value).strip()
    return outputs


def new_result(current_stage_id):
    return {
        "uc_data": None,
        "stage_changed": False,
        "final_stage_id": str(current_stage_id or ""),
        "properties_diverged": False,
        "updated_properties": [],
        "error_messages": [],
    }


def run_sync(input_fields, uc_object_id, nexgy_uc_id, deadline):
    # Devolve o resultado da sincronização. Nunca lança exceção: cada falha entra em error_messages.
    function_name = "run_sync"
    current_stage_id = input_fields.get("hs_pipeline_stage")
    result = new_result(current_stage_id)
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
    # Sem os dados da Nexgy não há o que sincronizar: uma falha aqui encerra a execução.
    try:
        result["uc_data"] = fetch_nexgy_uc(nexgy_uc_id, api_key, deadline)
    except Exception as error:
        result["error_messages"].append(f"Consulta da UC na Nexgy: {describe_error(error)}")
        return result
    if result["uc_data"] is None:
        log(function_name, f"UC Nexgy {nexgy_uc_id} sem dados, sincronização ignorada")
        return result

    # Fase e propriedades rodam mesmo que uma falhe; cada falha entra na mensagem de erro.
    try:
        target_stage_id = sync_stage(uc_object_id, result["uc_data"], current_stage_id, hubspot_token, deadline)
        if target_stage_id:
            result["stage_changed"] = True
            result["final_stage_id"] = target_stage_id
    except Exception as error:
        result["error_messages"].append(f"Fase: {describe_error(error)}")
    try:
        result["properties_diverged"] = sync_properties(
            uc_object_id, result["uc_data"], hubspot_token, deadline, result["updated_properties"]
        )
    except Exception as error:
        result["properties_diverged"] = bool(result["updated_properties"])
        result["error_messages"].append(f"Propriedades: {describe_error(error)}")
    return result


def build_output(result, uc_object_id, nexgy_uc_id):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro e mensagem_erro, para a ramificação do workflow
    # notificar alguém, em vez de interromper a automação.
    error_messages = result["error_messages"]
    error_message = ""
    if error_messages:
        error_message = f"UC HubSpot {uc_object_id or '?'}, UC Nexgy {nexgy_uc_id or '?'}: " + " | ".join(error_messages)
    uc_data = result["uc_data"]
    output_fields = {
        "hs_execution_state": "SUCCESS",
        "nexgy_uc_encontrada": uc_data is not None,
        "nexgy_fase": nexgy_phase_of(uc_data) if uc_data else "",
        "fase_alterada": result["stage_changed"],
        "fase_hubspot": result["final_stage_id"],
        "houve_divergencia_propriedades": "Sim" if result["properties_diverged"] else "Não",
        "propriedades_atualizadas": ",".join(result["updated_properties"]),
        "houve_erro": bool(error_messages),
        "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
    }
    output_fields.update(nexgy_value_outputs(uc_data))
    return {"outputFields": output_fields}


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    uc_object_id = ""
    nexgy_uc_id = ""
    input_fields = {}
    try:
        input_fields = event.get("inputFields") or {}
        uc_object_id = str(input_fields.get("hs_object_id") or (event.get("object") or {}).get("objectId") or "").strip()
        nexgy_uc_id = str(input_fields.get("nexgy_uc_id") or "").strip()
        result = run_sync(input_fields, uc_object_id, nexgy_uc_id, deadline)
    except Exception as error:
        # Rede de segurança para erro inesperado do próprio script: a automação segue e o erro é notificado.
        result = new_result(input_fields.get("hs_pipeline_stage") if isinstance(input_fields, dict) else "")
        result["error_messages"].append(f"Erro inesperado: {describe_error(error)}")

    if result["error_messages"]:
        log(function_name, f"fim com erro: {' | '.join(result['error_messages'])}, {elapsed_since(start_time)}")
    else:
        log(
            function_name,
            f"fim: UC {uc_object_id} sincronizada, fase alterada: {result['stage_changed']}, "
            f"propriedades atualizadas: {result['updated_properties']}, {elapsed_since(start_time)}",
        )
    return build_output(result, uc_object_id, nexgy_uc_id)
