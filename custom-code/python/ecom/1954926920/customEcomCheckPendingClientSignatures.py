"""
Consulta o documento na ZapSign e diz se algum signatário do cliente (e-mail fora de @ecomenergia.com.br) ainda não assinou.
Cliente: ecom | Workflow de negócio 1954926920, action 2 | Secret: ZAPSIGN_TOKEN
Entrada: token (token do documento na ZapSign, vindo do webhook).
Saída: all_signed (booleano, nome herdado e invertido): true = ainda falta assinatura do cliente, o negócio fica onde
  está; false = o cliente já assinou tudo, o branch move a etapa. Em erro o código falha de propósito, para cair no
  branch "Failed" (e-mail ao time) e nunca devolver false por engano.
"""
import os
import time

import requests

ZAPSIGN_DOCS_URL = "https://api.zapsign.com.br/api/v1/docs"
INTERNAL_EMAIL_DOMAIN = "@ecomenergia.com.br"
TIMEOUT_SECONDS = (3, 8)
RETRY_WAIT_SECONDS = 1


def get_document_signers(document_token):
    url = f"{ZAPSIGN_DOCS_URL}/{document_token}/"
    headers = {"Authorization": f"Bearer {os.environ['ZAPSIGN_TOKEN']}"}
    # Leitura: repetir uma vez em 429, 5XX ou falha de rede é seguro.
    for is_last_attempt in (False, True):
        try:
            response = requests.get(url, headers=headers, timeout=TIMEOUT_SECONDS)
            if response.ok:
                return response.json().get("signers") or []
            failure = f"ZapSign HTTP {response.status_code}"
            can_retry = response.status_code == 429 or response.status_code >= 500
        except (requests.ConnectionError, requests.Timeout) as error:
            failure = f"ZapSign {type(error).__name__}"
            can_retry = True
        if is_last_attempt or not can_retry:
            raise RuntimeError(failure)
        print(f"{failure}, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)


def main(event):
    document_token = str((event.get("inputFields") or {}).get("token") or "").strip()
    if not document_token:
        raise ValueError("Entrada token vazia: o webhook não trouxe o documento da ZapSign")

    signers = get_document_signers(document_token)
    client_signers = [
        signer for signer in signers
        if not str(signer.get("email") or "").strip().lower().endswith(INTERNAL_EMAIL_DOMAIN)
    ]
    # Sem signatário do cliente, sai false e a etapa muda, como no original.
    pending_count = sum(1 for signer in client_signers if signer.get("status") != "signed")
    print(f"Cliente: {len(client_signers) - pending_count} de {len(client_signers)} assinaturas feitas")
    return {"outputFields": {"all_signed": pending_count > 0}}
