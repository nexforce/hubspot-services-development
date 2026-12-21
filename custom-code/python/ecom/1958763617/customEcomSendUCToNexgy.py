"""
Envia a Unidade Consumidora (UC) para a Nexgy: acha ou cria o grupo e a empresa, depois cria a UC. Se a UC já existe
na Nexgy (nexgy_uc_id encontrado), só devolve o id, sem alterar nada nela.
Cliente: ecom | Workflow de UC 1958763617, action 3 | Secrets: ACCESS_TOKEN_HUBSPOT e NEXGY_API_KEY
Entrada: hs_object_id. Os dados da UC, do negócio e do contato são lidos no HubSpot, inclusive o nexgy_uc_id.
Saídas: nexgy_uc_id, nexgy_group_id, nexgy_company_id, nexgy_correlation_id (texto) e nexgy_erro_detalhe (texto:
  vazio no sucesso; na falha da Nexgy, a resposta dela como veio, que o passo de IA do workflow interpreta).
Distribuidora não encontrada pelo CNPJ: a UC vai com a CEMIG, como no Node.
"""
import os
import re
import time
from datetime import datetime, timezone

import requests

NEXGY_BASE_URL = "https://rest.nexgy.io"
NEXGY_HEADERS = {"Nexgy-Version": "2024-07-19", "User-Agent": "ecom/1.0 (+https://ecomenergia.com.br)"}
HUBSPOT_BASE_URL = "https://api.hubapi.com/crm/v3/objects"
UC_OBJECT_TYPE = "2-28158895"
UC_PROPERTIES = (
    "name,codigo_uc,cnpj,cnpj_da_distribuidora,id_submarket_nexgy,tipo_de_migracao,razao_social,pseudonimo,"
    "tipo_de_energia_contratada,consumo_mwm,a_unidade_e_b_optante_,nexgy_uc_id"
)
DEFAULT_DISTRIBUTOR_ID = "di_2kNQcO3KlsoRP5FbADezpfmQ1yx"  # CEMIG
ENERGY_TYPE_BY_CODE = {
    "I0": "Incentivada 0%",
    "I5": "Incentivada 50%",
    "I8": "Incentivada 80%",
    "I1": "Incentivada 100%",
    "CONVENCIONAL": "Convencional",
}
ID_KEYS = ("id", "Id", "ID", "consumerid", "consumerId", "consumerID")
REQUEST_TIMEOUT_SECONDS = 5
RETRY_WAIT_SECONDS = 1
MAX_ERROR_LENGTH = 1000



def send(method, url, headers, json_body=None, params=None):
    # GET repete uma vez em 429, 5XX e falha de rede. POST só em 429, para não criar registro duplicado.
    is_read = method == "GET"
    for is_last_attempt in (False, True):
        try:
            response = requests.request(method, url, headers=headers, json=json_body, params=params,
                                        timeout=REQUEST_TIMEOUT_SECONDS)
            retry = response.status_code == 429 or (is_read and response.status_code >= 500)
            if is_last_attempt or not retry:
                break
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt or not is_read:
                raise
        print(f"{method} sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        # Resposta como veio, para o passo de IA do workflow reconhecer a mensagem da Nexgy.
        raise RuntimeError(response.text or f"HTTP {response.status_code}")
    return response.json() if response.content else {}


def hubspot_get(path, hubspot_token, params=None):
    return send("GET", f"{HUBSPOT_BASE_URL}/{path}", {"Authorization": f"Bearer {hubspot_token}"}, params=params)


def extract_id(body):
    # A Nexgy devolve o id na raiz, em data ou em data.consumer, conforme a rota.
    for candidate in (body, body.get("data"), (body.get("data") or {}).get("consumer"), body.get("consumer")):
        if isinstance(candidate, dict):
            for key in ID_KEYS:
                if candidate.get(key):
                    return str(candidate[key])
    return None


def find_first_id(path, filter_field, value, nexgy_headers):
    body = send("GET", f"{NEXGY_BASE_URL}/{path}", nexgy_headers,
                params={f"filters[{filter_field}][$eq]": value, "limit": 1})
    results = body.get("data") or []
    return str(results[0]["id"]) if results else None


def only_digits(value):
    return re.sub(r"\D", "", str(value or ""))


def parse_volume(raw_volume):
    # Número puro e texto com vírgula decimal (1.5 vira "1,5"; 2.0 vira "2"), como o Node mandava.
    try:
        volume = float(str(raw_volume).strip().replace(",", "."))
    except ValueError:
        return None, None
    volume_text = str(int(volume)) if volume.is_integer() else str(volume)
    return volume, volume_text.replace(".", ",")


def read_contact(uc_id, hubspot_token):
    # Primeiro negócio da UC e primeiro contato desse negócio.
    deals = hubspot_get(f"{UC_OBJECT_TYPE}/{uc_id}/associations/deals", hubspot_token).get("results") or []
    if not deals:
        raise ValueError("Sem Negócio associado.")
    contacts = hubspot_get(f"deals/{deals[0]['id']}/associations/contacts", hubspot_token).get("results") or []
    if not contacts:
        raise ValueError("Sem Contato vinculado ao Negócio.")
    contact = hubspot_get(f"contacts/{contacts[0]['id']}", hubspot_token,
                          params={"properties": "firstname,lastname,email,phone"}).get("properties") or {}
    full_name = f"{contact.get('firstname') or ''} {contact.get('lastname') or ''}".strip()
    return full_name or "Não Informado", contact.get("email") or "", contact.get("phone") or ""


def send_uc(uc_id, hubspot_token, nexgy_headers, outputs):
    uc = hubspot_get(f"{UC_OBJECT_TYPE}/{uc_id}", hubspot_token, params={"properties": UC_PROPERTIES}).get("properties") or {}
    installation_number = (uc.get("codigo_uc") or "").strip()
    company_document = only_digits(uc.get("cnpj"))
    submarket_id = uc.get("id_submarket_nexgy")
    if not installation_number or not company_document or not submarket_id:
        raise ValueError("Campos obrigatórios ausentes no HubSpot.")
    legal_name = uc.get("razao_social") or uc.get("name") or "Sem Razão Social"
    trade_name = uc.get("pseudonimo") or uc.get("name") or "Sem Nome Fantasia"
    contact_name, contact_email, contact_phone = read_contact(uc_id, hubspot_token)

    distributor_id = None
    distributor_document = only_digits(uc.get("cnpj_da_distribuidora"))
    if distributor_document:
        try:
            distributor_id = find_first_id("distributors", "document", distributor_document, nexgy_headers)
        except Exception as error:
            print(f"Busca da distribuidora falhou: {type(error).__name__}")
    if not distributor_id:
        print("Aviso: distribuidora não encontrada pelo CNPJ, enviando com a CEMIG")
        distributor_id = DEFAULT_DISTRIBUTOR_ID

    correlation_id = f"HS-UC-{uc_id}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    outputs["nexgy_correlation_id"] = correlation_id
    metadata = {"source": "hubspot", "hubspot_object_id": str(uc_id), "correlation_id": correlation_id}

    group_name = f"Grupo {legal_name}"
    group_id = find_first_id("groups", "name", group_name, nexgy_headers)
    if not group_id:
        group_id = extract_id(send("POST", f"{NEXGY_BASE_URL}/groups", nexgy_headers,
                                   json_body={"name": group_name, "metadata": metadata}))
        print(f"Grupo criado: {group_id}")
    outputs["nexgy_group_id"] = group_id or ""

    # Empresa existente só é reaproveitada, nunca alterada.
    company_id = find_first_id("companies", "document", company_document, nexgy_headers)
    if not company_id:
        company_payload = {
            "name": legal_name, "companyName": legal_name, "document": company_document, "groupId": group_id,
            "contactName": contact_name, "contact_name": contact_name,
            "email": contact_email, "companyEmail": contact_email, "contactEmail": contact_email, "contact_email": contact_email,
            "phone": contact_phone, "telephone": contact_phone, "contactPhone": contact_phone, "contact_phone": contact_phone,
            "metadata": metadata,
        }
        company_id = extract_id(send("POST", f"{NEXGY_BASE_URL}/companies", nexgy_headers, json_body=company_payload))
        print(f"Empresa criada: {company_id}")
    outputs["nexgy_company_id"] = company_id or ""

    volume, volume_text = parse_volume(uc.get("consumo_mwm")) if uc.get("consumo_mwm") is not None else (None, None)
    uc_metadata = dict(metadata, contact_name=contact_name, contact_email=contact_email, contact_phone=contact_phone,
                       energyType=ENERGY_TYPE_BY_CODE.get(uc.get("tipo_de_energia_contratada")),
                       contractedVolume=volume, contracted_volume=volume_text)
    if str(uc.get("a_unidade_e_b_optante_")).strip().lower() == "true":
        uc_metadata["adverseCondition"] = "B-optante"
    consumer_payload = {
        "name": legal_name, "companyName": legal_name, "nickname": trade_name, "alias": trade_name[:10],
        "document": company_document, "companyId": company_id, "distributorId": distributor_id,
        "submarketId": submarket_id, "installationNumber": installation_number,
        "migration": uc.get("tipo_de_migracao") or None, "metadata": uc_metadata,
    }

    existing_uc_id = None
    saved_uc_id = (uc.get("nexgy_uc_id") or "").strip()
    if saved_uc_id:
        try:
            existing_uc_id = extract_id(send("GET", f"{NEXGY_BASE_URL}/consumers/{saved_uc_id}", nexgy_headers))
        except Exception as error:
            print(f"UC {saved_uc_id} não localizada na Nexgy ({type(error).__name__}), será criada")
    if existing_uc_id:
        # UC já enviada: só reaproveita o id. Não atualiza, para não sobrescrever correções feitas na Nexgy.
        print(f"UC já existe na Nexgy, nada enviado: {existing_uc_id}")
        outputs["nexgy_uc_id"] = existing_uc_id
    else:
        new_uc_id = extract_id(send("POST", f"{NEXGY_BASE_URL}/consumers", nexgy_headers, json_body=consumer_payload))
        print(f"UC criada na Nexgy: {new_uc_id}")
        outputs["nexgy_uc_id"] = new_uc_id or ""


def main(event):
    outputs = {"nexgy_uc_id": "", "nexgy_group_id": "", "nexgy_company_id": "", "nexgy_correlation_id": "",
               "nexgy_erro_detalhe": ""}
    try:
        uc_id = str(((event or {}).get("inputFields") or {}).get("hs_object_id") or "").strip()
        if not uc_id:
            raise ValueError("Identificador 'hs_object_id' ausente.")
        nexgy_key, hubspot_token = os.getenv("NEXGY_API_KEY"), os.getenv("ACCESS_TOKEN_HUBSPOT")
        if not nexgy_key or not hubspot_token:
            raise ValueError("Secret NEXGY_API_KEY ou ACCESS_TOKEN_HUBSPOT não configurada.")
        send_uc(uc_id, hubspot_token, dict(NEXGY_HEADERS, Authorization=nexgy_key), outputs)
    except Exception as error:
        outputs["nexgy_erro_detalhe"] = (str(error) or type(error).__name__)[:MAX_ERROR_LENGTH]
    # Nunca registrar token, CNPJ ou dados do contato: só ids e o erro.
    print(f"Erro: {outputs['nexgy_erro_detalhe']}" if outputs["nexgy_erro_detalhe"] else f"Concluído: UC Nexgy {outputs['nexgy_uc_id']}")
    return {"outputFields": outputs}
