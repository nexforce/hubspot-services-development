"""
Script: adiciona ao contrato da ZapSign os decisores que não entraram na criação do documento.
Cliente: ecom | Integração: ZapSign | Workflow: 1949841216 (lista de workflows em ../sumario.md). Action 5.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de negócio (deal). Roda depois
de customEcomCreateZapSignContract.py (action 4), que gera as entradas abaixo.
Fluxo: confere todos os signatários antes de enviar qualquer um, lê o documento na ZapSign para saber quem
já assina e adiciona, um por vez, só quem ainda não está no documento.
Entradas (input fields):
- tokenDoc (texto, saída da action 4): token do documento na ZapSign. Obrigatório.
- remainingSignatories (texto, saída da action 4): lista JSON de {email, firstName, lastName, ...}. Vazio
  ou "[]" significa que não há ninguém a adicionar.
Saídas (sempre devolvidas; cadastre na action com estes tipos). success e message são os mesmos do Node:
- success (booleano): true quando todos os signatários estão no documento.
- message (texto): resumo do resultado, ou o motivo da falha.
- houve_erro (booleano): true quando falta entrada, um signatário está incompleto ou alguma etapa falhou.
  Usado na ramificação que notifica o responsável.
- mensagem_erro (texto): o negócio, a etapa que falhou e o motivo. Vazio sem erro.
- erro_de_dados (booleano): true quando o erro é algo que o vendedor corrige: aqui, só um signatário sem
  e-mail ou sem nome no contato. Qualquer outro erro (tokenDoc faltando, lista ilegível, secret faltando,
  erro da ZapSign, falha não prevista) é técnico: false, e o workflow avisa o TI. Técnico é o padrão: só vira
  erro de dados o que o código levanta como DataError. Nos dois casos o contrato já existe na ZapSign, então
  o workflow não deve voltar o negócio de etapa.
Secret usada: ZAPSIGN_TOKEN.
Convertido do custom code Node do portal. Mudanças:
- antes de adicionar, o script lê os signatários do documento e pula quem já está nele (pelo e-mail).
  Rodar a action de novo depois de uma falha no meio não duplica mais quem já tinha entrado;
- todos os signatários são conferidos antes do primeiro envio: um sem e-mail ou sem nome para a action sem
  adicionar ninguém. O Node enviava "undefined undefined" como nome;
- remainingSignatories vazio ou inválido não quebra mais a action: vazio vale como lista vazia, e JSON
  inválido vira erro informado;
- o log não imprime mais e-mails, nomes nem as respostas da ZapSign, só a posição de cada signatário na
  lista, contagens e o token do documento;
- além de success e message, a action informa o erro em houve_erro e mensagem_erro, como nos outros
  workflows da ecom.
Novas tentativas: a leitura do documento tenta de novo em 429, 5XX e falha de rede. Adicionar signatário
não é seguro de repetir na mesma execução, então só é repetido quando a ZapSign com certeza não processou o
pedido (429 ou conexão que não abriu). Depois de um 5XX ou de um timeout de leitura, a action para; rodar
de novo é seguro, porque quem já entrou é pulado. Tudo cabe num orçamento de 18 segundos, abaixo do limite
de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL chamada.
"""
import json
import os
import time

import requests

ZAPSIGN_DOCS_URL = "https://api.zapsign.com.br/api/v1/docs"
READ_DOCUMENT_OPERATION = "ZapSign leitura do documento"
ADD_SIGNER_OPERATION = "ZapSign inclusão de signatário"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 7
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 1
# Pedido recusado sem ser processado: repetir não duplica o signatário.
NOT_PROCESSED_STATUS_CODES = {429}
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
MAX_ERROR_MESSAGE_LENGTH = 1000
MAX_ZAPSIGN_ERROR_BODY_LENGTH = 300


def log(function_name, message):
    print(f"[{function_name}] {message}")


def elapsed_since(start_time):
    return f"{time.monotonic() - start_time:.2f}s"


def describe_no_retry_reason(status_code):
    if status_code in (400, 422):
        return "erro nos dados enviados"
    if status_code in (401, 403):
        return "acesso negado"
    if status_code == 404:
        return "documento não encontrado"
    if 400 <= status_code < 500:
        return "pedido recusado"
    return "o pedido pode ter sido processado"


class DataError(ValueError):
    # Erro que o vendedor corrige no negócio. Só as checagens de regra de negócio levantam este tipo;
    # qualquer outra exceção é tratada como erro técnico.
    pass


class RequestMayHaveBeenProcessedError(Exception):
    # Falha depois de o pedido chegar à ZapSign: repetir na mesma execução poderia duplicar o signatário.
    pass


def send_request(operation, method, url, headers, deadline, json_body=None, retry_status_codes=TRANSIENT_STATUS_CODES, retry_after_read_failure=True):
    # Só repete quando é seguro: status em retry_status_codes, conexão que não abriu e, se
    # retry_after_read_failure, falta de resposta. O log só cita tentativas quando há uma nova.
    function_name = "send_request"
    start_time = time.monotonic()
    log(function_name, f"início: {operation}")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        has_next_attempt = attempt < MAX_ATTEMPTS
        next_attempt_note = f"nova tentativa em {RETRY_WAIT_SECONDS}s (tentativa {attempt + 1} de {MAX_ATTEMPTS})"
        attempt_read_timeout = min(READ_TIMEOUT_SECONDS, deadline - time.monotonic() - CONNECT_TIMEOUT_SECONDS)
        if attempt_read_timeout < 1:
            log(function_name, f"fim com erro: sem tempo para {operation} dentro do limite da action, {elapsed_since(start_time)}")
            raise TimeoutError(f"Sem tempo para {operation} dentro do limite da action.")

        try:
            response = requests.request(
                method,
                url,
                headers=headers,
                json=json_body,
                timeout=(CONNECT_TIMEOUT_SECONDS, attempt_read_timeout),
            )
        except requests.ConnectTimeout as error:
            # A conexão nem abriu, então o pedido não chegou à ZapSign: repetir é seguro.
            if not has_next_attempt:
                log(function_name, f"fim com erro: {operation} sem conexão ({type(error).__name__}) após {attempt} tentativas, {elapsed_since(start_time)}")
                raise
            log(function_name, f"{operation}: conexão não abriu ({type(error).__name__}), {next_attempt_note}")
        except (requests.ConnectionError, requests.Timeout) as error:
            if not retry_after_read_failure:
                log(function_name, f"fim com erro: {operation} sem resposta ({type(error).__name__}, o pedido pode ter sido processado, sem nova tentativa), {elapsed_since(start_time)}")
                raise RequestMayHaveBeenProcessedError(f"sem resposta da ZapSign ({type(error).__name__})") from error
            if not has_next_attempt:
                log(function_name, f"fim com erro: {operation} sem resposta ({type(error).__name__}) após {attempt} tentativas, {elapsed_since(start_time)}")
                raise
            log(function_name, f"{operation}: sem resposta ({type(error).__name__}), {next_attempt_note}")
        else:
            status_code = response.status_code
            if response.ok:
                log(function_name, f"fim: {operation} respondeu {status_code}, {elapsed_since(start_time)}")
                return response
            if status_code in retry_status_codes and has_next_attempt:
                log(function_name, f"{operation}: resposta {status_code}, {next_attempt_note}")
            else:
                if status_code in retry_status_codes:
                    reason = f"após {attempt} tentativas"
                else:
                    reason = f"{describe_no_retry_reason(status_code)}, sem nova tentativa"
                log(function_name, f"fim com erro: {operation} respondeu {status_code} ({reason}), {elapsed_since(start_time)}")
                if status_code >= 500 and not retry_after_read_failure:
                    raise RequestMayHaveBeenProcessedError(f"HTTP {status_code}: {describe_zapsign_body(response)}")
                response.raise_for_status()
        time.sleep(RETRY_WAIT_SECONDS)


def describe_zapsign_body(response):
    # Vai só para a mensagem_erro, nunca para o log: a ZapSign pode repetir dados do signatário no erro.
    try:
        body = response.json()
    except ValueError:
        return describe_no_retry_reason(response.status_code)
    if not body:
        return describe_no_retry_reason(response.status_code)
    if isinstance(body, dict) and body.get("detail"):
        body_text = str(body["detail"])
    else:
        body_text = json.dumps(body, ensure_ascii=False)
    return body_text[:MAX_ZAPSIGN_ERROR_BODY_LENGTH]


def describe_error(error):
    # Resumo do erro para a mensagem_erro, sem URL nem token.
    if isinstance(error, RequestMayHaveBeenProcessedError):
        return f"{error}. Rodar a action de novo é seguro: quem já está no documento é pulado."
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"HTTP {error.response.status_code}: {describe_zapsign_body(error.response)}"
    if isinstance(error, (ValueError, TimeoutError)):
        return str(error)
    # Só o tipo: a mensagem das exceções de rede do requests traz o endereço chamado.
    return type(error).__name__


def zapsign_headers(zapsign_token):
    return {"Authorization": f"Bearer {zapsign_token}"}


def normalize_email(email):
    return str(email or "").strip().lower()


def full_name(signer):
    name_parts = [str(signer.get(part) or "").strip() for part in ("firstName", "lastName")]
    return " ".join(part for part in name_parts if part)


def parse_signatories(raw_value):
    raw_value = str(raw_value or "").strip()
    if not raw_value:
        return []
    try:
        signatories = json.loads(raw_value)
    except ValueError:
        raise ValueError("input field remainingSignatories não é um JSON válido")
    if not isinstance(signatories, list) or not all(isinstance(signer, dict) for signer in signatories):
        raise ValueError("input field remainingSignatories não é uma lista de signatários")
    return signatories


def validate_signatories(signatories):
    # Confere todos antes do primeiro envio, para não deixar o documento com parte dos signatários.
    problems = []
    for position, signer in enumerate(signatories, start=1):
        missing_fields = []
        if not normalize_email(signer.get("email")):
            missing_fields.append("e-mail")
        if not full_name(signer):
            missing_fields.append("nome")
        if missing_fields:
            problems.append(f"decisor {position + 1} da lista de contatos sem {' e '.join(missing_fields)}")
    if problems:
        raise DataError(f"{'; '.join(problems)}. Nenhum signatário foi adicionado")


def get_document_signer_emails(document_token, zapsign_token, deadline):
    function_name = "get_document_signer_emails"
    start_time = time.monotonic()
    log(function_name, f"início: documento {document_token}")
    response = send_request(
        READ_DOCUMENT_OPERATION,
        "GET",
        f"{ZAPSIGN_DOCS_URL}/{document_token}/",
        headers=zapsign_headers(zapsign_token),
        deadline=deadline,
    )
    response_body = response.json()
    document_signers = response_body.get("signers") if isinstance(response_body, dict) else None
    if not isinstance(document_signers, list):
        raise ValueError("a ZapSign devolveu o documento sem a lista de signatários")
    signer_emails = {normalize_email(signer.get("email")) for signer in document_signers if isinstance(signer, dict)}
    signer_emails.discard("")
    log(function_name, f"fim: documento com {len(document_signers)} signatários, {elapsed_since(start_time)}")
    return signer_emails


def add_signer(document_token, signer, position, zapsign_token, deadline):
    function_name = "add_signer"
    start_time = time.monotonic()
    log(function_name, f"início: signatário {position}")
    response = send_request(
        ADD_SIGNER_OPERATION,
        "POST",
        f"{ZAPSIGN_DOCS_URL}/{document_token}/add-signer/",
        headers=zapsign_headers(zapsign_token),
        deadline=deadline,
        json_body={
            "email": str(signer.get("email")).strip(),
            "name": full_name(signer),
            "send_automatic_email": True,
        },
        retry_status_codes=NOT_PROCESSED_STATUS_CODES,
        retry_after_read_failure=False,
    )
    try:
        signer_token = str((response.json() or {}).get("token") or "")
    except (ValueError, AttributeError):
        signer_token = ""
    log(function_name, f"fim: signatário {position} adicionado (token {signer_token or 'não informado'}), {elapsed_since(start_time)}")


def build_output(deal_id, message, error_message, is_data_error=False):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro, mensagem_erro e erro_de_dados, para a ramificação do
    # workflow decidir quem avisar (vendedor ou TI), em vez de interromper a automação.
    if error_message:
        error_message = f"Negócio {deal_id or '?'}: {error_message}"
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "success": not error_message,
            "message": (error_message or message)[:MAX_ERROR_MESSAGE_LENGTH],
            "houve_erro": bool(error_message),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
            "erro_de_dados": bool(error_message) and is_data_error,
        }
    }


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    log(function_name, "início")

    current_step = "validação das entradas"
    deal_id = ""
    added_count = 0
    skipped_count = 0
    try:
        event = event or {}
        input_fields = event.get("inputFields") or {}
        deal_id = str((event.get("object") or {}).get("objectId") or "").strip()
        # Mesma limpeza do Node: o token às vezes chega entre aspas.
        document_token = str(input_fields.get("tokenDoc") or "").strip().replace('"', "")
        zapsign_token = os.getenv("ZAPSIGN_TOKEN")
        missing_inputs = [] if document_token else ["input field tokenDoc"]
        if not zapsign_token:
            missing_inputs.append("secret ZAPSIGN_TOKEN")
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")
        signatories = parse_signatories(input_fields.get("remainingSignatories"))
        validate_signatories(signatories)
        log(function_name, f"negócio {deal_id or '?'}, documento {document_token}, {len(signatories)} signatários a adicionar")
        if not signatories:
            log(function_name, f"fim: nenhum signatário a adicionar, {elapsed_since(start_time)}")
            return build_output(deal_id, "Nenhum signatário a adicionar.", "")

        current_step = READ_DOCUMENT_OPERATION
        document_signer_emails = get_document_signer_emails(document_token, zapsign_token, deadline)

        for position, signer in enumerate(signatories, start=1):
            current_step = f"{ADD_SIGNER_OPERATION} {position} de {len(signatories)}"
            signer_email = normalize_email(signer.get("email"))
            if signer_email in document_signer_emails:
                log(function_name, f"signatário {position} já está no documento, pulado")
                skipped_count += 1
                continue
            add_signer(document_token, signer, position, zapsign_token, deadline)
            document_signer_emails.add(signer_email)
            added_count += 1
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, a automação segue e o erro é notificado.
        # O tipo do erro decide quem é avisado: DataError vai para o vendedor, todo o resto para o TI.
        is_data_error = isinstance(error, DataError)
        error_kind = "erro de dados" if is_data_error else "erro técnico"
        progress_note = f" ({added_count} adicionados antes da falha)" if added_count else ""
        error_message = f"{current_step}: {describe_error(error)}{progress_note}"
        log(function_name, f"fim com {error_kind} em {current_step}: {type(error).__name__}{progress_note}, {elapsed_since(start_time)}")
        return build_output(deal_id, "", error_message, is_data_error)

    message = f"Signatários adicionados com sucesso: {added_count} adicionados, {skipped_count} já estavam no documento."
    log(function_name, f"fim: {added_count} adicionados, {skipped_count} pulados, {elapsed_since(start_time)}")
    return build_output(deal_id, message, "")
