"""
Script: envia a fatura de energia da Unidade Consumidora (UC) para a leitura de fatura por IA (extrator IA Ecom).
Cliente: ecom | Grupo: UC | Contexto: custom code action de workflow do HubSpot (Python, beta), objeto
Unidade Consumidora, workflow 1948354428, que inicia a leitura de fatura. Action 19.
Fluxo: baixa a fatura do File Manager do HubSpot pelo id do arquivo, envia para o extrator (endpoint v4)
com start_workflow = "true" e o webhook de retorno, e devolve os ids da execução. O resultado da leitura
chega depois pelo webhook, no workflow 1948161827, que roda 1948161827/customEcomUpdateUCByWebhook.py.
Entradas (input fields): fatura (id do arquivo da fatura no File Manager do HubSpot).
Saídas: transactionId e functionId (texto, vazios em caso de falha); houve_erro (booleano: a fatura não foi
enviada para leitura); reason (texto), que começa com SENT ou FAILED.
Secrets usadas: UNIDADE_CONSUMIDORA_TOKEN (leitura do arquivo no HubSpot) e IA_ECOM_EXTRACTOR_TOKEN
(extrator). A URL do webhook de retorno (gatilho do workflow que recebe o resultado) fica fixa no código,
em WEBHOOK_URL, como no custom code do portal.
Convertido de customEcomSendFileUC.js (Node), com três mudanças: a fatura é enviada da memória, sem
arquivo temporário (o Node não esperava a remoção da pasta temporária e podia deixá-la para trás); o token
do HubSpot não vai mais no download da URL assinada, que não precisa dele; e resposta do extrator sem
transaction_id passa a ser tratada como falha, em vez de devolver saídas vazias.
Erros: toda falha devolve houve_erro = true e o motivo em reason, sem lançar exceção. No Python o HubSpot
trata hs_execution_state = FAIL_CONTINUE como sucesso, e uma exceção faria perder o reason.
Novas tentativas: as leituras no HubSpot tentam de novo em 429, 5XX e falha de rede. O envio ao extrator
dispara uma leitura, então só tenta de novo em 429 e quando a conexão nem abriu, para não iniciar duas
leituras da mesma fatura. Tudo dentro de um orçamento de 18 segundos, abaixo do limite de 20 segundos da
action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL chamada.
Nunca registram secrets, tokens nem o conteúdo da fatura ou da resposta do extrator.
"""
import mimetypes
import os
import time

import requests

HUBSPOT_FILES_URL = "https://api.hubapi.com/files/v3/files"
EXTRACTOR_URL = "https://qyxzg784z9.execute-api.us-east-1.amazonaws.com/prd/v4/energy-account/parse"
WEBHOOK_URL = "https://api-na1.hubapi.com/automation/v4/webhook-triggers/39941478/n6YG305"
SIGNED_URL_OPERATION = "HubSpot URL assinada da fatura"
DOWNLOAD_OPERATION = "HubSpot download da fatura"
EXTRACTOR_OPERATION = "Extrator IA Ecom envio da fatura"

DEFAULT_FILE_EXTENSION = "pdf"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
HUBSPOT_READ_TIMEOUT_SECONDS = 5
EXTRACTOR_READ_TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 1
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
# 429 é o único status em que o extrator com certeza não iniciou a leitura.
EXTRACTOR_RETRY_STATUS_CODES = {429}


def build_failure_output(failure_reason):
    return {
        "outputFields": {
            "transactionId": "",
            "functionId": "",
            "houve_erro": True,
            "reason": f"FAILED | {failure_reason}",
        }
    }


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


def send_request(operation, method, url, read_timeout, retry_status_codes, retry_after_read_failure, deadline, **request_options):
    # Só repete quando é seguro: status em retry_status_codes, conexão que não abriu e, se
    # retry_after_read_failure, falta de resposta. O log só cita tentativas quando há uma nova.
    # request_options vai direto para requests.request (headers, files, data).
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
                timeout=(CONNECT_TIMEOUT_SECONDS, attempt_read_timeout),
                **request_options,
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


def download_invoice(file_id, hubspot_token, deadline):
    # Pede ao HubSpot a URL assinada do arquivo e baixa o conteúdo. A URL assinada já autoriza o
    # download, então o token do HubSpot não é enviado para o servidor do arquivo.
    function_name = "download_invoice"
    start_time = time.monotonic()
    log(function_name, f"início: arquivo {file_id}")
    current_step = SIGNED_URL_OPERATION
    try:
        signed_url_response = send_request(
            SIGNED_URL_OPERATION,
            "GET",
            f"{HUBSPOT_FILES_URL}/{file_id}/signed-url",
            read_timeout=HUBSPOT_READ_TIMEOUT_SECONDS,
            retry_status_codes=TRANSIENT_STATUS_CODES,
            retry_after_read_failure=True,
            deadline=deadline,
            headers={"Authorization": f"Bearer {hubspot_token}"},
        )
        signed_url_data = signed_url_response.json()
        signed_url = signed_url_data.get("url")
        if not signed_url:
            raise ValueError("O HubSpot respondeu sem a URL assinada do arquivo.")
        file_extension = signed_url_data.get("extension")
        if not file_extension:
            log(function_name, f"arquivo sem extensão informada pelo HubSpot, usando {DEFAULT_FILE_EXTENSION}")
            file_extension = DEFAULT_FILE_EXTENSION

        current_step = DOWNLOAD_OPERATION
        download_response = send_request(
            DOWNLOAD_OPERATION,
            "GET",
            signed_url,
            read_timeout=HUBSPOT_READ_TIMEOUT_SECONDS,
            retry_status_codes=TRANSIENT_STATUS_CODES,
            retry_after_read_failure=True,
            deadline=deadline,
        )
        file_content = download_response.content
        if not file_content:
            raise ValueError("O arquivo da fatura veio vazio.")
    except Exception as error:
        log(function_name, f"fim com erro em {current_step}: {type(error).__name__}, {elapsed_since(start_time)}")
        raise
    log(function_name, f"fim: arquivo {file_id} baixado, extensão {file_extension}, {len(file_content)} bytes, {elapsed_since(start_time)}")
    return file_content, file_extension


def send_invoice_to_extractor(file_name, file_content, extractor_token, webhook_url, deadline):
    function_name = "send_invoice_to_extractor"
    start_time = time.monotonic()
    file_content_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
    log(function_name, f"início: {file_name}, tipo {file_content_type}")
    try:
        response = send_request(
            EXTRACTOR_OPERATION,
            "POST",
            EXTRACTOR_URL,
            read_timeout=EXTRACTOR_READ_TIMEOUT_SECONDS,
            retry_status_codes=EXTRACTOR_RETRY_STATUS_CODES,
            retry_after_read_failure=False,
            deadline=deadline,
            # O extrator espera o token puro, sem o prefixo Bearer, como no Node.
            headers={"authorization": extractor_token},
            # Envia o tipo do arquivo deduzido pela extensão (image/jpeg, application/pdf), como o form-data do Node.
            files={"file_field": (file_name, file_content, file_content_type)},
            data={
                "file_name": file_name,
                "start_workflow": "true",
                "webhook_url": webhook_url,
            },
        )
        extraction = response.json()
        transaction_id = extraction.get("transaction_id")
        function_id = extraction.get("step_function_execution_arn")
        if not transaction_id:
            raise ValueError(f"O extrator respondeu sem transaction_id. Campos recebidos: {sorted(extraction)}")
    except ValueError as error:
        log(function_name, f"fim com erro em {EXTRACTOR_OPERATION}: {error}, {elapsed_since(start_time)}")
        raise
    except Exception as error:
        log(function_name, f"fim com erro em {EXTRACTOR_OPERATION}: {type(error).__name__}, {elapsed_since(start_time)}")
        raise
    log(function_name, f"fim: leitura iniciada, transactionId {transaction_id}, {elapsed_since(start_time)}")
    return transaction_id, function_id


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    object_id = (event.get("object") or {}).get("objectId")
    input_fields = event.get("inputFields") or {}
    file_id = str(input_fields.get("fatura") or "").strip()
    if not file_id:
        log(function_name, f"fim: UC {object_id} sem fatura para enviar, {elapsed_since(start_time)}")
        return build_failure_output("a UC está sem fatura")
    if not file_id.isdigit():
        log(function_name, f"fim com erro: input field fatura não é um id de arquivo numérico, {elapsed_since(start_time)}")
        return build_failure_output("o campo fatura não tem um único id de arquivo")

    secrets = {
        "UNIDADE_CONSUMIDORA_TOKEN": os.getenv("UNIDADE_CONSUMIDORA_TOKEN"),
        "IA_ECOM_EXTRACTOR_TOKEN": os.getenv("IA_ECOM_EXTRACTOR_TOKEN"),
    }
    missing_inputs = [] if object_id else ["objectId"]
    missing_inputs += [f"secret {secret_name}" for secret_name, secret_value in secrets.items() if not secret_value]
    if missing_inputs:
        log(function_name, f"fim com erro: faltando {missing_inputs}, fatura não enviada, {elapsed_since(start_time)}")
        return build_failure_output(f"faltando {', '.join(missing_inputs)}")

    try:
        file_content, file_extension = download_invoice(file_id, secrets["UNIDADE_CONSUMIDORA_TOKEN"], deadline)
    except requests.HTTPError as error:
        log(
            function_name,
            f"fim com erro: download da fatura respondeu {error.response.status_code}: "
            f"{error.response.text[:500]}, {elapsed_since(start_time)}",
        )
        return build_failure_output(f"download da fatura respondeu HTTP {error.response.status_code}")
    except Exception as error:
        log(function_name, f"fim com erro no download da fatura: {type(error).__name__}, {elapsed_since(start_time)}")
        return build_failure_output(f"download da fatura: {type(error).__name__}")

    file_name = f"{object_id}.{file_extension}"
    try:
        transaction_id, function_id = send_invoice_to_extractor(
            file_name,
            file_content,
            secrets["IA_ECOM_EXTRACTOR_TOKEN"],
            WEBHOOK_URL,
            deadline,
        )
    except requests.HTTPError as error:
        log(
            function_name,
            f"fim com erro: {EXTRACTOR_OPERATION} respondeu {error.response.status_code}: "
            f"{error.response.text[:500]}, {elapsed_since(start_time)}",
        )
        return build_failure_output(f"o extrator respondeu HTTP {error.response.status_code}")
    except Exception as error:
        log(function_name, f"fim com erro em {EXTRACTOR_OPERATION}: {type(error).__name__}, {elapsed_since(start_time)}")
        return build_failure_output(f"envio ao extrator: {type(error).__name__}")

    log(function_name, f"fim: fatura da UC {object_id} enviada para leitura, {elapsed_since(start_time)}")
    return {
        "outputFields": {
            "transactionId": transaction_id,
            "functionId": function_id or "",
            "houve_erro": False,
            "reason": f"SENT | leitura {transaction_id} iniciada",
        }
    }
