"""
Pede à Risk3 a análise de crédito Express Full da Unidade Consumidora (UC), consulta o resultado e grava na UC.
Cliente: ecom | Workflow de UC 1954075234, o mesmo código em todas as actions de código
Secrets: RISK_USER, RISK_PASSWORD e UNIDADE_CONSUMIDORA_TOKEN
Entradas: cnpj, identificador__id_, produto_risk3, risk3_resultado e risk3_tentativas. Com uma análise Express Full
  pendente na UC, só consulta. Nos outros casos, envia uma análise nova.
Saídas: risk3_resultado (concluida, payload_invalido ou erro), houve_erro (booleano) e reason (texto), que começa com
  COMPLETED, PENDING, INVALID_PAYLOAD ou FAILED. Atenção: com a análise pendente, a saída risk3_resultado é concluida e
  a propriedade risk3_resultado da UC é pendente. As ramificações do workflow tratam pendente como falha.
"""
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import unquote

import requests

RISK3_URL = "https://express-api.risk3.net.br/api/v0"
UC_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
# "express" é o valor que a action de envio já usava; na UC o produto é gravado como express_full.
RISK3_PRODUCT = "express"
UC_PRODUCT = "express_full"
# A action é encerrada pelo HubSpot aos 20 segundos: a Risk3 usa até 13, o resto fica para gravar na UC.
RISK3_BUDGET_SECONDS = 13
TOTAL_BUDGET_SECONDS = 17
CONNECT_TIMEOUT_SECONDS = 2
READ_TIMEOUT_SECONDS = 6
RETRY_WAIT_SECONDS = 1


def send_request(service, method, url, deadline, can_repeat=True, **options):
    for is_last_attempt in (False, True):
        time_left = max(1, deadline - time.monotonic())
        # O envio não se repete, então pode usar todo o tempo que resta.
        read_timeout = min(READ_TIMEOUT_SECONDS, time_left) if can_repeat else time_left
        try:
            response = requests.request(method, url, timeout=(CONNECT_TIMEOUT_SECONDS, read_timeout), **options)
            if response.ok:
                return response.json()
            failure = f"{service} HTTP {response.status_code}: {describe_error(response)}"
            can_retry = response.status_code == 429 or (can_repeat and response.status_code >= 500)
        except (requests.ConnectionError, requests.Timeout) as error:
            failure = f"{service} {type(error).__name__}"
            can_retry = can_repeat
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
    return re.sub(r"\d[\d./-]{9,}", "(número)", str(explanation))[:300]


def login_on_risk3(deadline):
    # A senha pode estar gravada na secret em formato de URL (%40 no lugar de @).
    credentials = {"username": os.environ["RISK_USER"], "password": unquote(os.environ["RISK_PASSWORD"])}
    login = send_request("Risk3 login", "POST", f"{RISK3_URL}/login", deadline, json=credentials)
    risk3_token = (login.get("data") or {}).get("token")
    if not risk3_token:
        raise RuntimeError("Risk3 login não devolveu token")
    return {"Venidera-AuthToken": risk3_token}


def request_analysis(cnpj, risk3_headers, deadline):
    # Sem repetição em queda de rede ou 5XX: a Risk3 pode ter criado a análise, e repetir criaria outra.
    created = send_request(
        "Risk3 envio", "POST", f"{RISK3_URL}/analises", deadline, can_repeat=False,
        params={"product": RISK3_PRODUCT}, json={"cnpjs": [cnpj]}, headers=risk3_headers,
    )
    records = (created.get("data") or {}).get("records") or [{}]
    analysis_id = records[0].get("id")
    if not analysis_id:
        raise RuntimeError("Risk3 envio não devolveu o ID da análise")
    return str(analysis_id)


def get_analysis(analysis_id, risk3_headers, deadline):
    analysis = send_request(
        "Risk3 consulta", "GET", f"{RISK3_URL}/analises/id/{analysis_id}", deadline, headers=risk3_headers,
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


def build_uc_properties(data):
    analysis = data.get("analise") or {}
    calculations = analysis.get("calculos") or {}
    classification = analysis.get("classificacao")
    final_score = calculations.get("score_final")
    if not classification or final_score is None:
        return None

    alert = (analysis.get("resultado_da_analise") or {}).get("alerta")
    alert_score = calculations.get("fator_de_alerta")
    return {
        "data_da_solicitacao": to_hubspot_date(data.get("data_da_solicitacao") or data.get("data_da_solicitação")),
        "data_da_finalizacao": to_hubspot_date(data.get("data_da_finalizacao") or data.get("data_da_finalização")),
        "data_de_validade": to_hubspot_date(data.get("data_de_validade")),
        "produto_risk3": UC_PRODUCT,
        "recomendacao_final": classification,
        "alerta_de_restricao": "" if alert is None else alert,
        "score": f"{float(final_score):.2f}",
        "score_alerta_de_restricao": "" if alert_score is None else alert_score,
        "nivel_de_aprovacao": "Nivel 2",
        "risk3_payload_invalido": "false",
    }


def main(event):
    started_at = time.monotonic()
    risk3_deadline = started_at + RISK3_BUDGET_SECONDS
    hubspot_deadline = started_at + TOTAL_BUDGET_SECONDS
    uc_id = str((event.get("object") or {}).get("objectId") or "")
    input_fields = event.get("inputFields") or {}
    analysis_id = None
    state = {}
    uc_result = None  # valor gravado na UC quando é diferente da saída
    try:
        if not uc_id:
            raise ValueError("evento sem o ID da UC")
        state["risk3_tentativas"] = int(float(input_fields.get("risk3_tentativas") or 0)) + 1

        # O CNPJ pode ter letras nas 12 primeiras posições (CNPJ alfanumérico).
        cnpj = re.sub(r"[^0-9A-Za-z]", "", str(input_fields.get("cnpj") or "")).upper()
        if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", cnpj):
            result, properties = "payload_invalido", {"risk3_payload_invalido": "true"}
            reason = f"INVALID_PAYLOAD | o documento da UC não é um CNPJ ({len(cnpj)} caracteres)"
        else:
            # Os dois testes evitam consultar a análise Light ou uma Full de uma inscrição anterior.
            if input_fields.get("risk3_resultado") == "pendente" and input_fields.get("produto_risk3") == UC_PRODUCT:
                analysis_id = str(input_fields.get("identificador__id_") or "").strip() or None

            risk3_headers = login_on_risk3(risk3_deadline)
            if not analysis_id:
                analysis_id = request_analysis(cnpj, risk3_headers, risk3_deadline)
                print(f"Análise {analysis_id} criada na Risk3")
                # Grava o ID antes de consultar, para a próxima action não criar outra análise.
                # O score é limpo porque o workflow decide por ele e poderia usar o de uma análise antiga.
                update_uc(uc_id, {
                    **state, "identificador__id_": analysis_id, "produto_risk3": UC_PRODUCT, "score": "",
                    "risk3_resultado": "pendente", "risk3_payload_invalido": "false",
                }, hubspot_deadline)

            data = get_analysis(analysis_id, risk3_headers, risk3_deadline)
            if data.get("status") != "Concluída":
                # A saída concluida leva à espera de 2 minutos e à próxima consulta, sem e-mail de falha.
                result, uc_result, properties = "concluida", "pendente", {}
                reason = f"PENDING | análise {analysis_id}, status {data.get('status')}"
            else:
                properties = build_uc_properties(data)
                if properties:
                    result = "concluida"
                    reason = (f"COMPLETED | análise {analysis_id}, {properties['recomendacao_final']}, "
                              f"score {properties['score']}")
                else:
                    # A UC fica pendente para a próxima action consultar esta análise, e não criar outra.
                    result, uc_result = "payload_invalido", "pendente"
                    properties = {"risk3_payload_invalido": "true"}
                    reason = f"INVALID_PAYLOAD | análise {analysis_id} concluída sem classificação ou score"

        update_uc(uc_id, {**properties, **state, "risk3_resultado": uc_result or result}, hubspot_deadline)
    except Exception as error:
        result = "erro"
        reason = f"FAILED | {type(error).__name__}: {error}"
        if analysis_id:
            # A análise existe na Risk3: a UC fica pendente para a próxima action só consultar.
            reason += f" | análise {analysis_id}"
            state.update({"identificador__id_": analysis_id, "produto_risk3": UC_PRODUCT})
        # Se esta gravação falhar, o workflow ainda recebe o erro pelas saídas.
        if uc_id and hubspot_deadline - time.monotonic() > 1:
            try:
                update_uc(uc_id, {**state, "risk3_resultado": "pendente" if analysis_id else "erro"}, hubspot_deadline)
            except Exception as save_error:
                print(f"Estado de erro não gravado na UC: {save_error}")

    print(reason)  # nunca registrar o token, as credenciais, o CNPJ nem os dados completos da análise
    return {"outputFields": {
        "risk3_resultado": result, "houve_erro": result in ("erro", "payload_invalido"), "reason": reason,
    }}
