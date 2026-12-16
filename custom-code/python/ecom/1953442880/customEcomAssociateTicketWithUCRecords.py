"""
Associa ao ticket as empresas e os negócios das Unidades Consumidoras (UCs) já associadas a ele.
Cliente: ecom | Workflow de ticket 1953442880, action 3 | Secret: ACCESS_TOKEN_HUBSPOT
Entrada: nenhuma, usa o ticket inscrito no workflow.
Saídas: quantidade_ucs, quantidade_empresas_encontradas, quantidade_empresas_associadas, quantidade_deals_encontrados,
  quantidade_deals_associados (números; "associadas" conta só as novas), houve_erro (booleano: o processo não terminou)
  e reason (texto), que começa com ASSOCIATED, NO_CHANGES, NO_UC ou FAILED.
"""
import os
import time

import requests

ASSOCIATIONS_URL = "https://api.hubapi.com/crm/associations/2026-03"
UC_OBJECT = "2-28158895"
NO_ASSOCIATIONS = "crm.associations.NO_ASSOCIATIONS_FOUND"
BATCH_SIZE = 1000
TIME_BUDGET_SECONDS = 17  # a action é encerrada pelo HubSpot aos 20 segundos
REQUEST_TIMEOUT_SECONDS = 7
RETRY_WAIT_SECONDS = 1


def post_batch(path, inputs, hubspot_token, deadline):
    # Repetir é seguro: ler não altera nada, e associar de novo os mesmos registros não cria duplicidade.
    for is_last_attempt in (False, True):
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds < 1:
            raise TimeoutError("sem tempo para concluir dentro do limite da action")
        try:
            response = requests.post(
                f"{ASSOCIATIONS_URL}/{path}", json={"inputs": inputs},
                headers={"Authorization": f"Bearer {hubspot_token}"},
                timeout=min(REQUEST_TIMEOUT_SECONDS, remaining_seconds),
            )
            if is_last_attempt or (response.status_code != 429 and response.status_code < 500):
                break
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt:
                raise
        print("Chamada sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        raise RuntimeError(f"{path}: HTTP {response.status_code}: {response.text[:300]}")

    # O HubSpot responde com sucesso mesmo quando parte do lote falha. Registro sem associação não é falha.
    body = response.json()
    errors = [error for error in body.get("errors") or [] if error.get("subCategory") != NO_ASSOCIATIONS]
    if errors:
        raise RuntimeError(f"{path}: {len(errors)} falha(s) no lote, a primeira: {errors[0].get('message')}")
    return body.get("results") or []


def list_associated_ids(from_object, to_object, from_ids, hubspot_token, deadline):
    associated_ids = {}  # dicionário no lugar de set para manter a ordem
    pending_inputs = [{"id": from_id} for from_id in from_ids]
    while pending_inputs:
        batch, pending_inputs = pending_inputs[:BATCH_SIZE], pending_inputs[BATCH_SIZE:]
        for result in post_batch(f"{from_object}/{to_object}/batch/read", batch, hubspot_token, deadline):
            for association in result.get("to") or []:
                associated_ids[str(association["toObjectId"])] = True
            next_page = ((result.get("paging") or {}).get("next") or {}).get("after")
            if next_page:
                pending_inputs.append({"id": str(result["from"]["id"]), "after": str(next_page)})
    return list(associated_ids)


def associate_with_ticket(ticket_id, to_object, to_ids, hubspot_token, deadline):
    for start in range(0, len(to_ids), BATCH_SIZE):
        inputs = [{"from": {"id": ticket_id}, "to": {"id": to_id}} for to_id in to_ids[start:start + BATCH_SIZE]]
        post_batch(f"tickets/{to_object}/batch/associate/default", inputs, hubspot_token, deadline)


def main(event):
    deadline = time.monotonic() + TIME_BUDGET_SECONDS
    # Preenchido a cada etapa, para as saídas contarem o que foi feito mesmo quando a etapa seguinte falha.
    counts = {
        "quantidade_ucs": 0,
        "quantidade_empresas_encontradas": 0,
        "quantidade_empresas_associadas": 0,
        "quantidade_deals_encontrados": 0,
        "quantidade_deals_associados": 0,
    }
    has_error = False
    try:
        ticket_id = str(event["object"]["objectId"])
        hubspot_token = os.environ["ACCESS_TOKEN_HUBSPOT"]

        uc_ids = list_associated_ids("tickets", UC_OBJECT, [ticket_id], hubspot_token, deadline)
        counts["quantidade_ucs"] = len(uc_ids)
        if uc_ids:
            for to_object, found_output, associated_output in (
                ("companies", "quantidade_empresas_encontradas", "quantidade_empresas_associadas"),
                ("deals", "quantidade_deals_encontrados", "quantidade_deals_associados"),
            ):
                found_ids = list_associated_ids(UC_OBJECT, to_object, uc_ids, hubspot_token, deadline)
                counts[found_output] = len(found_ids)
                current_ids = set(list_associated_ids("tickets", to_object, [ticket_id], hubspot_token, deadline))
                new_ids = [found_id for found_id in found_ids if found_id not in current_ids]
                associate_with_ticket(ticket_id, to_object, new_ids, hubspot_token, deadline)
                counts[associated_output] = len(new_ids)

        new_companies = counts["quantidade_empresas_associadas"]
        new_deals = counts["quantidade_deals_associados"]
        if not uc_ids:
            reason = f"NO_UC | ticket {ticket_id} sem UC associada"
        elif not new_companies and not new_deals:
            reason = f"NO_CHANGES | ticket {ticket_id}, nada novo para associar"
        else:
            reason = f"ASSOCIATED | ticket {ticket_id}, {new_companies} empresa(s) e {new_deals} negócio(s)"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {**counts, "houve_erro": has_error, "reason": reason}}
