"""
Baixa o 3º arquivo assinado (PDF) do link da ZapSign e salva na biblioteca de arquivos do HubSpot.
Cliente: ecom | Workflow de negócio 1954926920, action 11 | Secret: PARCEIRO_TOKEN (precisa do escopo files)
Entrada: signedfileurl3 (evento do webhook, vazio quando o documento tem menos de 3 arquivos).
Saída: fileIdV3 (texto). Sem link ou em erro o código falha de propósito: o branch seguinte olha o estado da execução
  e pula direto para a action que junta os arquivos, sem e-mail ao time.
"""
import json
import os
import time

import requests

FILE_NUMBER = 3
FILES_URL = "https://api.hubapi.com/files/v3/files"
SIGNED_FILES_FOLDER_ID = "185232402290"
DOWNLOAD_TIMEOUT_SECONDS = (3, 8)
UPLOAD_TIMEOUT_SECONDS = (3, 8)
RETRY_WAIT_SECONDS = 1


def download_signed_file(signed_file_url):
    # O link carrega uma assinatura de acesso: nenhum erro daqui pode repetir a URL ou o corpo da resposta.
    try:
        response = requests.get(signed_file_url, timeout=DOWNLOAD_TIMEOUT_SECONDS)
        if response.status_code == 429 or response.status_code >= 500:
            time.sleep(RETRY_WAIT_SECONDS)
            response = requests.get(signed_file_url, timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except requests.RequestException as error:
        raise RuntimeError(f"download do arquivo {FILE_NUMBER}: {type(error).__name__}") from None
    if not response.ok:
        raise RuntimeError(f"download do arquivo {FILE_NUMBER}: HTTP {response.status_code}")
    if b"%PDF" not in response.content[:1024]:
        raise ValueError(f"download do arquivo {FILE_NUMBER}: o conteúdo recebido não é um PDF")
    return response.content


def upload_signed_file(file_name, pdf_content):
    def send():
        return requests.post(
            FILES_URL,
            headers={"Authorization": f"Bearer {os.environ['PARCEIRO_TOKEN']}"},
            files={"file": (file_name, pdf_content, "application/pdf")},
            data={"folderId": SIGNED_FILES_FOLDER_ID, "options": json.dumps({"access": "PUBLIC_NOT_INDEXABLE"})},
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
    signed_file_url = str((event.get("inputFields") or {}).get(f"signedfileurl{FILE_NUMBER}") or "").strip()
    if not signed_file_url:
        raise ValueError(f"o evento do webhook veio sem signedfileurl{FILE_NUMBER}")

    deal_id = event["object"]["objectId"]
    pdf_content = download_signed_file(signed_file_url)
    file_id = upload_signed_file(f"{deal_id}-signed.pdf", pdf_content)
    print(f"Arquivo {FILE_NUMBER} do negócio {deal_id} salvo no HubSpot: {file_id}")
    return {"outputFields": {f"fileIdV{FILE_NUMBER}": file_id}}
