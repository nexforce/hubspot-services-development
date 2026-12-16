"""
Busca o lead associado ao contato, para a reunião do contato ser associada a ele nas próximas actions.
Cliente: ecom | Workflow de contato 1953557518, action 9 | Secret: MEETING_ASSOCIATION_TOKEN
Entrada: nenhuma, usa o contato inscrito no workflow.
Saídas: leadId (número, ausente sem lead), houve_erro (booleano: não há lead para seguir) e reason (texto), que começa
  com FOUND, NOT_FOUND ou FAILED. Com mais de um lead, usa o primeiro que o HubSpot devolve.
"""
import os
import time

import requests

CONTACTS_URL = "https://api.hubapi.com/crm/v4/objects/contacts"
LEAD_OBJECT_TYPE_ID = "2-20848482"
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 2


def list_lead_ids(contact_id, hubspot_token):
    url = f"{CONTACTS_URL}/{contact_id}/associations/{LEAD_OBJECT_TYPE_ID}"
    headers = {"Authorization": f"Bearer {hubspot_token}"}
    for is_last_attempt in (False, True):
        try:
            response = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
            if is_last_attempt or (response.status_code != 429 and response.status_code < 500):
                break
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt:
                raise
        print("Busca sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return [association["toObjectId"] for association in response.json().get("results") or []]


def main(event):
    lead_ids = []
    has_error = False
    try:
        contact_id = event["object"]["objectId"]
        lead_ids = list_lead_ids(contact_id, os.environ["MEETING_ASSOCIATION_TOKEN"])
        if lead_ids:
            reason = f"FOUND | lead {lead_ids[0]}, o contato {contact_id} tem {len(lead_ids)}"
        else:
            has_error = True
            reason = f"NOT_FOUND | contato {contact_id} sem lead associado"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    output_fields = {"houve_erro": has_error, "reason": reason}
    if lead_ids:
        output_fields["leadId"] = int(lead_ids[0])
    return {"outputFields": output_fields}
