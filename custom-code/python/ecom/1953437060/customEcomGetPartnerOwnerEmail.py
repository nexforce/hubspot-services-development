"""
Busca o e-mail do proprietário do parceiro, usado como criador do contrato na ZapSign.
Cliente: ecom | Workflow de parceiro 1953437060, action 2 | Secret: PARCEIRO_TOKEN
Entrada: hubspot_owner_id.
Saídas: ownerEmail (texto), houve_erro (booleano: o e-mail não foi encontrado) e reason (texto), que começa com FOUND
ou FAILED.
"""
import os
import time

import requests

USERS_SEARCH_URL = "https://api.hubapi.com/crm/v3/objects/users/search"
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 2


def find_owner_email(owner_id, hubspot_token):
    def send():
        return requests.post(
            USERS_SEARCH_URL,
            headers={"Authorization": f"Bearer {hubspot_token}"},
            json={
                "filterGroups": [{"filters": [
                    {"propertyName": "hubspot_owner_id", "operator": "EQ", "value": owner_id},
                ]}],
                "properties": ["hs_email"],
                "limit": 1,
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    response = send()
    if response.status_code == 429 or response.status_code >= 500:
        time.sleep(RETRY_WAIT_SECONDS)
        response = send()
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")

    users = response.json()["results"]
    owner_email = users[0]["properties"].get("hs_email") if users else None
    if not owner_email:
        raise ValueError(f"nenhum usuário com e-mail para o proprietário {owner_id}")
    return owner_email


def main(event):
    owner_email = ""
    has_error = False
    try:
        owner_id = str((event.get("inputFields") or {}).get("hubspot_owner_id") or "").strip()
        if not owner_id:
            raise ValueError("o parceiro está sem proprietário")

        owner_email = find_owner_email(owner_id, os.environ["PARCEIRO_TOKEN"])
        reason = f"FOUND | proprietário {owner_id}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"ownerEmail": owner_email, "houve_erro": has_error, "reason": reason}}
