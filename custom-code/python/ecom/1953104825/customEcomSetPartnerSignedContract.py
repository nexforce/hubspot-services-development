"""
Grava no parceiro, no campo Contrato assinado, o arquivo salvo pela action anterior.
Cliente: ecom | Workflow de parceiro 1953104825, action 16 | Secret: PARCEIRO_TOKEN
Entrada: fileId (saída da action 14).
Saídas: houve_erro (booleano: o campo não foi preenchido) e reason (texto), que começa com UPDATED ou FAILED.
"""
import os
import time

import requests

PARTNERS_URL = "https://api.hubapi.com/crm/v3/objects/2-28091991"
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 2


def set_signed_contract(partner_id, file_id, hubspot_token):
    def send():
        return requests.patch(
            f"{PARTNERS_URL}/{partner_id}",
            headers={"Authorization": f"Bearer {hubspot_token}"},
            json={"properties": {"contrato_assinado": file_id}},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    response = send()
    if response.status_code == 429 or response.status_code >= 500:
        time.sleep(RETRY_WAIT_SECONDS)
        response = send()
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")


def main(event):
    has_error = False
    try:
        file_id = str((event.get("inputFields") or {}).get("fileId") or "").strip()
        if not file_id:
            raise ValueError("faltando fileId")

        partner_id = event["object"]["objectId"]
        set_signed_contract(partner_id, file_id, os.environ["PARCEIRO_TOKEN"])
        reason = f"UPDATED | arquivo {file_id} no parceiro {partner_id}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"houve_erro": has_error, "reason": reason}}
