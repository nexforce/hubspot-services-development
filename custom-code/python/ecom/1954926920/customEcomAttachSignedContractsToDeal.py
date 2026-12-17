"""
Grava no negócio, na propriedade contrato (Contrato Assinado), os arquivos assinados salvos pelas actions anteriores.
Cliente: ecom | Workflow de negócio 1954926920, action 7 | Secret: JORNADA_ONLINE_TOKEN
Entradas: fileIdV1 a fileIdV6 (ids dos arquivos no File Manager; vazios quando o documento tem menos arquivos).
Saída: dealId (número). Sem arquivo ou em erro o código falha de propósito: o branch seguinte olha o estado da
  execução e manda o e-mail ao time, em vez de marcar o contrato como assinado sem arquivo.
"""
import os
import time

import requests

DEALS_URL = "https://api.hubapi.com/crm/v3/objects/deals"
FILE_INPUT_NAMES = ["fileIdV1", "fileIdV2", "fileIdV3", "fileIdV4", "fileIdV5", "fileIdV6"]
TIMEOUT_SECONDS = (3, 8)
RETRY_WAIT_SECONDS = 1


def update_deal_contract(deal_id, contract_file_ids):
    url = f"{DEALS_URL}/{deal_id}"
    headers = {"Authorization": f"Bearer {os.environ['JORNADA_ONLINE_TOKEN']}"}
    body = {"properties": {"contrato": ";".join(contract_file_ids)}}
    # Gravar o mesmo valor de novo não muda nada: repetir uma vez em 429, 5XX ou falha de rede é seguro.
    for is_last_attempt in (False, True):
        try:
            response = requests.patch(url, headers=headers, json=body, timeout=TIMEOUT_SECONDS)
            if response.ok:
                return
            failure = f"HubSpot HTTP {response.status_code}: {response.text[:300]}"
            can_retry = response.status_code == 429 or response.status_code >= 500
        except (requests.ConnectionError, requests.Timeout) as error:
            failure = f"HubSpot {type(error).__name__}"
            can_retry = True
        if is_last_attempt or not can_retry:
            raise RuntimeError(failure)
        print(f"{failure}, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)


def main(event):
    input_fields = event.get("inputFields") or {}
    deal_id = event["object"]["objectId"]
    file_ids = [str(input_fields.get(name) or "").strip() for name in FILE_INPUT_NAMES]
    contract_file_ids = [file_id for file_id in file_ids if file_id]
    if not contract_file_ids:
        raise ValueError(f"nenhum arquivo assinado chegou para o negócio {deal_id}")

    update_deal_contract(deal_id, contract_file_ids)
    print(f"Negócio {deal_id}: {len(contract_file_ids)} arquivo(s) gravado(s) em contrato")
    return {"outputFields": {"dealId": int(deal_id)}}
