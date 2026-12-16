"""
Busca o contato do parceiro que vai assinar o contrato na ZapSign.
Cliente: ecom | Workflow de parceiro 1953437060, action 3 | Secret: PARCEIRO_TOKEN
Entrada: e_mail (do parceiro), que escolhe o contato quando há mais de um associado.
Saídas: contactEmail, contactFirstName, contactLastName e contactPhone (texto), houve_erro (booleano: não há contato
para assinar, não enviar o contrato) e reason (texto), que começa com FOUND ou FAILED.
"""
import os
import time

import requests

BASE_URL = "https://api.hubapi.com"
PARTNER_OBJECT_ID = "2-28091991"
REQUEST_TIMEOUT_SECONDS = 4
RETRY_WAIT_SECONDS = 1


def call_hubspot(method, path, hubspot_token, body=None):
    def send():
        headers = {"Authorization": f"Bearer {hubspot_token}"}
        return requests.request(method, BASE_URL + path, headers=headers, json=body, timeout=REQUEST_TIMEOUT_SECONDS)

    response = send()
    if response.status_code == 429 or response.status_code >= 500:
        time.sleep(RETRY_WAIT_SECONDS)
        response = send()
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return response.json()["results"]


def get_partner_contacts(partner_id, hubspot_token):
    associations_path = f"/crm/v4/objects/{PARTNER_OBJECT_ID}/{partner_id}/associations/contacts?limit=100"
    associations = call_hubspot("GET", associations_path, hubspot_token)
    if not associations:
        raise ValueError("o parceiro não tem contato associado")
    return call_hubspot("POST", "/crm/v3/objects/contacts/batch/read", hubspot_token, {
        "inputs": [{"id": str(association["toObjectId"])} for association in associations],
        "properties": ["firstname", "lastname", "phone", "email"],
    })


def choose_signer(contacts, partner_email):
    if len(contacts) == 1:
        return contacts[0]
    for contact in contacts:
        if partner_email and (contact["properties"].get("email") or "").strip().lower() == partner_email:
            return contact
    raise ValueError(f"o parceiro tem {len(contacts)} contatos e nenhum com o e-mail do parceiro")


def main(event):
    signer = {}
    has_error = False
    try:
        partner_email = str((event.get("inputFields") or {}).get("e_mail") or "").strip().lower()
        contacts = get_partner_contacts(event["object"]["objectId"], os.environ["PARCEIRO_TOKEN"])
        contact = choose_signer(contacts, partner_email)
        if not contact["properties"].get("email") or not contact["properties"].get("firstname"):
            raise ValueError(f"o contato {contact['id']} está sem nome ou sem e-mail")
        signer = contact["properties"]
        reason = f"FOUND | contato {contact['id']}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {
        "contactEmail": signer.get("email") or "",
        "contactFirstName": signer.get("firstname") or "",
        "contactLastName": signer.get("lastname") or "",
        "contactPhone": signer.get("phone") or "",
        "houve_erro": has_error,
        "reason": reason,
    }}
