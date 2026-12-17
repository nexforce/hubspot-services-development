"""
Consulta na Risk3 o resultado da análise reputacional do parceiro e grava no parceiro inscrito.
Cliente: ecom | Workflow de parceiro 1954194062, o mesmo código nas 6 actions de consulta
Secrets: RISK_USER, RISK_PASSWORD e PARCEIRO_TOKEN
Entradas: identificador__id_ (ID da análise) e tipo_documento (CNPJ ou CPF).
Saídas: houve_erro (booleano) e reason (texto), que começa com COMPLETED, PENDING ou FAILED. Um erro não para o fluxo:
  a próxima action tenta de novo, e o e-mail final usa o reason da última.
"""
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import unquote

import requests

RISK3_URL = "https://express-api.risk3.net.br/api/v0"
PARTNER_URL = "https://api.hubapi.com/crm/v3/objects/2-28091991"
REJECTED_CLASSIFICATIONS = ("vermelho", "roxo")
# Listas e números do HubSpot: um valor fora do esperado faria o HubSpot recusar a gravação inteira.
STRICT_PROPERTIES = ("natureza", "setor_econonimo", "situacao_especial", "numero_de_filiais", "numero_de_funcionarios")
# A action é encerrada pelo HubSpot aos 20 segundos: a Risk3 usa até 11, o resto fica para gravar no parceiro.
RISK3_BUDGET_SECONDS = 11
TOTAL_BUDGET_SECONDS = 17
CONNECT_TIMEOUT_SECONDS = 2
READ_TIMEOUT_SECONDS = 6
RETRY_WAIT_SECONDS = 1


class RequestError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def send_request(service, method, url, deadline, **options):
    # Repetir é seguro: login, consulta e gravação dos mesmos valores.
    for is_last_attempt in (False, True):
        status_code = None
        read_timeout = min(READ_TIMEOUT_SECONDS, max(1, deadline - time.monotonic()))
        try:
            response = requests.request(method, url, timeout=(CONNECT_TIMEOUT_SECONDS, read_timeout), **options)
            if response.ok:
                return response.json()
            status_code = response.status_code
            failure = f"{service} HTTP {status_code}: {describe_error(response)}"
            can_retry = status_code == 429 or status_code >= 500
        except (requests.ConnectionError, requests.Timeout) as error:
            failure = f"{service} {type(error).__name__}"
            can_retry = True
        if is_last_attempt or not can_retry or deadline - time.monotonic() < RETRY_WAIT_SECONDS + 1:
            raise RequestError(failure, status_code)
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
    # A senha pode estar gravada na secret em formato de URL (%40 no lugar de @).
    credentials = {"username": os.environ["RISK_USER"], "password": unquote(os.environ["RISK_PASSWORD"])}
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


def update_partner(partner_id, properties, deadline):
    headers = {"Authorization": f"Bearer {os.environ['PARCEIRO_TOKEN']}"}
    url = f"{PARTNER_URL}/{partner_id}"
    try:
        send_request("HubSpot parceiro", "PATCH", url, deadline, json={"properties": properties}, headers=headers)
    except RequestError as error:
        accepted = {name: value for name, value in properties.items() if name not in STRICT_PROPERTIES}
        if error.status_code != 400 or len(accepted) == len(properties):
            raise
        print(f"{error}. Gravando sem {', '.join(STRICT_PROPERTIES)}")
        send_request("HubSpot parceiro", "PATCH", url, deadline, json={"properties": accepted}, headers=headers)


def to_hubspot_date(raw_date):
    if not raw_date:
        return None
    text = str(raw_date).strip()
    try:
        if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
            return datetime.strptime(text, "%d/%m/%Y").date().isoformat()
        if re.match(r"\d{4}-\d{2}-\d{2}", text):
            # O Python 3.9 não lê "Z" nem fração de segundo com qualquer número de casas.
            parsed_date = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))
        else:
            parsed_date = parsedate_to_datetime(text)
    except (ValueError, TypeError, IndexError):
        print(f"Data da Risk3 em formato desconhecido, não gravada: {text[:40]}")
        return None
    if parsed_date.tzinfo:
        parsed_date = parsed_date.astimezone(timezone.utc)
    return parsed_date.date().isoformat()


def format_phone(raw_phone):
    digits = re.sub(r"\D", "", str(raw_phone or ""))
    if not digits:
        return None
    # Com 10 ou 11 dígitos, o 55 inicial é o DDD do Rio Grande do Sul, não o código do Brasil.
    has_country_code = digits.startswith("55") and len(digits) > 11
    return f"+{digits}" if has_country_code else f"+55{digits}"


def build_partner_properties(analysis_id, data, document_type):
    analysis = data.get("analise") or {}
    calculations = analysis.get("calculos") or {}
    classification = str(analysis.get("classificacao") or "").strip().lower()
    final_score = calculations.get("score_final")
    if not classification or final_score is None:
        raise ValueError("análise concluída sem classificação ou score")

    company = data.get("empresa") or {}
    properties = {
        "identificador__id_": analysis_id,
        "data_da_solicitacao": to_hubspot_date(data.get("data_da_solicitacao") or data.get("data_da_solicitação")),
        "data_da_finalizacao": to_hubspot_date(data.get("data_da_finalizacao") or data.get("data_da_finalização")),
        "data_de_validade": to_hubspot_date(data.get("data_de_validade")),
        "produto_risk3": "express_light" if document_type == "CNPJ" else "express_pf",
        "analise_de_credito": "Reprovado" if classification in REJECTED_CLASSIFICATIONS else "Aprovado",
        "score": f"{float(final_score):.2f}",
        "razao_social": company.get("razao_social"),
        "nome_fantasia": company.get("nome_fantasia"),
        "endereco": company.get("endereco"),
        "atividade_principal": company.get("atividade_principal"),
        "ramo_da_atividade": company.get("ramo_da_atividade"),
        "codigo_cnae": company.get("codigo_cnae"),
        "tipo_empresa": company.get("tipo_de_empresa"),
        "data_da_fundacao": to_hubspot_date(company.get("data_da_fundacao")),
        "natureza": re.sub(r"[()]", "", str(company.get("natureza_juridica") or "")),
        "codigo_natureza": company.get("codigo_natureza_juridica"),
        "setor_econonimo": company.get("setor_economico"),
        "situacao_cadastral": company.get("situacao_cadastral_cnpj"),
        "situacao_especial": company.get("situacao_especial_cnpj"),
        "inscricao_estadual": company.get("inscricao_estadual"),
        "numero_de_filiais": company.get("numero_de_filiais"),
        "numero_de_funcionarios": company.get("numero_de_funcionarios"),
        "telefone_da_empresa": format_phone(company.get("telefone_da_empresa")),
        "email_da_empresa": company.get("email_da_empresa"),
    }
    # O que a Risk3 não informou fica como já estava no parceiro.
    properties = {name: value for name, value in properties.items() if value not in (None, "")}

    # O alerta é da análise: sem alerta novo, o antigo é apagado.
    alert = (analysis.get("resultado_da_analise") or {}).get("alerta")
    alert_score = calculations.get("fator_de_alerta")
    properties["alerta_de_restricao"] = "" if alert is None else alert
    properties["score_alerta_de_restricao"] = "" if alert_score is None else alert_score
    return properties


def main(event):
    started_at = time.monotonic()
    hubspot_deadline = started_at + TOTAL_BUDGET_SECONDS
    partner_id = str((event.get("object") or {}).get("objectId") or "")
    input_fields = event.get("inputFields") or {}
    analysis_id = str(input_fields.get("identificador__id_") or "").strip()
    has_error = False
    properties = None  # só é preenchido quando a análise concluída foi gravada
    try:
        if not partner_id:
            raise ValueError("evento sem o ID do parceiro")
        if not analysis_id:
            raise ValueError("parceiro sem identificador__id_, a análise não foi enviada à Risk3")

        data = get_analysis(analysis_id, started_at + RISK3_BUDGET_SECONDS)
        if data.get("status") == "Concluída":
            properties = build_partner_properties(analysis_id, data, input_fields.get("tipo_documento"))
            update_partner(partner_id, properties, hubspot_deadline)
            reason = f"COMPLETED | análise {analysis_id}, {properties['analise_de_credito']}, score {properties['score']}"
        else:
            reason = f"PENDING | análise {analysis_id}, status {data.get('status')}"
    except Exception as error:
        has_error = True
        properties = None
        reason = f"FAILED | {type(error).__name__}: {error}"

    if properties is None and partner_id:
        # O workflow decide pelo score: o de uma análise antiga aprovaria ou reprovaria o parceiro antes da hora.
        try:
            update_partner(partner_id, {"score": ""}, hubspot_deadline)
        except Exception as clear_error:
            has_error = True
            reason += f" | score antigo não foi limpo: {clear_error}"

    print(reason)  # nunca registrar o token, as credenciais nem os dados completos da análise
    return {"outputFields": {"houve_erro": has_error, "reason": reason}}
