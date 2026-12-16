"""
Script: cria na ZapSign o contrato do negócio a partir do modelo certo e devolve o token do documento e os
signatários que ainda faltam adicionar.
Cliente: ecom | Integração: ZapSign | Workflow: 1949841216 (lista de workflows em ../sumario.md). Action 4.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de negócio (deal). Roda depois
das actions 1 (customEcomGetLeadGdDiscount.py), 2 (customEcomGetUCInfoByDeal.py) e 3
(customEcomGetDecisorContactsByDeal.py), que geram as entradas abaixo.
Fluxo: monta as variáveis do modelo, confere se nenhuma está vazia, escolhe o modelo pelo instrumento
jurídico e pelo tipo de documento e cria o documento na ZapSign com o primeiro signatário. Os demais
decisores saem em remainingSignatories, para a action seguinte (customAddRemainingSignatories) adicionar.
Entradas (input fields):
- tipo_de_documento (texto): "CNPJ" ou "CPF". Obrigatório.
- decisorContacts (texto, saída da action 3): lista JSON dos decisores. Obrigatória quando CNPJ.
- unicPerson (texto, saída da action 3): lista JSON com a pessoa única. Obrigatória quando CPF.
- instrumento_juridico (texto): uma das associações ou "Consórcio Ecom" (veja INSTRUMENT_GROUPS).
- companyName, cnpj, street, neighborhood, zipCode, city, state, consumerUnitCode, totalConsumptionKwh
  (texto, saídas da action 2) e discount (texto, saída da action 1).
- send_automatic_whatsapp (booleano, opcional, padrão false).
- created_by (texto, opcional): e-mail do usuário da ZapSign que aparece como criador.
- reminder_every_n_days (número, opcional, padrão 2).
- date_limit_to_sign (data, opcional): em milissegundos, como o HubSpot entrega propriedades de data.
Saídas (sempre devolvidas; cadastre na action com estes tipos). Os nomes são os mesmos do Node, incluindo
remainingSignatoriesBollean, para não quebrar as ações seguintes:
- success (booleano): true quando o documento foi criado.
- missingVars (texto): as variáveis do modelo que ficaram vazias, separadas por vírgula. Vazio quando não
  falta nada.
- originalFile (texto): link do arquivo original do documento na ZapSign.
- tokenDoc (texto): token do documento na ZapSign.
- remainingSignatories (texto): lista JSON dos decisores depois do primeiro. "[]" quando não há.
- remainingSignatoriesBollean (booleano): true quando remainingSignatories tem alguém.
- houve_erro (booleano): true quando falta dado, a entrada é inválida ou alguma etapa falhou. Usado na
  ramificação que notifica o responsável.
- mensagem_erro (texto): o negócio, a etapa que falhou e o motivo. Vazio sem erro. Quando faltam dados, lista
  os campos que o vendedor precisa preencher (por exemplo "endereço da UC"), não as variáveis do modelo.
- erro_de_dados (booleano): true quando o erro é algo que o vendedor corrige no negócio, e o workflow abre
  tarefa para ele: valores ausentes no contrato (missingVars), tipo de documento vazio ou diferente de CNPJ e
  CPF, instrumento jurídico sem modelo, primeiro signatário sem nome, e prazo, lembrete ou WhatsApp com
  valor inválido no negócio. Qualquer outro erro é técnico: false, e o workflow avisa o TI. Isso inclui
  secret faltando, entrada da action anterior vazia ou ilegível (a action de contatos já barra negócio sem
  contato ou sem decisor) e todo erro da ZapSign. Técnico é o padrão: só vira erro de dados o que o código
  levanta como DataError, mais o caso de valores ausentes.
Secret usada: ZAPSIGN_TOKEN.
Convertido do custom code Node do portal. Mudanças:
- a falha não interrompe mais a action com erro: ela termina sempre com SUCCESS e informa o erro em
  houve_erro e mensagem_erro, como nos outros workflows da ecom. success e missingVars continuam iguais;
- o log não imprime mais as variáveis do contrato, os contatos nem a resposta da ZapSign (e-mail, telefone,
  CPF, documento e link do arquivo): só contagens, os nomes das variáveis vazias e o token do documento;
- uma informação de decisor que falta em qualquer um deles agora conta como variável vazia. O Node juntava
  os valores e gravava "null" no lugar do que faltava (por exemplo "123,null" no CPF do representante);
- nome sem sobrenome não vira mais "Maria null" nem "undefined undefined"; signatário sem nome é erro;
- o endereço conta como vazio quando falta logradouro, CEP, cidade ou estado. No Node ele nunca era vazio,
  porque as vírgulas fixas sempre preenchiam o texto;
- send_automatic_whatsapp "false" (texto) agora vale false; no Node qualquer texto valia true. Um
  reminder_every_n_days ou um date_limit_to_sign inválido agora é erro, em vez de quebrar a action;
- tipo_de_documento diferente de CNPJ e CPF agora é erro antes de chamar a ZapSign.
Novas tentativas: criar documento não é seguro de repetir. O pedido só é repetido quando a ZapSign com
certeza não o processou (resposta 429 ou conexão que não abriu). Depois de um 5XX ou de um timeout de
leitura, o documento pode ter sido criado, então a action para e pede conferência na ZapSign.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL chamada.
"""
import datetime
import json
import os
import time

import requests

ZAPSIGN_CREATE_DOC_URL = "https://api.zapsign.com.br/api/v1/models/create-doc/"
CREATE_DOC_OPERATION = "ZapSign criação do documento"

CNPJ_DOCUMENT_TYPE = "CNPJ"
CPF_DOCUMENT_TYPE = "CPF"
# Instrumento jurídico (valor exato no HubSpot) -> grupo de modelos.
INSTRUMENT_GROUPS = {
    "ASSOCIACAO ECOM SOLAR MG": "associacoes",
    "ASSOCIACAO ECOM SOLAR SAO PAULO": "associacoes",
    "ASSOCIACAO ECOM SOLAR PARAPUA": "associacoes",
    "ASSOCIACAO PETROM ECOM ENERGIA TÉRMICA": "associacoes",
    "Consórcio Ecom": "consorcio",
}
# Grupo -> tipo de documento -> id do modelo na ZapSign. Ids copiados do Node do portal.
TEMPLATE_IDS = {
    "associacoes": {
        CNPJ_DOCUMENT_TYPE: "a1748e59-7402-496f-acf7-5ed2b4ffb7cc",
        # Atenção: o último bloco tem 11 caracteres, um a menos que um id normal. Está assim no Node do
        # portal; confirme na ZapSign se é o id certo.
        CPF_DOCUMENT_TYPE: "9a4fa8d2-b0f1-4e7a-89f0-e1ba95e486f",
    },
    "consorcio": {
        CNPJ_DOCUMENT_TYPE: "79b3ce07-6b60-44c6-9b98-ef3c21a50bcc",
        CPF_DOCUMENT_TYPE: "5f648f15-e89f-43d1-bf47-1490297d7d49",
    },
}
# Variável do modelo -> o que o vendedor precisa preencher, para a mensagem_erro. O missingVars continua com
# os nomes das variáveis, como no Node.
MISSING_VARIABLE_HINTS = {
    "{{VARIÁVEL Nº}}": "ID do negócio",
    "{{VARIAVEL ASSOCIACAO ECOM SOLAR SS}}": "instrumento jurídico do negócio",
    "{{HUBSPOT_NEGOCIO_RECORD_ID}}": "ID do negócio",
    "{{HUBSPOT_RAZAO_SOCIAL}}": "razão social da UC",
    "{{HUBSPOT_DOCUMENTO}}": "CNPJ ou CPF da UC",
    "{{EMAIL}}": "e-mail de quem assina",
    "{{CELULAR}}": "telefone de quem assina",
    "{{HUBSPOT_ENDERECO}}": "endereço da UC (logradouro, CEP, cidade e estado)",
    "{{HUBSPOT_UNID_CONSUMIDORA}}": "código da UC",
    "{{HUBSPOT_CONSUMO_MEDIO}}": "consumo total da UC",
    "{{DESCONTO_GD}}": "desconto GD do Lead",
    "{{NOME_REPRESENT_LEGAL}}": "nome e sobrenome de todos os decisores",
    "{{CPF_REPRESENT_LEGAL}}": "CPF de todos os decisores",
    "{{CELULAR_REPRESENT_LEGAL}}": "telefone de todos os decisores",
    "{{EMAIL_REPRESENT_LEGAL}}": "e-mail de todos os decisores",
}
DEFAULT_REMINDER_EVERY_N_DAYS = 2
TRUE_TEXT_VALUES = {"true", "1", "sim", "yes"}
FALSE_TEXT_VALUES = {"false", "0", "nao", "não", "no", ""}

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
# A ZapSign gera o PDF antes de responder, então a leitura tem mais folga que nas chamadas ao HubSpot.
READ_TIMEOUT_SECONDS = 14
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 1
# Pedido recusado sem ser processado: repetir não duplica o documento.
NOT_PROCESSED_STATUS_CODES = {429}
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
        return "modelo não encontrado"
    if 400 <= status_code < 500:
        return "pedido recusado"
    return "o documento pode ter sido criado"


class DataError(ValueError):
    # Erro que o vendedor corrige no negócio. Só as checagens de regra de negócio levantam este tipo;
    # qualquer outra exceção é tratada como erro técnico.
    pass


def describe_missing_variables(missing_variables):
    # Sem repetir: no CNPJ, {{EMAIL}} e {{EMAIL_REPRESENT_LEGAL}} vêm do mesmo dado.
    hints = []
    for variable_name in missing_variables:
        hint = MISSING_VARIABLE_HINTS.get(variable_name, variable_name)
        if hint not in hints:
            hints.append(hint)
    return "; ".join(hints)


class DocumentMayExistError(Exception):
    # Falha depois de o pedido chegar à ZapSign: repetir poderia criar um documento duplicado.
    pass


def send_create_doc(headers, json_body, deadline):
    # Só repete quando a ZapSign com certeza não processou: 429 ou conexão que não abriu.
    function_name = "send_create_doc"
    start_time = time.monotonic()
    log(function_name, f"início: {CREATE_DOC_OPERATION}")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        has_next_attempt = attempt < MAX_ATTEMPTS
        next_attempt_note = f"nova tentativa em {RETRY_WAIT_SECONDS}s (tentativa {attempt + 1} de {MAX_ATTEMPTS})"
        attempt_read_timeout = min(READ_TIMEOUT_SECONDS, deadline - time.monotonic() - CONNECT_TIMEOUT_SECONDS)
        if attempt_read_timeout < 1:
            log(function_name, f"fim com erro: sem tempo para {CREATE_DOC_OPERATION} dentro do limite da action, {elapsed_since(start_time)}")
            raise TimeoutError(f"Sem tempo para {CREATE_DOC_OPERATION} dentro do limite da action.")

        try:
            response = requests.post(
                ZAPSIGN_CREATE_DOC_URL,
                headers=headers,
                json=json_body,
                timeout=(CONNECT_TIMEOUT_SECONDS, attempt_read_timeout),
            )
        except requests.ConnectTimeout as error:
            # A conexão nem abriu, então o pedido não chegou à ZapSign: repetir é seguro.
            if not has_next_attempt:
                log(function_name, f"fim com erro: {CREATE_DOC_OPERATION} sem conexão ({type(error).__name__}) após {attempt} tentativas, {elapsed_since(start_time)}")
                raise
            log(function_name, f"{CREATE_DOC_OPERATION}: conexão não abriu ({type(error).__name__}), {next_attempt_note}")
        except (requests.ConnectionError, requests.Timeout) as error:
            log(function_name, f"fim com erro: {CREATE_DOC_OPERATION} sem resposta ({type(error).__name__}, o documento pode ter sido criado, sem nova tentativa), {elapsed_since(start_time)}")
            raise DocumentMayExistError(f"sem resposta da ZapSign ({type(error).__name__})") from error
        else:
            status_code = response.status_code
            if response.ok:
                log(function_name, f"fim: {CREATE_DOC_OPERATION} respondeu {status_code}, {elapsed_since(start_time)}")
                return response
            if status_code in NOT_PROCESSED_STATUS_CODES and has_next_attempt:
                log(function_name, f"{CREATE_DOC_OPERATION}: resposta {status_code}, {next_attempt_note}")
            else:
                if status_code in NOT_PROCESSED_STATUS_CODES:
                    reason = f"após {attempt} tentativas"
                else:
                    reason = f"{describe_no_retry_reason(status_code)}, sem nova tentativa"
                log(function_name, f"fim com erro: {CREATE_DOC_OPERATION} respondeu {status_code} ({reason}), {elapsed_since(start_time)}")
                if status_code >= 500:
                    raise DocumentMayExistError(f"HTTP {status_code}: {describe_zapsign_body(response)}")
                response.raise_for_status()
        time.sleep(RETRY_WAIT_SECONDS)


def describe_zapsign_body(response):
    # Vai só para a mensagem_erro, nunca para o log: a ZapSign pode repetir dados do contrato no erro.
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
    if isinstance(error, DocumentMayExistError):
        return f"{error}. Confira na ZapSign se o documento foi criado antes de reenviar o negócio."
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"HTTP {error.response.status_code}: {describe_zapsign_body(error.response)}"
    if isinstance(error, (ValueError, TimeoutError)):
        return str(error)
    # Só o tipo: a mensagem das exceções de rede do requests traz o endereço chamado.
    return type(error).__name__


def read_text_input(input_fields, input_name):
    return str(input_fields.get(input_name) or "").strip()


def parse_contacts_input(input_fields, input_name):
    raw_value = read_text_input(input_fields, input_name)
    if not raw_value:
        return []
    try:
        contacts = json.loads(raw_value)
    except ValueError:
        raise ValueError(f"input field {input_name} não é um JSON válido")
    if not isinstance(contacts, list) or not all(isinstance(contact, dict) for contact in contacts):
        raise ValueError(f"input field {input_name} não é uma lista de contatos")
    return contacts


def parse_boolean_input(input_fields, input_name):
    raw_value = input_fields.get(input_name)
    if isinstance(raw_value, bool):
        return raw_value
    text_value = str(raw_value or "").strip().lower()
    if text_value in TRUE_TEXT_VALUES:
        return True
    if text_value in FALSE_TEXT_VALUES:
        return False
    raise DataError(f"campo {input_name} do negócio não é verdadeiro nem falso: '{text_value[:20]}'")


def parse_reminder_days(input_fields):
    text_value = read_text_input(input_fields, "reminder_every_n_days")
    if not text_value:
        return DEFAULT_REMINDER_EVERY_N_DAYS
    try:
        reminder_days = int(float(text_value))
    except ValueError:
        raise DataError(f"lembrete a cada N dias (reminder_every_n_days) do negócio não é um número: '{text_value[:20]}'")
    if reminder_days < 1:
        raise DataError(f"lembrete a cada N dias (reminder_every_n_days) do negócio precisa ser 1 ou mais: {reminder_days}")
    return reminder_days


def parse_date_limit(input_fields):
    # Mesmo formato do toISOString do Node: 2026-12-14T00:00:00.000Z.
    text_value = read_text_input(input_fields, "date_limit_to_sign")
    if not text_value:
        return None
    if not text_value.isdigit():
        raise DataError(f"prazo para assinatura (date_limit_to_sign) do negócio não é uma data válida: '{text_value[:30]}'")
    milliseconds = int(text_value)
    date_limit = datetime.datetime.fromtimestamp(milliseconds / 1000, tz=datetime.timezone.utc)
    return date_limit.strftime("%Y-%m-%dT%H:%M:%S.") + f"{milliseconds % 1000:03d}Z"


def full_name(contact):
    name_parts = [str(contact.get(part) or "").strip() for part in ("firstName", "lastName")]
    return " ".join(part for part in name_parts if part)


def join_contacts_field(contacts, read_value):
    # Vazio quando algum contato não tem o valor, para a variável entrar em missingVars.
    values = [str(read_value(contact) or "").strip() for contact in contacts]
    if not values or not all(values):
        return ""
    return ",".join(values)


def build_full_address(input_fields):
    # Mesmo texto do Node. Vazio quando falta uma parte essencial, para entrar em missingVars.
    street, neighborhood, zip_code, city, state = (
        read_text_input(input_fields, input_name)
        for input_name in ("street", "neighborhood", "zipCode", "city", "state")
    )
    if not (street and zip_code and city and state):
        return ""
    return f"{street}, {neighborhood}, CEP: {zip_code}, {city} - {state}"


def build_template_variables(document_type, deal_id, input_fields, contacts):
    variables = [
        ("{{VARIÁVEL Nº}}", deal_id),
        ("{{VARIAVEL ASSOCIACAO ECOM SOLAR SS}}", read_text_input(input_fields, "instrumento_juridico")),
        ("{{HUBSPOT_NEGOCIO_RECORD_ID}}", deal_id),
        ("{{HUBSPOT_RAZAO_SOCIAL}}", read_text_input(input_fields, "companyName")),
        ("{{HUBSPOT_DOCUMENTO}}", read_text_input(input_fields, "cnpj")),
        ("{{EMAIL}}", join_contacts_field(contacts, lambda contact: contact.get("email"))),
        ("{{CELULAR}}", join_contacts_field(contacts, lambda contact: contact.get("phone"))),
        ("{{HUBSPOT_ENDERECO}}", build_full_address(input_fields)),
        ("{{HUBSPOT_UNID_CONSUMIDORA}}", read_text_input(input_fields, "consumerUnitCode")),
        ("{{HUBSPOT_CONSUMO_MEDIO}}", read_text_input(input_fields, "totalConsumptionKwh")),
        ("{{DESCONTO_GD}}", read_text_input(input_fields, "discount")),
    ]
    if document_type == CNPJ_DOCUMENT_TYPE:
        variables += [
            ("{{NOME_REPRESENT_LEGAL}}", join_contacts_field(contacts, full_name)),
            ("{{CPF_REPRESENT_LEGAL}}", join_contacts_field(contacts, lambda contact: contact.get("cpf"))),
            ("{{CELULAR_REPRESENT_LEGAL}}", join_contacts_field(contacts, lambda contact: contact.get("phone"))),
            ("{{EMAIL_REPRESENT_LEGAL}}", join_contacts_field(contacts, lambda contact: contact.get("email"))),
        ]
    return [{"de": variable_name, "para": variable_value} for variable_name, variable_value in variables]


def resolve_template_id(document_type, instrumento_juridico):
    template_group = INSTRUMENT_GROUPS.get(instrumento_juridico)
    if not template_group:
        accepted_instruments = "; ".join(INSTRUMENT_GROUPS)
        raise DataError(f"instrumento jurídico '{instrumento_juridico[:80]}' não tem modelo de contrato; use um destes: {accepted_instruments}")
    return TEMPLATE_IDS[template_group][document_type]


def create_document(payload, zapsign_token, deadline):
    function_name = "create_document"
    start_time = time.monotonic()
    log(function_name, f"início: modelo {payload['template_id']}, {len(payload['data'])} variáveis")
    response = send_create_doc(
        headers={"Authorization": f"Bearer {zapsign_token}"},
        json_body=payload,
        deadline=deadline,
    )
    try:
        response_body = response.json()
    except ValueError:
        response_body = None
    document_token = str((response_body or {}).get("token") or "") if isinstance(response_body, dict) else ""
    if not document_token:
        log(function_name, f"fim com erro: resposta sem token do documento, {elapsed_since(start_time)}")
        raise DocumentMayExistError("a ZapSign respondeu sem o token do documento")
    original_file = str(response_body.get("original_file") or "")
    log(function_name, f"fim: documento {document_token} criado, {elapsed_since(start_time)}")
    return document_token, original_file


def build_output(deal_id, error_message, missing_variables=None, document_token="", original_file="", remaining_signatories=None, is_data_error=False):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro, mensagem_erro e erro_de_dados, para a ramificação do
    # workflow decidir quem avisar (vendedor ou TI), em vez de interromper a automação.
    if error_message:
        error_message = f"Negócio {deal_id or '?'}: {error_message}"
    remaining_signatories = remaining_signatories or []
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "success": bool(document_token) and not error_message,
            "missingVars": ", ".join(missing_variables or []),
            "originalFile": original_file,
            "tokenDoc": document_token,
            # Lista em JSON compacto: a action seguinte faz JSON.parse dela.
            "remainingSignatories": json.dumps(remaining_signatories, ensure_ascii=False, separators=(",", ":")),
            "remainingSignatoriesBollean": bool(remaining_signatories),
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
    try:
        event = event or {}
        input_fields = event.get("inputFields") or {}
        deal_id = str((event.get("object") or {}).get("objectId") or "").strip()
        document_type = read_text_input(input_fields, "tipo_de_documento").upper()
        zapsign_token = os.getenv("ZAPSIGN_TOKEN")
        missing_inputs = [] if deal_id else ["objectId do negócio"]
        if not zapsign_token:
            missing_inputs.append("secret ZAPSIGN_TOKEN")
        if missing_inputs:
            raise ValueError(f"faltando {', '.join(missing_inputs)}")
        # O tipo de documento é preenchido pelo vendedor no negócio: erro de dados.
        if not document_type:
            raise DataError("negócio sem tipo de documento (CNPJ ou CPF) preenchido")
        if document_type not in (CNPJ_DOCUMENT_TYPE, CPF_DOCUMENT_TYPE):
            raise DataError(f"tipo de documento do negócio não é CNPJ nem CPF: '{document_type[:20]}'")

        # Contatos vazios aqui são erro técnico: a action de contatos já barra negócio sem contato ou sem
        # decisor como erro de dados, então lista vazia nesta action indica entrada mal ligada no workflow.
        if document_type == CNPJ_DOCUMENT_TYPE:
            contacts = parse_contacts_input(input_fields, "decisorContacts")
            if not contacts:
                raise ValueError("input field decisorContacts vazio para documento do tipo CNPJ")
        else:
            contacts = parse_contacts_input(input_fields, "unicPerson")[:1]
            if not contacts:
                raise ValueError("input field unicPerson vazio para documento do tipo CPF")
        send_automatic_whatsapp = parse_boolean_input(input_fields, "send_automatic_whatsapp")
        reminder_days = parse_reminder_days(input_fields)
        date_limit = parse_date_limit(input_fields)
        log(function_name, f"negócio {deal_id}, {document_type}, {len(contacts)} signatários")

        current_step = "conferência das variáveis do modelo"
        template_variables = build_template_variables(document_type, deal_id, input_fields, contacts)
        missing_variables = [variable["de"] for variable in template_variables if not variable["para"]]
        if missing_variables:
            log(function_name, f"fim com erro de dados: {len(missing_variables)} variáveis vazias ({', '.join(missing_variables)}), {elapsed_since(start_time)}")
            return build_output(deal_id, f"faltam dados para o contrato: {describe_missing_variables(missing_variables)}", missing_variables, is_data_error=True)

        first_signer, remaining_signatories = contacts[0], contacts[1:]
        signer_name = full_name(first_signer)
        if not signer_name:
            raise DataError("o primeiro contato que assina está sem nome e sobrenome")
        template_id = resolve_template_id(document_type, read_text_input(input_fields, "instrumento_juridico"))

        current_step = CREATE_DOC_OPERATION
        payload = {
            "template_id": template_id,
            "signer_name": signer_name,
            "signer_email": str(first_signer.get("email") or ""),
            "send_automatic_email": True,
            "send_automatic_whatsapp": send_automatic_whatsapp,
            "lang": "pt-br",
            "created_by": read_text_input(input_fields, "created_by"),
            "reminder_every_n_days": reminder_days,
            "external_id": deal_id,
            "date_limit_to_sign": date_limit,
            "data": template_variables,
        }
        document_token, original_file = create_document(payload, zapsign_token, deadline)
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, a automação segue e o erro é notificado.
        # O tipo do erro decide quem é avisado: DataError vai para o vendedor, todo o resto para o TI.
        is_data_error = isinstance(error, DataError)
        error_kind = "erro de dados" if is_data_error else "erro técnico"
        error_message = f"{current_step}: {describe_error(error)}"
        log(function_name, f"fim com {error_kind} em {current_step}: {type(error).__name__}, {elapsed_since(start_time)}")
        return build_output(deal_id, error_message, is_data_error=is_data_error)

    log(function_name, f"fim: documento {document_token}, {len(remaining_signatories)} signatários restantes, {elapsed_since(start_time)}")
    return build_output(
        deal_id,
        "",
        document_token=document_token,
        original_file=original_file,
        remaining_signatories=remaining_signatories,
    )
