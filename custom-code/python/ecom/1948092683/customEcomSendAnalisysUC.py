"""
Script: envia uma nova análise ao Risk3 (CPF ou CNPJ) e grava o identificador da análise na
Unidade Consumidora (UC).
Cliente: ecom | Integração: risk3 | Workflow: 1948092683, "[Python] [06. Unidade consumidora] Analise de
Crédito = Conhecida → Alterar Status para Aguardando Retorno Análise Express Light / PF" (lista de
workflows em ../sumario.md).
Contexto: custom code action de workflow do HubSpot (Python, beta), objeto Unidade Consumidora
(2-28158895). Roda depois de customEcomLoginOnRisk3.py, no mesmo workflow.
Entradas (input fields): risk3_token (saída de customEcomLoginOnRisk3.py) e cnpj (CPF ou CNPJ, com ou
sem pontuação; é enviado à Risk3 como veio). Aceita o CNPJ alfanumérico, emitido pela Receita a partir
de julho de 2026; a versão Node descartava as letras e recusava esse CNPJ.
Saídas: hs_execution_state (SUCCESS ou FAIL_CONTINUE), identificador__id_, analysisId, produto_risk3.
Secrets usadas: UNIDADE_CONSUMIDORA_TOKEN (atualização da UC no HubSpot).
Convertido de customEcomSendAnalisysUC.js (Node).
Erros: como no Node, qualquer falha devolve hs_execution_state = FAIL_CONTINUE sem relançar o erro, então
o HubSpot não repete a action. Entradas e secret são conferidas antes de enviar a análise, para nunca
criar uma análise na Risk3 que não possa ser gravada na UC.
Novas tentativas: o envio da análise só é repetido quando a Risk3 com certeza não processou o pedido
(resposta 429 ou falha ao abrir a conexão). Depois de um 5XX ou de um timeout de leitura, repetir poderia
criar uma análise duplicada. A gravação na UC grava sempre os mesmos valores e por isso tenta de novo em
429, 5XX e falha de rede. Todas as tentativas cabem num orçamento de 18 segundos, abaixo do limite de 20
segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL
chamada. Nunca registram a secret, o risk3_token nem o documento completo (só os 4 últimos caracteres e
se os dígitos verificadores conferem).
"""
import os
import re
import time

import requests

RISK3_BASE_URL = "https://express-api.risk3.net.br/api/v0"
UC_OBJECT_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
CNPJ_PRODUCT = "express_light"
CPF_PRODUCT = "express_pf"
SEND_ANALYSIS_OPERATION = "Risk3 envio da análise"
UPDATE_UC_OPERATION = "HubSpot gravação na UC"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
RISK3_READ_TIMEOUT_SECONDS = 8
HUBSPOT_READ_TIMEOUT_SECONDS = 5
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 1
# Pedido recusado sem ser processado: repetir não duplica nada.
NOT_PROCESSED_STATUS_CODES = {429}
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}

FAIL_OUTPUT = {"outputFields": {"hs_execution_state": "FAIL_CONTINUE"}}


def log(function_name, message):
    print(f"[{function_name}] {message}")


def elapsed_since(start_time):
    return f"{time.monotonic() - start_time:.2f}s"


CPF_PATTERN = re.compile(r"[0-9]{11}")
# CNPJ alfanumérico (SERPRO, "Cálculo dos dígitos verificadores de CNPJ alfanumérico"): doze
# caracteres de 0 a 9 ou A a Z e dois dígitos verificadores numéricos. O CNPJ só com números
# continua válido e segue a mesma regra.
CNPJ_PATTERN = re.compile(r"[0-9A-Z]{12}[0-9]{2}")


def normalize_document(document):
    # Tira pontuação e espaços e passa letras para maiúscula; só aceita 0 a 9 e A a Z.
    return re.sub(r"[^0-9A-Za-z]", "", document).upper()


def mask_document(document):
    if not isinstance(document, str) or not document:
        return "(vazio)"
    characters = normalize_document(document)
    return f"***{characters[-4:]}" if characters else "(sem caracteres válidos)"


def has_valid_check_digits(characters):
    # Só para o log: diz se o CPF/CNPJ tem dígitos verificadores corretos, sem mostrar o número.
    # Valor de cada caractere = código ASCII menos 48 (0 a 9 valem 0 a 9, A vale 17, Z vale 42).
    if len(characters) not in (11, 14) or len(set(characters)) == 1:
        return False
    values = [ord(character) - 48 for character in characters]
    if len(characters) == 11:
        weight_sets = (list(range(10, 1, -1)), list(range(11, 1, -1)))
    else:
        weight_sets = ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    for weights in weight_sets:
        remainder = sum(value * weight for value, weight in zip(values, weights)) % 11
        expected_digit = 0 if remainder < 2 else 11 - remainder
        if values[len(weights)] != expected_digit:
            return False
    return True


def get_document_type(document):
    if not isinstance(document, str):
        return None
    characters = normalize_document(document)
    if CPF_PATTERN.fullmatch(characters):
        return "cpf"
    if CNPJ_PATTERN.fullmatch(characters):
        return "cnpj"
    return None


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


def send_request(operation, method, url, headers, json_body, read_timeout, retry_status_codes, retry_after_read_failure, deadline):
    # Só repete quando é seguro: status em retry_status_codes, conexão que não abriu e, se
    # retry_after_read_failure, falta de resposta. O log só cita tentativas quando há uma nova.
    function_name = "send_request"
    start_time = time.monotonic()
    log(function_name, f"início: {operation}")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        has_next_attempt = attempt < MAX_ATTEMPTS
        next_attempt_note = f"nova tentativa em {RETRY_WAIT_SECONDS}s (tentativa {attempt + 1} de {MAX_ATTEMPTS})"
        attempt_read_timeout = min(read_timeout, deadline - time.monotonic() - CONNECT_TIMEOUT_SECONDS)
        if attempt_read_timeout < 1:
            log(function_name, f"fim com erro: sem tempo para {operation} dentro do limite da action, {elapsed_since(start_time)}")
            raise TimeoutError(f"Sem tempo para {operation} dentro do limite da action.")

        try:
            response = requests.request(
                method,
                url,
                headers=headers,
                json=json_body,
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
                log(function_name, f"{operation}: resposta {status_code}")
                log(function_name, f"fim com erro: {operation} respondeu {status_code} ({reason}), {elapsed_since(start_time)}")
                response.raise_for_status()
        time.sleep(RETRY_WAIT_SECONDS)


def send_analysis(document_type, document, product, risk3_token, deadline):
    function_name = "send_analysis"
    start_time = time.monotonic()
    if document_type == "cpf":
        url = f"{RISK3_BASE_URL}/analises/cpf"
    else:
        url = f"{RISK3_BASE_URL}/analises?product={product}"
    log(function_name, f"início: análise {document_type.upper()} {mask_document(document)}, produto {product or CPF_PRODUCT}")
    try:
        response = send_request(
            SEND_ANALYSIS_OPERATION,
            "POST",
            url,
            headers={"Venidera-AuthToken": risk3_token},
            json_body={f"{document_type}s": [document]},
            read_timeout=RISK3_READ_TIMEOUT_SECONDS,
            retry_status_codes=NOT_PROCESSED_STATUS_CODES,
            retry_after_read_failure=False,
            deadline=deadline,
        )
        response_body = response.json()
    except Exception as error:
        log(function_name, f"fim com erro em {SEND_ANALYSIS_OPERATION}: {type(error).__name__}, {elapsed_since(start_time)}")
        raise
    log(function_name, f"fim: análise enviada, {elapsed_since(start_time)}")
    return response_body


def update_uc(object_id, properties, uc_token, deadline):
    function_name = "update_uc"
    start_time = time.monotonic()
    log(function_name, f"início: UC {object_id}, propriedades {sorted(properties)}")
    try:
        send_request(
            UPDATE_UC_OPERATION,
            "PATCH",
            f"{UC_OBJECT_URL}/{object_id}",
            headers={"Authorization": f"Bearer {uc_token}"},
            json_body={"properties": properties},
            read_timeout=HUBSPOT_READ_TIMEOUT_SECONDS,
            retry_status_codes=TRANSIENT_STATUS_CODES,
            retry_after_read_failure=True,
            deadline=deadline,
        )
    except Exception as error:
        log(function_name, f"fim com erro em {UPDATE_UC_OPERATION}: {type(error).__name__}, {elapsed_since(start_time)}")
        raise
    log(function_name, f"fim: UC {object_id} atualizada, {elapsed_since(start_time)}")


def get_analysis_id(analysis_response):
    if not isinstance(analysis_response, dict):
        return None, 0
    records = (analysis_response.get("data") or {}).get("records") or []
    if not isinstance(records, list) or not records or not isinstance(records[0], dict):
        return None, len(records) if isinstance(records, list) else 0
    return records[0].get("id"), len(records)


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    current_step = "validação das entradas"
    log(function_name, "início")

    try:
        object_id = (event.get("object") or {}).get("objectId")
        input_fields = event.get("inputFields") or {}
        risk3_token = input_fields.get("risk3_token")
        document = input_fields.get("cnpj")
        uc_token = os.getenv("UNIDADE_CONSUMIDORA_TOKEN")

        missing_inputs = [name for name, value in (("objectId", object_id), ("risk3_token", risk3_token)) if not value]
        if not uc_token:
            missing_inputs.append("secret UNIDADE_CONSUMIDORA_TOKEN")
        if missing_inputs:
            log(function_name, f"fim com erro: faltando {missing_inputs}, nenhuma análise enviada, {elapsed_since(start_time)}")
            return FAIL_OUTPUT

        document_type = get_document_type(document)
        if not document_type:
            log(function_name, f"fim com erro: UC {object_id}, documento inválido {mask_document(document)}, nenhuma análise enviada, {elapsed_since(start_time)}")
            return FAIL_OUTPUT
        product = CNPJ_PRODUCT if document_type == "cnpj" else None
        risk3_product = product or CPF_PRODUCT
        check_digits_status = "conferem" if has_valid_check_digits(normalize_document(document)) else "NÃO conferem"
        log(
            function_name,
            f"UC {object_id}: documento {document_type.upper()} {mask_document(document)}, "
            f"dígitos verificadores {check_digits_status}, produto {risk3_product}",
        )

        current_step = SEND_ANALYSIS_OPERATION
        analysis_response = send_analysis(document_type, document, product, risk3_token, deadline)
        analysis_id, records_count = get_analysis_id(analysis_response)
        log(function_name, f"Risk3 devolveu {records_count} registro(s), analysisId={analysis_id}")
        if not analysis_id:
            log(function_name, f"fim com erro: Risk3 não devolveu analysisId, UC {object_id} não atualizada, {elapsed_since(start_time)}")
            return FAIL_OUTPUT

        current_step = UPDATE_UC_OPERATION
        update_uc(object_id, {"identificador__id_": analysis_id, "produto_risk3": risk3_product}, uc_token, deadline)
    except requests.HTTPError as error:
        log(
            function_name,
            f"fim com erro: {current_step} respondeu {error.response.status_code}: "
            f"{error.response.text[:500]}, {elapsed_since(start_time)}",
        )
        return FAIL_OUTPUT
    except Exception as error:
        log(function_name, f"fim com erro em {current_step}: {type(error).__name__}, {elapsed_since(start_time)}")
        return FAIL_OUTPUT

    log(function_name, f"fim: UC {object_id} com identificador__id_={analysis_id} e produto_risk3={risk3_product}, {elapsed_since(start_time)}")
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "identificador__id_": analysis_id,
            "analysisId": analysis_id,
            "produto_risk3": risk3_product,
        }
    }
