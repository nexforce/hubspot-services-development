"""
Confere se a fatura da Unidade Consumidora é PDF ou imagem, pela extensão do arquivo no File Manager do HubSpot.
Cliente: ecom | Workflow de UC 1954203411, action 1 | Secret: UC_CONSULTA_FILE
Entrada: fatura (id do arquivo da fatura no File Manager).
Saídas: isValidExtension (booleano, lido pelo branch logo depois), houve_erro (booleano: o HubSpot não respondeu)
  e reason (texto), que começa com VALID, INVALID ou FAILED. Em erro, isValidExtension sai false, como no Node.
"""
import os
import time

import requests

FILES_URL = "https://api.hubapi.com/files/v3/files"
VALID_EXTENSIONS = {"jpg", "jpeg", "png", "gif", "bmp", "svg", "webp", "pdf"}
TIMEOUT_SECONDS = (3, 6)
RETRY_WAIT_SECONDS = 1


def get_file_extension(file_id):
    url = f"{FILES_URL}/{file_id}/signed-url"
    headers = {"Authorization": f"Bearer {os.environ['UC_CONSULTA_FILE']}"}
    # Leitura: repetir uma vez em 429, 5XX ou falha de rede é seguro.
    for is_last_attempt in (False, True):
        try:
            response = requests.get(url, headers=headers, timeout=TIMEOUT_SECONDS)
            if response.ok:
                return str(response.json().get("extension") or "").strip().lower()
            failure = f"HubSpot HTTP {response.status_code}"
            can_retry = response.status_code == 429 or response.status_code >= 500
        except (requests.ConnectionError, requests.Timeout) as error:
            failure = f"HubSpot {type(error).__name__}"
            can_retry = True
        if is_last_attempt or not can_retry:
            raise RuntimeError(failure)
        print(f"{failure}, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)


def main(event):
    is_valid_extension = False
    has_error = False
    file_id = str((event.get("inputFields") or {}).get("fatura") or "").strip()
    try:
        if not file_id:
            reason = "INVALID | UC sem fatura"
        elif ";" in file_id:
            reason = "INVALID | mais de um arquivo no campo fatura"
        else:
            extension = get_file_extension(file_id)
            is_valid_extension = extension in VALID_EXTENSIONS
            status = "VALID" if is_valid_extension else "INVALID"
            reason = f"{status} | arquivo {file_id}, extensão {extension or 'não informada'}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"isValidExtension": is_valid_extension, "houve_erro": has_error, "reason": reason}}
