"""
Procura parceiro em aberto (fora de Desqualificado) com o mesmo CPF ou CNPJ do formulário.
Cliente: ecom | Workflow de contato 1953103279, action 56 | Secret: ACCESS_TOKEN_HUBSPOT
Entrada: cpf_ou_cnpj_do_parceiro.
Saídas: documentType (enumeração CNPJ ou CPF), isActivePartner (booleano), houve_erro (booleano: a busca falhou, não
  criar parceiro) e reason (texto), que começa com FOUND, NOT_FOUND, INVALID_DOCUMENT (nada foi procurado) ou FAILED.
"""
import os
import re
import time

import requests

SEARCH_URL = "https://api.hubapi.com/crm/v3/objects/2-28091991/search"
DISQUALIFIED_STAGE_ID = "1311273992"
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 2


def identify_document(raw_document):
    document = re.sub(r"[.\-/\s]", "", raw_document)
    if re.fullmatch(r"[0-9]{11}", document):
        return "CPF", document
    if re.fullmatch(r"[0-9]{13}", document):
        document = document.zfill(14)  # CNPJ que perdeu o zero inicial
    if re.fullmatch(r"[A-Za-z0-9]{12}[0-9]{2}", document):
        return "CNPJ", document
    return None, document


def build_document_variants(document_type, document, raw_document):
    # O parceiro guarda o documento como foi digitado, então a busca tenta com e sem pontuação.
    if document_type == "CPF":
        formatted = f"{document[:3]}.{document[3:6]}.{document[6:9]}-{document[9:]}"
    else:
        formatted = f"{document[:2]}.{document[2:5]}.{document[5:8]}/{document[8:12]}-{document[12:]}"
    variants = {document, formatted, raw_document}
    if document_type == "CNPJ" and document.isdigit() and document.startswith("0"):
        variants.add(document[1:])
    return sorted(variant.lower() for variant in variants)  # o operador IN exige minúsculas


def search_open_partners(document_variants, hubspot_token):
    body = {
        "filterGroups": [{"filters": [
            {"propertyName": "cnpj", "operator": "IN", "values": document_variants},
            {"propertyName": "hs_pipeline_stage", "operator": "NOT_IN", "values": [DISQUALIFIED_STAGE_ID]},
        ]}],
        "limit": 10,
    }
    headers = {"Authorization": f"Bearer {hubspot_token}"}
    for is_last_attempt in (False, True):
        try:
            response = requests.post(SEARCH_URL, headers=headers, json=body, timeout=REQUEST_TIMEOUT_SECONDS)
            if is_last_attempt or (response.status_code != 429 and response.status_code < 500):
                break
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt:
                raise
        print("Busca sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return [partner["id"] for partner in response.json()["results"]]


def main(event):
    document_type = None
    partner_ids = []
    has_error = False
    try:
        input_fields = (event or {}).get("inputFields") or {}
        raw_document = str(input_fields.get("cpf_ou_cnpj_do_parceiro") or "").strip()
        document_type, document = identify_document(raw_document)
        if not document_type:
            reason = f"INVALID_DOCUMENT | documento com {len(document)} caracteres"
        else:
            hubspot_token = os.environ["ACCESS_TOKEN_HUBSPOT"]
            partner_ids = search_open_partners(
                build_document_variants(document_type, document, raw_document), hubspot_token
            )
            reason = f"FOUND | parceiro {', '.join(partner_ids)}" if partner_ids else "NOT_FOUND | nenhum parceiro em aberto"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)  # nunca registrar o documento nem o token
    output_fields = {"isActivePartner": bool(partner_ids), "houve_erro": has_error, "reason": reason}
    if document_type:
        output_fields["documentType"] = document_type
    return {"outputFields": output_fields}
