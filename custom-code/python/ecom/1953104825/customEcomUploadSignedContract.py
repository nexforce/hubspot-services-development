"""
Baixa o contrato assinado (PDF) do link da ZapSign e salva na biblioteca de arquivos do HubSpot.
Cliente: ecom | Workflow de parceiro 1953104825, action 14 | Secret: PARCEIRO_TOKEN (precisa do escopo files)
Entrada: signedfileurl (evento do webhook).
Saídas: fileId (texto), houve_erro (booleano: o contrato não foi salvo) e reason (texto), que começa com UPLOADED ou FAILED.
"""
import json
import os
import time

import requests

FILES_URL = "https://api.hubapi.com/files/v3/files"
CONTRACTS_FOLDER_ID = "185232400816"
DOWNLOAD_TIMEOUT_SECONDS = 4
UPLOAD_TIMEOUT_SECONDS = 8
RETRY_WAIT_SECONDS = 1


def download_contract(signed_file_url):
    # O link carrega uma assinatura de acesso: nenhum erro daqui pode repetir a URL ou o corpo da resposta.
    try:
        response = requests.get(signed_file_url, timeout=DOWNLOAD_TIMEOUT_SECONDS)
        if response.status_code == 429 or response.status_code >= 500:
            time.sleep(RETRY_WAIT_SECONDS)
            response = requests.get(signed_file_url, timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except requests.RequestException as error:
        raise RuntimeError(f"download do contrato: {type(error).__name__}") from None
    if not response.ok:
        raise RuntimeError(f"download do contrato: HTTP {response.status_code}")
    if b"%PDF" not in response.content[:1024]:
        raise ValueError("download do contrato: o arquivo recebido não é um PDF")
    return response.content


def upload_contract(file_name, pdf_content, hubspot_token):
    def send():
        return requests.post(
            FILES_URL,
            headers={"Authorization": f"Bearer {hubspot_token}"},
            files={"file": (file_name, pdf_content, "application/pdf")},
            data={"folderId": CONTRACTS_FOLDER_ID, "options": json.dumps({"access": "PUBLIC_NOT_INDEXABLE"})},
            timeout=UPLOAD_TIMEOUT_SECONDS,
        )

    response = send()
    if response.status_code == 429:  # só aqui é certo que o arquivo não foi salvo; repetir em outro erro pode duplicar
        time.sleep(RETRY_WAIT_SECONDS)
        response = send()
    if not response.ok:
        raise RuntimeError(f"upload no HubSpot: HTTP {response.status_code}: {response.text[:300]}")
    return str(response.json()["id"])


def main(event):
    file_id = ""
    has_error = False
    try:
        signed_file_url = str((event.get("inputFields") or {}).get("signedfileurl") or "").strip()
        if not signed_file_url:
            raise ValueError("o evento do webhook veio sem signedfileurl")

        partner_id = event["object"]["objectId"]
        pdf_content = download_contract(signed_file_url)
        file_id = upload_contract(f"{partner_id}-signed.pdf", pdf_content, os.environ["PARCEIRO_TOKEN"])
        reason = f"UPLOADED | arquivo {file_id} do parceiro {partner_id}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"fileId": file_id, "houve_erro": has_error, "reason": reason}}
