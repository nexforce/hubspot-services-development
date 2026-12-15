"""
Cria no parceiro novo uma nota que cita o registro anterior, desqualificado.
Cliente: ecom | Workflow de contato 1953103279, action 79 | Secret: ACCESS_TOKEN_HUBSPOT
Entradas: unqualifiedId (saída da action 69) e hs_object_id (Parceiro associado ao contato criado por último).
Saídas: houve_erro (booleano: a nota não foi criada) e reason (texto), que começa com CREATED ou FAILED.
"""
import os
import time

import requests

NOTES_URL = "https://api.hubapi.com/crm/v3/objects/notes"
NOTE_TO_PARTNER_ASSOCIATION_TYPE_ID = 76
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 2


def create_note(partner_id, note_text, hubspot_token):
    body = {
        "properties": {"hs_note_body": note_text, "hs_timestamp": int(time.time() * 1000)},
        "associations": [{
            "to": {"id": partner_id},
            "types": [{
                "associationCategory": "USER_DEFINED",
                "associationTypeId": NOTE_TO_PARTNER_ASSOCIATION_TYPE_ID,
            }],
        }],
    }
    headers = {"Authorization": f"Bearer {hubspot_token}"}
    response = requests.post(NOTES_URL, headers=headers, json=body, timeout=REQUEST_TIMEOUT_SECONDS)
    if response.status_code == 429:  # só aqui é certo que a nota não foi criada; repetir em outro erro pode duplicar
        time.sleep(RETRY_WAIT_SECONDS)
        response = requests.post(NOTES_URL, headers=headers, json=body, timeout=REQUEST_TIMEOUT_SECONDS)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return response.json()["id"]


def main(event):
    has_error = False
    try:
        input_fields = (event or {}).get("inputFields") or {}
        disqualified_partner_id = str(input_fields.get("unqualifiedId") or "").strip()
        new_partner_id = str(input_fields.get("hs_object_id") or "").strip()
        if not disqualified_partner_id or not new_partner_id:
            raise ValueError("faltando unqualifiedId ou hs_object_id")
        if disqualified_partner_id == new_partner_id:
            raise ValueError(f"o parceiro novo ainda não está associado ao contato (recebido {new_partner_id})")

        note_text = (
            "Novo cadastro criado a partir de CPF/CNPJ já existente na base.<br>"
            f"Registro anterior encontrado com status desqualificado (ID: {disqualified_partner_id}).<br>"
            "Novo registro gerado automaticamente pelo workflow."
        )
        note_id = create_note(new_partner_id, note_text, os.environ["ACCESS_TOKEN_HUBSPOT"])
        reason = f"CREATED | nota {note_id} no parceiro {new_partner_id}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"houve_erro": has_error, "reason": reason}}
