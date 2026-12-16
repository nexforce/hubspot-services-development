"""
Script: login na API do Risk3 (análise de risco e crédito).
Cliente: ecom | Integração: risk3 | Workflow: 1948092683, "[Python] [06. Unidade consumidora] Analise de
Crédito = Conhecida → Alterar Status para Aguardando Retorno Análise Express Light / PF" (lista de
workflows em ../sumario.md).
Contexto: custom code action de workflow do HubSpot (Python, beta).
Gera o token de autenticação usado por customEcomSendAnalisysUC.py, a action seguinte do mesmo workflow.
Saída: risk3_token (texto).
Secrets usadas: RISK_USER, RISK_PASSWORD.
Convertido de customEcomLoginOnRisk3.js (Node).
Novas tentativas: o HubSpot só garante repetir a action em erro 429/5XX vindo do axios ou do
cliente oficial do HubSpot. Como não se sabe se vale para o requests, o script tenta de novo
por conta própria em 429, 5XX e falha de rede (o login não cria nada, então repetir é seguro),
dentro de um orçamento de 18 segundos, abaixo do limite de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL
chamada. Só citam tentativas quando há uma nova. Nunca registram o valor de secrets nem do token.
"""
import os
import time

import requests

RISK3_LOGIN_URL = "https://express-api.risk3.net.br/api/v0/login"
LOGIN_OPERATION = "Risk3 login"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
RISK3_READ_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 2
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}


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


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    risk3_user = os.getenv("RISK_USER")
    risk3_password = os.getenv("RISK_PASSWORD")
    missing_secrets = [
        secret_name
        for secret_name, secret_value in (("RISK_USER", risk3_user), ("RISK_PASSWORD", risk3_password))
        if not secret_value
    ]
    if missing_secrets:
        log(function_name, f"fim com erro: secrets ausentes {missing_secrets}, {elapsed_since(start_time)}")
        raise ValueError(f"Secrets não configuradas na action: {', '.join(missing_secrets)}.")
    log(function_name, "secrets RISK_USER e RISK_PASSWORD encontradas")

    try:
        response = send_request(
            LOGIN_OPERATION,
            "POST",
            RISK3_LOGIN_URL,
            headers={},
            json_body={"username": risk3_user, "password": risk3_password},
            read_timeout=RISK3_READ_TIMEOUT_SECONDS,
            retry_status_codes=TRANSIENT_STATUS_CODES,
            retry_after_read_failure=True,
            deadline=deadline,
        )
        risk3_token = (response.json().get("data") or {}).get("token")
        if not risk3_token:
            raise ValueError("A Risk3 respondeu sem token em data.token.")
    except requests.HTTPError as error:
        log(
            function_name,
            f"fim com erro: {LOGIN_OPERATION} respondeu {error.response.status_code}: "
            f"{error.response.text[:500]}, {elapsed_since(start_time)}",
        )
        raise
    except ValueError as error:
        log(function_name, f"fim com erro em {LOGIN_OPERATION}: {error}, {elapsed_since(start_time)}")
        raise
    except Exception as error:
        # Só o tipo: a mensagem das exceções de rede do requests traz o endereço chamado.
        log(function_name, f"fim com erro em {LOGIN_OPERATION}: {type(error).__name__}, {elapsed_since(start_time)}")
        raise

    log(function_name, f"fim: token recebido em {LOGIN_OPERATION}, {elapsed_since(start_time)}")
    return {"outputFields": {"risk3_token": risk3_token}}
