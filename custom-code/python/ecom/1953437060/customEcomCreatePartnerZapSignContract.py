"""
Cria o termo de adesão do parceiro na ZapSign, que envia o contrato por e-mail ao signatário.
Cliente: ecom | Workflow de parceiro 1953437060, action 4 | Secret: ZAPSIGN_TOKEN
Entradas: id_do_parceiro, razao_social, cnpj (CPF ou CNPJ do Parceiro), tipo_documento, endereco, telefone,
  data_de_envio_do_termo_de_adesao, contactEmail, contactFirstName, contactLastName, contactPhone e ownerEmail.
Saídas: token e url do contrato (texto), houve_erro (booleano: o contrato não foi confirmado) e reason (texto), que
  começa com CREATED ou FAILED. O ID do registro vai em external_id e volta no webhook da assinatura (1953104825).
"""
import os
import re
import time
from datetime import datetime, timedelta

import requests

CREATE_DOCUMENT_URL = "https://api.zapsign.com.br/api/v1/models/create-doc/"
DOCUMENT_PAGE_URL = "https://app.zapsign.com.br/conta/documentos/"
TEMPLATE_IDS = {"CNPJ": "772905c4-72b0-46ae-9de6-db4783d1e372", "CPF": "e31d54d8-ae64-4d42-8ca2-7b7196c4298c"}
DAYS_TO_SIGN = 6
REQUEST_TIMEOUT_SECONDS = 15
RETRY_WAIT_SECONDS = 2
REQUIRED_INPUTS = ("id_do_parceiro", "razao_social", "cnpj", "tipo_documento", "endereco",
                   "data_de_envio_do_termo_de_adesao", "contactEmail", "contactFirstName")


def format_document(document_type, document):
    digits = re.sub(r"\D", "", document)
    if document_type == "CPF" and len(digits) == 11:
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
    if document_type == "CNPJ" and len(digits) == 14:
        return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"
    raise ValueError(f"o documento do parceiro não é um {document_type} válido ({len(digits)} dígitos)")


def parse_date(value):
    # O workflow envia a data em milissegundos, à meia-noite UTC.
    return datetime.utcfromtimestamp(int(value) / 1000) if value.isdigit() else datetime.fromisoformat(value[:10])


def build_contract(partner_record_id, fields):
    document_type = fields["tipo_documento"]
    sent_date = parse_date(fields["data_de_envio_do_termo_de_adesao"])
    signer_name = f"{fields['contactFirstName']} {fields.get('contactLastName', '')}".strip()
    template_values = {
        "{{ID_DO_PARCEIRO}}": fields["id_do_parceiro"],
        "{{NOME_RAZAO_SOCIAL}}": fields["razao_social"],
        "{{CNPJ}}": format_document(document_type, fields["cnpj"]),
        "{{ENDERECO_COMPLETO}}": fields["endereco"],
        "{{E-MAIL}}": fields["contactEmail"],
        "{{TELEFONE}}": fields.get("contactPhone") or fields.get("telefone", ""),
        "{{NOME_REPRESENTANTE_LEGAL}}": signer_name,
        "{{DATA_ENVIO_TERMO_ADESAO}}": sent_date.strftime("%d/%m/%Y"),
        "{{NOME_PESSOA_FISICA}}": signer_name,
    }
    contract = {
        "template_id": TEMPLATE_IDS[document_type],
        "signer_name": signer_name,
        "signer_email": fields["contactEmail"],
        "send_automatic_email": True,
        "send_automatic_whatsapp": False,
        "lang": "pt-br",
        "reminder_every_n_days": 2,
        "external_id": str(partner_record_id),
        "date_limit_to_sign": (sent_date + timedelta(days=DAYS_TO_SIGN)).strftime("%Y-%m-%d"),
        "data": [{"de": variable, "para": value} for variable, value in template_values.items()],
    }
    if fields.get("ownerEmail"):
        contract["created_by"] = fields["ownerEmail"]
    return contract


def create_contract(contract, zapsign_token):
    def send():
        headers = {"Authorization": f"Bearer {zapsign_token}"}
        return requests.post(CREATE_DOCUMENT_URL, headers=headers, json=contract, timeout=REQUEST_TIMEOUT_SECONDS)

    try:
        response = send()
        if response.status_code == 429:  # só aqui é certo que nada foi criado; repetir em outro erro pode duplicar
            time.sleep(RETRY_WAIT_SECONDS)
            response = send()
    except requests.RequestException as error:
        raise RuntimeError(f"a ZapSign não respondeu ({type(error).__name__}); confira lá se o contrato foi criado") from None
    if not response.ok:
        raise RuntimeError(f"a ZapSign respondeu HTTP {response.status_code}: {response.text[:300]}")
    return response.json()["token"]


def main(event):
    document_token = ""
    has_error = False
    try:
        fields = {name: str(value or "").strip() for name, value in (event.get("inputFields") or {}).items()}
        missing_inputs = [name for name in REQUIRED_INPUTS if not fields.get(name)]
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")

        partner_record_id = event["object"]["objectId"]
        document_token = create_contract(build_contract(partner_record_id, fields), os.environ["ZAPSIGN_TOKEN"])
        reason = f"CREATED | contrato do parceiro {partner_record_id}"
        print(reason)
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"
        print(f"FAILED | {type(error).__name__}")  # o detalhe vai só no reason: a ZapSign pode repetir dados pessoais

    return {"outputFields": {
        "token": document_token,
        "url": DOCUMENT_PAGE_URL + document_token if document_token else "",
        "houve_erro": has_error,
        "reason": reason,
    }}
