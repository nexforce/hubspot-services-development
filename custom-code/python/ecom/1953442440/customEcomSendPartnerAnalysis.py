"""
Envia o CPF ou CNPJ do parceiro para análise reputacional na Risk3.
Cliente: ecom | Workflow de parceiro 1953442440, action 2 | Secret: nenhuma, usa o token da action 1
Entradas: risk3_token (saída da action 1), tipo_documento (CNPJ ou CPF) e cnpj (o documento, com ou sem pontuação).
Saídas: analysisId, produto_risk3 e erro_do_cnpj_risk3 (textos), houve_erro (booleano: a análise não foi confirmada) e
  reason (texto), que começa com SENT ou FAILED. A ramificação seguinte procura o código do erro (400, 408, 422...)
  em erro_do_cnpj_risk3: mudar esse texto exige mudar lá.
"""
import re
import time

import requests

ANALYSES_URL = "https://express-api.risk3.net.br/api/v0/analises"
ANALYSIS_RULE = {"ids": "risk3_multi_reguas_05352237000155_light_03", "type": "Risk3_multi_reguas"}
ANALYSIS_CACHE_DAYS = 30
TIME_BUDGET_SECONDS = 17  # a action é encerrada pelo HubSpot aos 20 segundos
CONNECT_TIMEOUT_SECONDS = 3
RETRY_WAIT_SECONDS = 1


class AnalysisError(Exception):
    """Falha com texto pronto para erro_do_cnpj_risk3."""


def normalize_document(raw_document, is_cnpj):
    document = re.sub(r"[^0-9A-Za-z]", "", raw_document).upper()
    if is_cnpj and re.fullmatch(r"[0-9]{13}", document):
        document = document.zfill(14)  # CNPJ que perdeu o zero inicial
    expected_format = r"[0-9A-Z]{12}[0-9]{2}" if is_cnpj else r"[0-9]{11}"
    if not re.fullmatch(expected_format, document):
        document_type = "CNPJ" if is_cnpj else "CPF"
        raise AnalysisError(f"400: formato de {document_type} inválido, {len(document)} caracteres, não enviado à Risk3")
    return document


def describe_response(response):
    # A Risk3 explica o erro em message (texto) ou em detail (texto, ou lista de campos com loc e msg).
    try:
        body = response.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    explanation = body.get("message") or body.get("detail") or "sem explicação"
    if isinstance(explanation, list):
        explanation = "; ".join(str(item.get("msg")) for item in explanation)
    # Tira números longos: um documento com "400" no meio levaria à ramificação errada.
    explanation = re.sub(r"\d[\d./-]{4,}", "(número)", str(explanation))
    return f"HTTP {response.status_code}: {explanation[:300]}"


def send_analysis(document, is_cnpj, risk3_token):
    if is_cnpj:
        url, params = ANALYSES_URL, {"product": "express_light"}
        body = {"cnpjs": [document], "rule": ANALYSIS_RULE, "analysis_cache": ANALYSIS_CACHE_DAYS}
    else:
        url, params = f"{ANALYSES_URL}/cpf", None
        body = {"cpfs": [document]}

    # Só repete quando a Risk3 não processou o pedido (429 ou conexão que não abriu), para não duplicar a análise.
    deadline = time.monotonic() + TIME_BUDGET_SECONDS
    for is_last_attempt in (False, True):
        read_timeout = max(1, deadline - time.monotonic() - CONNECT_TIMEOUT_SECONDS)
        try:
            response = requests.post(
                url, params=params, json=body, headers={"Venidera-AuthToken": risk3_token},
                timeout=(CONNECT_TIMEOUT_SECONDS, read_timeout),
            )
            if is_last_attempt or response.status_code != 429:
                break
        except requests.ConnectTimeout:
            if is_last_attempt:
                raise AnalysisError("408: a conexão com a Risk3 não abriu")
        except requests.Timeout:
            raise AnalysisError("408: a Risk3 não respondeu a tempo, a análise pode ter sido criada")
        print("Envio sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        raise AnalysisError(describe_response(response))

    try:
        return str(response.json()["data"]["records"][0]["id"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise AnalysisError(f"resposta sem o ID da análise, {describe_response(response)}")


def main(event):
    analysis_id = risk3_product = error_text = ""
    try:
        input_fields = event.get("inputFields") or {}
        risk3_token = str(input_fields.get("risk3_token") or "").strip()
        raw_document = str(input_fields.get("cnpj") or "").strip()
        is_cnpj = input_fields.get("tipo_documento") == "CNPJ"
        if not risk3_token:
            raise AnalysisError("faltando risk3_token, o login na Risk3 falhou")

        document = normalize_document(raw_document, is_cnpj)
        analysis_id = send_analysis(document, is_cnpj, risk3_token)
        risk3_product = "express_light" if is_cnpj else "express_pf"
        reason = f"SENT | análise {analysis_id}"
    except Exception as error:
        # Fora de AnalysisError, só o tipo: o texto do requests traz números que confundem a ramificação.
        error_text = str(error) if isinstance(error, AnalysisError) else type(error).__name__
        reason = f"FAILED | {error_text}"

    print(reason)  # nunca registrar o documento nem o token
    return {"outputFields": {
        "analysisId": analysis_id, "produto_risk3": risk3_product, "erro_do_cnpj_risk3": error_text,
        "houve_erro": bool(error_text), "reason": reason,
    }}
