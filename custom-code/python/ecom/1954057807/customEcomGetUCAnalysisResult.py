"""
Consulta na Risk3 o resultado da análise de crédito da Unidade Consumidora (UC) e grava na UC inscrita.
Cliente: ecom | Workflow de UC 1954057807, o mesmo código nas 6 actions de consulta
Secrets: RISK_USER, RISK_PASSWORD e UNIDADE_CONSUMIDORA_TOKEN
Entradas: identificador__id_ (ID da análise), risk3_tentativas e produto_risk3 (usado se a Risk3 não informar o produto).
Saídas: risk3_resultado (concluida, pendente, payload_invalido ou erro), houve_erro (booleano: true em erro e em
  payload_invalido, false em pendente) e reason (texto), que começa com COMPLETED, PENDING, INVALID_PAYLOAD ou FAILED.
"""
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

RISK3_URL = "https://express-api.risk3.net.br/api/v0"
UC_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
# A action é encerrada pelo HubSpot aos 20 segundos: a Risk3 usa até 11, o resto fica para gravar na UC.
RISK3_BUDGET_SECONDS = 11
TOTAL_BUDGET_SECONDS = 17
CONNECT_TIMEOUT_SECONDS = 2
READ_TIMEOUT_SECONDS = 6
RETRY_WAIT_SECONDS = 1
PRODUCTS = {
    "Xpress Full": "express_full",
    "Xpress Light": "express_light",
    "Xpress Pessoa Física": "express_pf",
}


def send_request(service, method, url, deadline, **options):
    # Repetir é seguro: login, consulta e gravação dos mesmos valores.
    for is_last_attempt in (False, True):
        read_timeout = min(READ_TIMEOUT_SECONDS, max(1, deadline - time.monotonic()))
        try:
            response = requests.request(method, url, timeout=(CONNECT_TIMEOUT_SECONDS, read_timeout), **options)
            if response.ok:
                return response.json()
            failure = f"{service} HTTP {response.status_code}: {describe_error(response)}"
            can_retry = response.status_code == 429 or response.status_code >= 500
        except (requests.ConnectionError, requests.Timeout) as error:
            failure = f"{service} {type(error).__name__}"
            can_retry = True
        if is_last_attempt or not can_retry or deadline - time.monotonic() < RETRY_WAIT_SECONDS + 1:
            raise RuntimeError(failure)
        print(f"{failure}, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)


def describe_error(response):
    try:
        body = response.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    explanation = body.get("message") or body.get("detail") or "sem explicação"
    if isinstance(explanation, list):
        # Só msg: os outros campos podem repetir a senha enviada.
        explanation = "; ".join(str(item.get("msg")) for item in explanation if isinstance(item, dict))
    return str(explanation)[:300]


def get_analysis(analysis_id, deadline):
    credentials = {"username": os.environ["RISK_USER"], "password": os.environ["RISK_PASSWORD"]}
    login = send_request("Risk3 login", "POST", f"{RISK3_URL}/login", deadline, json=credentials)
    risk3_token = (login.get("data") or {}).get("token")
    if not risk3_token:
        raise RuntimeError("Risk3 login não devolveu token")
    analysis = send_request(
        "Risk3 consulta", "GET", f"{RISK3_URL}/analises/id/{analysis_id}", deadline,
        headers={"Venidera-AuthToken": risk3_token},
    )
    data = analysis.get("data")
    if not data or not isinstance(data, dict):
        raise RuntimeError("Risk3 consulta devolveu a análise vazia")
    return data


def update_uc(uc_id, properties, deadline):
    headers = {"Authorization": f"Bearer {os.environ['UNIDADE_CONSUMIDORA_TOKEN']}"}
    send_request("HubSpot UC", "PATCH", f"{UC_URL}/{uc_id}", deadline, json={"properties": properties}, headers=headers)


def to_hubspot_date(raw_date):
    if not raw_date:
        return ""
    text = str(raw_date).strip()
    try:
        if re.match(r"\d{4}-\d{2}-\d{2}", text):
            # O Python 3.9 não lê "Z" nem fração de segundo com qualquer número de casas.
            parsed_date = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))
        else:
            parsed_date = parsedate_to_datetime(text)
    except (ValueError, TypeError, IndexError):
        raise ValueError(f"data da Risk3 em formato desconhecido: {text[:40]}")
    if parsed_date.tzinfo:
        parsed_date = parsed_date.astimezone(timezone.utc)
    return parsed_date.date().isoformat()


def build_uc_properties(analysis_id, data, fallback_product):
    analysis = data.get("analise") or {}
    calculations = analysis.get("calculos") or {}
    classification = analysis.get("classificacao")
    final_score = calculations.get("score_final")
    if not classification or final_score is None:
        return None

    product = PRODUCTS.get(data.get("produto")) or fallback_product or "express_light"
    alert = (analysis.get("resultado_da_analise") or {}).get("alerta")
    alert_score = calculations.get("fator_de_alerta")
    return {
        "identificador__id_": analysis_id,
        "data_da_solicitacao": to_hubspot_date(data.get("data_da_solicitacao") or data.get("data_da_solicitação")),
        "data_da_finalizacao": to_hubspot_date(data.get("data_da_finalizacao") or data.get("data_da_finalização")),
        "data_de_validade": to_hubspot_date(data.get("data_de_validade")),
        "produto_risk3": product,
        "recomendacao_final": classification,
        "alerta_de_restricao": "" if alert is None else alert,
        "score": f"{float(final_score):.2f}",
        "score_alerta_de_restricao": "" if alert_score is None else alert_score,
        "nivel_de_aprovacao": "Nivel 2" if product == "express_full" else "Nivel 1",
        "risk3_payload_invalido": "false",
    }


def main(event):
    started_at = time.monotonic()
    hubspot_deadline = started_at + TOTAL_BUDGET_SECONDS
    uc_id = str((event.get("object") or {}).get("objectId") or "")
    input_fields = event.get("inputFields") or {}
    attempts = None
    try:
        attempts = int(float(input_fields.get("risk3_tentativas") or 0)) + 1
        analysis_id = str(input_fields.get("identificador__id_") or "").strip()
        if not uc_id:
            raise ValueError("evento sem o ID da UC")
        if not analysis_id:
            raise ValueError("UC sem identificador__id_, a análise não foi enviada à Risk3")

        data = get_analysis(analysis_id, started_at + RISK3_BUDGET_SECONDS)
        if data.get("status") != "Concluída":
            result, properties = "pendente", {}
            reason = f"PENDING | análise {analysis_id}, status {data.get('status')}"
        else:
            properties = build_uc_properties(analysis_id, data, input_fields.get("produto_risk3"))
            if properties:
                result = "concluida"
                reason = (f"COMPLETED | análise {analysis_id}, {properties['produto_risk3']}, "
                          f"{properties['recomendacao_final']}, score {properties['score']}")
            else:
                result, properties = "payload_invalido", {"risk3_payload_invalido": "true"}
                reason = f"INVALID_PAYLOAD | análise {analysis_id} concluída sem classificação ou score"

        state = {"risk3_resultado": result, "risk3_tentativas": attempts}
        update_uc(uc_id, {**properties, **state}, hubspot_deadline)
    except Exception as error:
        result = "erro"
        reason = f"FAILED | {type(error).__name__}: {error}"
        # Registra o erro na UC, se ainda houver tempo. Se falhar, o workflow recebe o erro pelas saídas.
        if uc_id and hubspot_deadline - time.monotonic() > 1:
            try:
                state = {"risk3_resultado": result}
                if attempts is not None:
                    state["risk3_tentativas"] = attempts
                update_uc(uc_id, state, hubspot_deadline)
            except Exception as save_error:
                print(f"Estado de erro não gravado na UC: {save_error}")

    print(reason)  # nunca registrar o token, as credenciais nem os dados completos da análise
    return {"outputFields": {
        "risk3_resultado": result, "houve_erro": result in ("erro", "payload_invalido"), "reason": reason,
    }}
