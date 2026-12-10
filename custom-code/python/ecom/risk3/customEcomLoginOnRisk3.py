"""
Script: login na API do Risk3 (análise de risco e crédito).
Cliente: ecom | Integração: risk3 | Contexto: custom code action de workflow do HubSpot (Python, beta).
Gera o token de autenticação usado pelos demais scripts de análise do Risk3 (UC e Parceiro).
Saída: risk3_token (texto).
Secrets usadas: RISK_USER, RISK_PASSWORD.
Convertido de customEcomLoginOnRisk3.js (Node).
Novas tentativas: o HubSpot só garante repetir a action em erro 429/5XX vindo do axios ou do
cliente oficial do HubSpot. Como não se sabe se vale para o requests, o script tenta de novo
por conta própria, dentro do limite de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o tempo gasto. Nunca registram o valor de
secrets nem do token.
"""
import os
import time
from urllib.parse import urlsplit

import requests

SCRIPT_NAME = "customEcomLoginOnRisk3"
RISK3_LOGIN_URL = "https://express-api.risk3.net.br/api/v0/login"
REQUEST_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 2
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
RETRY_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}


def log(function_name, message):
    print(f"[{SCRIPT_NAME}] [{function_name}] {message}")


def describe_endpoint(method, url):
    # Sem query string: parâmetros de URL podem carregar credenciais e nunca vão para o log.
    parts = urlsplit(url)
    return f"{method} {parts.scheme}://{parts.netloc}{parts.path}"


def elapsed_since(start_time):
    return f"{time.monotonic() - start_time:.2f}s"


def post_with_retry(url, payload):
    function_name = "post_with_retry"
    start_time = time.monotonic()
    endpoint = describe_endpoint("POST", url)
    log(function_name, f"início: {endpoint}, até {MAX_ATTEMPTS} tentativas")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        is_last_attempt = attempt == MAX_ATTEMPTS
        log(function_name, f"{endpoint}: tentativa {attempt} de {MAX_ATTEMPTS}, enviando")
        try:
            response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        except (requests.ConnectionError, requests.Timeout) as error:
            log(function_name, f"{endpoint}: tentativa {attempt} de {MAX_ATTEMPTS}, sem resposta ({type(error).__name__})")
            if is_last_attempt:
                log(function_name, f"fim com erro: {endpoint} sem resposta após {MAX_ATTEMPTS} tentativas, {elapsed_since(start_time)}")
                raise
        else:
            log(function_name, f"{endpoint}: tentativa {attempt} de {MAX_ATTEMPTS}, resposta {response.status_code}")
            if response.status_code not in RETRY_STATUS_CODES or is_last_attempt:
                if not response.ok:
                    log(function_name, f"fim com erro: {endpoint} respondeu {response.status_code}, {elapsed_since(start_time)}")
                response.raise_for_status()
                log(function_name, f"fim: {endpoint} respondeu {response.status_code}, {elapsed_since(start_time)}")
                return response
        log(function_name, f"{endpoint}: aguardando {RETRY_WAIT_SECONDS}s antes da próxima tentativa")
        time.sleep(RETRY_WAIT_SECONDS)


def main(event):
    function_name = "main"
    start_time = time.monotonic()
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

    login_endpoint = describe_endpoint("POST", RISK3_LOGIN_URL)
    try:
        response = post_with_retry(
            RISK3_LOGIN_URL,
            {"username": risk3_user, "password": risk3_password},
        )
        risk3_token = (response.json().get("data") or {}).get("token")
        if not risk3_token:
            raise ValueError("A Risk3 respondeu sem token em data.token.")
    except requests.HTTPError as error:
        log(
            function_name,
            f"fim com erro: login na Risk3 falhou em {login_endpoint}, resposta {error.response.status_code}: "
            f"{error.response.text[:500]}, {elapsed_since(start_time)}",
        )
        raise
    except Exception as error:
        log(function_name, f"fim com erro em {login_endpoint}: {type(error).__name__}: {error}, {elapsed_since(start_time)}")
        raise

    log(function_name, f"fim: token recebido de {login_endpoint}, {elapsed_since(start_time)}")
    return {"outputFields": {"risk3_token": risk3_token}}
