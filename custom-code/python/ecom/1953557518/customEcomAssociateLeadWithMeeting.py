"""
Associa ao lead a reunião do contato, encontrados pelas duas actions anteriores.
Cliente: ecom | Workflow de contato 1953557518, action 11 | Secret: MEETING_ASSOCIATION_TOKEN
Entradas: leadId (saída da action 9) e meetingId (saída da action 3).
Saídas: houve_erro (booleano: a associação não foi confirmada) e reason (texto), que começa com ASSOCIATED ou FAILED.
"""
import os
import time

import requests

LEADS_URL = "https://api.hubapi.com/crm/v4/objects/2-20848482"
LEAD_TO_MEETING_ASSOCIATION = [{"associationCategory": "USER_DEFINED", "associationTypeId": 5}]
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 2


def associate_lead_with_meeting(lead_id, meeting_id, hubspot_token):
    # Repetir é seguro: associar de novo os mesmos registros não cria duplicidade.
    url = f"{LEADS_URL}/{lead_id}/associations/meetings/{meeting_id}"
    headers = {"Authorization": f"Bearer {hubspot_token}"}
    for is_last_attempt in (False, True):
        try:
            response = requests.put(
                url, headers=headers, json=LEAD_TO_MEETING_ASSOCIATION, timeout=REQUEST_TIMEOUT_SECONDS
            )
            if is_last_attempt or (response.status_code != 429 and response.status_code < 500):
                break
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt:
                raise
        print("Associação sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")


def main(event):
    has_error = False
    try:
        input_fields = event.get("inputFields") or {}
        lead_id = str(input_fields.get("leadId") or "").strip()
        meeting_id = str(input_fields.get("meetingId") or "").strip()
        if not lead_id or not meeting_id:
            raise ValueError(f"faltando entrada: leadId '{lead_id}', meetingId '{meeting_id}'")

        associate_lead_with_meeting(lead_id, meeting_id, os.environ["MEETING_ASSOCIATION_TOKEN"])
        reason = f"ASSOCIATED | lead {lead_id}, reunião {meeting_id}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"houve_erro": has_error, "reason": reason}}
