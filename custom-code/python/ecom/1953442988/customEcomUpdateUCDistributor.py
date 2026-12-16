"""
Grava na Unidade Consumidora (UC) inscrita a distribuidora, o código da concessionária e o ID da distribuidora na Thunders.
Cliente: ecom | Workflow de UC 1953442988, action 3 | Secret: UNIDADE_CONSUMIDORA_TOKEN
Entradas: distributorName (obrigatória), codCce e thundersId, vindas da action que busca a distribuidora pelo CNPJ.
  codCce ou thundersId vazio limpa a propriedade, para a UC não ficar com o dado da distribuidora anterior.
Saídas: houve_erro (booleano: a UC não foi atualizada) e reason (texto), que começa com UPDATED ou FAILED.
"""
import os
import time

import requests

UC_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
REQUEST_TIMEOUT_SECONDS = 8  # duas tentativas cabem no limite de 20 segundos da action
RETRY_WAIT_SECONDS = 1


def update_uc(uc_id, properties, hubspot_token):
    # Repetir é seguro: grava os mesmos valores.
    for is_last_attempt in (False, True):
        try:
            response = requests.patch(
                f"{UC_URL}/{uc_id}", json={"properties": properties},
                headers={"Authorization": f"Bearer {hubspot_token}"},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            if is_last_attempt or (response.status_code != 429 and response.status_code < 500):
                break
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt:
                raise
        print("Chamada sem sucesso, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")


def main(event):
    has_error = False
    try:
        uc_id = str(event["object"]["objectId"])
        input_fields = event.get("inputFields") or {}
        distributor_name = str(input_fields.get("distributorName") or "").strip()
        if not distributor_name:
            raise ValueError("input field distributorName vazio")

        properties = {
            "distribuidora_da_unidade": distributor_name,
            "codigo_da_concessionaria": str(input_fields.get("codCce") or "").strip(),
            "thunders_id_da_distribuidora": str(input_fields.get("thundersId") or "").strip(),
        }
        update_uc(uc_id, properties, os.environ["UNIDADE_CONSUMIDORA_TOKEN"])
        reason = f"UPDATED | UC {uc_id}, {distributor_name}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"houve_erro": has_error, "reason": reason}}
