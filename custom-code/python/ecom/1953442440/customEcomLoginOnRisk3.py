"""
Faz login na Risk3 e devolve o token usado pela action que envia o parceiro para análise.
Cliente: ecom | Workflow de parceiro 1953442440, action 1 | Secrets: RISK_USER e RISK_PASSWORD
Entrada: nenhuma.
Saídas: risk3_token (texto, vazio em caso de erro), houve_erro (booleano: não há token para seguir) e reason (texto),
  que começa com LOGGED_IN ou FAILED.
"""
import os
import time

import requests

LOGIN_URL = "https://express-api.risk3.net.br/api/v0/login"
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 2


def describe_response(response):
    # A Risk3 explica o erro em message (texto) ou em detail (texto, ou lista de campos com loc e msg).
    try:
        body = response.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    explanation = body.get("message") or body.get("detail") or "sem explicação"
    if isinstance(explanation, list):
        # Só loc e msg: os outros campos podem repetir a senha enviada.
        explanation = "; ".join(
            f"{'.'.join(str(part) for part in item.get('loc') or [])}: {item.get('msg')}" for item in explanation
        )
    return f"HTTP {response.status_code}, resposta da Risk3: {str(explanation)[:300]}"


def login(username, password):
    credentials = {"username": username, "password": password}
    for is_last_attempt in (False, True):
        try:
            response = requests.post(LOGIN_URL, json=credentials, timeout=REQUEST_TIMEOUT_SECONDS)
            if is_last_attempt or (response.status_code != 429 and response.status_code < 500):
                break
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt:
                raise
        print("Login sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        raise RuntimeError(describe_response(response))
    token = (response.json().get("data") or {}).get("token")
    if not token:
        raise RuntimeError(f"login sem token, {describe_response(response)}")
    return token


def main(event):
    risk3_token = ""
    has_error = False
    try:
        risk3_token = login(os.environ["RISK_USER"], os.environ["RISK_PASSWORD"])
        reason = "LOGGED_IN | token recebido"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)  # nunca registrar o token nem as credenciais
    return {"outputFields": {"risk3_token": risk3_token, "houve_erro": has_error, "reason": reason}}
