"""
Script: grava na Unidade Consumidora (UC) os dados lidos da fatura de energia (leitura de fatura).
Cliente: ecom | Workflow: 1948161827, "[Python] [03.02. Unidade Consumidora] Recebe dados da leitura da
fatura => Atualiza UC" (lista de workflows em ../sumario.md).
Contexto: custom code action de workflow do HubSpot (Python, beta), objeto Unidade Consumidora
(2-28158895, confirmado em 2026-12-10 via GET /crm/v3/schemas no portal: "unidades_consumidoras").
Entradas (input fields): customername, customeraddressstreetandnumber, customeraddressdistrict,
customeraddresszipcode, customeraddresscity, customeraddressstate, providername, providercnpj,
transactionid, demand, peak, offpeak, tariffmodality, subgroup, duedate (DD/MM/AAAA), readingdays,
exceededdemand, exceededdemandquantity, hasdebts, transactionnotes, totalcharges, total,
transactionreliability, transactiontrust, hasinjectedenergy, injected.
Saídas (sempre devolvidas, a action nunca termina com exceção):
- hs_execution_state = SUCCESS e hs_object_id.
- houve_erro (booleano): true quando a UC não foi atualizada. Usado na ramificação do workflow que
  notifica o responsável.
- mensagem_erro (texto): a etapa que falhou e o motivo. Vazio quando não houve erro.
Secrets usadas: UNIDADE_CONSUMIDORA_TOKEN (atualização da UC no HubSpot).
Convertido de customEcomUpdateUCByWebhook.js (Node). As conversões seguem as regras do JavaScript
(valor vazio vira "", Number(), !!+), com três correções: data de vencimento inexistente ou com hora
não é mais convertida numa data errada, valor da conta que não é número não cai mais na faixa
"Mais de R$ 100 Mil", e campos com valor false ou 0 (hasdebts, hasinjectedenergy, transactiontrust,
demand, peak, offpeak, readingdays, exceededdemandquantity, totalcharges, total,
transactionreliability, injected) não são mais enviados como vazios, só quando o campo realmente
não vem preenchido.
Erros: o Node devolvia FAIL_CONTINUE em qualquer falha e não avisava ninguém. Agora a falha é
informada nas saídas houve_erro e mensagem_erro, para a ramificação do workflow notificar alguém, e a
action termina com SUCCESS para que essas saídas cheguem à ramificação. Em erro HTTP, mensagem_erro
traz o status e o começo da resposta do HubSpot, que pode citar o valor recusado de uma propriedade.
Novas tentativas: a gravação na UC grava sempre os mesmos valores e por isso tenta de novo em 429, 5XX
e falha de rede, dentro de um orçamento de 18 segundos, abaixo do limite de 20 segundos da action.
Logs: toda função registra início, fim e erro, com o nome da operação e o tempo gasto, sem a URL
chamada. Não registram valores da fatura (nome, endereço, valores): só quais propriedades foram
preenchidas e quais ficaram vazias.
"""
import os
import re
import time
from datetime import datetime, timezone

import requests

UC_OBJECT_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
UPDATE_UC_OPERATION = "HubSpot gravação na UC"

TIME_BUDGET_SECONDS = 18
CONNECT_TIMEOUT_SECONDS = 3
HUBSPOT_READ_TIMEOUT_SECONDS = 6
MAX_ATTEMPTS = 2
RETRY_WAIT_SECONDS = 1
# 429 e 5XX, incluindo os códigos 520 a 524 que o Cloudflare devolve quando a origem falha.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}

MAX_ERROR_MESSAGE_LENGTH = 1000

STATE_NAMES = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas",
    "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal", "ES": "Espírito Santo",
    "GO": "Goiás", "MA": "Maranhão", "MT": "Mato Grosso", "MS": "Mato Grosso do Sul",
    "MG": "Minas Gerais", "PA": "Pará", "PB": "Paraíba", "PR": "Paraná",
    "PE": "Pernambuco", "PI": "Piauí", "RJ": "Rio de Janeiro",
    "RN": "Rio Grande do Norte", "RS": "Rio Grande do Sul", "RO": "Rondônia",
    "RR": "Roraima", "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe",
    "TO": "Tocantins",
}
TARIFF_MODALITY_NAMES = {
    "VERDE": "Verde",
    "AZUL": "Azul",
    "CONVENCIONAL": "Convencional",
    "BRANCA": "Branca",
}
MONTHLY_BILL_RANGES = [
    ("Menor que R$ 2 mil", 2000),
    ("De R$ 2 a 5 Mil", 5000),
    ("De R$ 5 a 10 Mil", 10000),
    ("De R$ 10 a 20 Mil", 20000),
    ("De R$ 20 a 50 mil", 50000),
    ("De R$ 50 a 100 Mil", 100000),
]
HIGHEST_MONTHLY_BILL_RANGE = "Mais de R$ 100 Mil"

# Formatos aceitos pelo Number() do JavaScript. Só dígitos 0 a 9: o float() do Python também aceitaria
# "1_000", "nan" e dígitos de outros alfabetos, que no JavaScript viram NaN.
JS_DECIMAL_PATTERN = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
JS_HEX_PATTERN = re.compile(r"0[xX][0-9a-fA-F]+")
DUE_DATE_PATTERN = re.compile(r"([0-9]{1,2})[/-]([0-9]{1,2})[/-]([0-9]{4})")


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
        return "registro não encontrado"
    if 400 <= status_code < 500:
        return "pedido recusado"
    return "o pedido pode ter sido processado"


def describe_error(error):
    # Resumo do erro para o log e a mensagem_erro, sem URL nem token. Para erro HTTP, inclui o status e o
    # começo da resposta.
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"HTTP {error.response.status_code}: {error.response.text[:300]}"
    # Erros do requests trazem a URL no texto: só o tipo. Os erros lançados por este script têm texto próprio.
    if isinstance(error, requests.RequestException) or not str(error):
        return type(error).__name__
    return f"{type(error).__name__}: {error}"


def send_request(operation, method, url, headers, json_body, read_timeout, retry_status_codes, retry_after_read_failure, deadline):
    # Só repete quando é seguro: status em retry_status_codes, conexão que não abriu e, se
    # retry_after_read_failure, falta de resposta. O log só cita tentativas quando há uma nova.
    function_name = "send_request"
    start_time = time.monotonic()
    log(function_name, f"início: {operation}")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        has_next_attempt = attempt < MAX_ATTEMPTS
        next_attempt_note = f"nova tentativa em {RETRY_WAIT_SECONDS}s (tentativa {attempt + 1} de {MAX_ATTEMPTS})"
        attempt_read_timeout = min(read_timeout, deadline - time.monotonic() - CONNECT_TIMEOUT_SECONDS)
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
            # A conexão nem abriu, então o pedido não chegou ao servidor: repetir é seguro.
            if not has_next_attempt:
                log(function_name, f"fim com erro: {operation} sem conexão ({type(error).__name__}) após {attempt} tentativas, {elapsed_since(start_time)}")
                raise
            log(function_name, f"{operation}: conexão não abriu ({type(error).__name__}), {next_attempt_note}")
        except (requests.ConnectionError, requests.Timeout) as error:
            if not retry_after_read_failure:
                log(
                    function_name,
                    f"fim com erro: {operation} sem resposta ({type(error).__name__}, o pedido pode ter sido "
                    f"processado, sem nova tentativa), {elapsed_since(start_time)}",
                )
                raise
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
                log(function_name, f"{operation}: resposta {status_code}")
                log(function_name, f"fim com erro: {operation} respondeu {status_code} ({reason}), {elapsed_since(start_time)}")
                response.raise_for_status()
        time.sleep(RETRY_WAIT_SECONDS)


def js_number(value):
    # Equivalente ao Number() do JavaScript para os tipos que chegam nos input fields.
    # Devolve None onde o JavaScript daria NaN.
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return None if value != value else float(value)
    if value is None:
        return 0.0
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text == "":
        return 0.0
    if JS_DECIMAL_PATTERN.fullmatch(text):
        return float(text)
    if JS_HEX_PATTERN.fullmatch(text):
        return float(int(text, 16))
    if text in ("Infinity", "+Infinity"):
        return float("inf")
    if text == "-Infinity":
        return float("-inf")
    return None


def js_truthy_number(value):
    # Equivalente ao !!+valor do JavaScript: verdadeiro só para número diferente de zero.
    number = js_number(value)
    return number is not None and number != 0


def raw_or_empty(value):
    # Mantém o valor como veio quando ele é um dado real, mesmo False ou 0: só a ausência
    # de valor (None, campo que não veio no evento) vira "". Evita o bug comum de usar
    # `valor or ""`, que apagaria False e 0 junto com o vazio de verdade.
    return "" if value is None else value


def format_due_date(due_date):
    # Recebe DD/MM/AAAA ou DD-MM-AAAA e devolve a meia-noite UTC em milissegundos, formato que o HubSpot
    # exige para propriedade de data. Devolve None para data em outro formato ou inexistente (31/02);
    # o Node mandava None (null) nesses casos e convertia 31/02 em 02/03 e "24/07/2024 10:00" em 02/01.
    if not due_date:
        return ""
    match = DUE_DATE_PATTERN.fullmatch(due_date.strip())
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        due_date_utc = datetime(year, month, day, tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(due_date_utc.timestamp() * 1000)


def map_monthly_bill_range(total_charges):
    # Faixa do valor mensal da conta. Valor que não é número fica vazio; o Node o colocava em
    # "Mais de R$ 100 Mil", porque toda comparação com NaN dá falso.
    if total_charges is None or total_charges == "":
        return ""
    amount = js_number(total_charges)
    if amount is None:
        return ""
    for range_label, upper_limit in MONTHLY_BILL_RANGES:
        if amount < upper_limit:
            return range_label
    return HIGHEST_MONTHLY_BILL_RANGE


def build_uc_properties(input_fields):
    function_name = "build_uc_properties"
    start_time = time.monotonic()
    log(function_name, f"início: {len(input_fields)} input fields recebidos")

    due_date = input_fields.get("duedate")
    due_date_timestamp = format_due_date(due_date)
    if due_date and due_date_timestamp is None:
        log(function_name, "data de vencimento em formato não reconhecido ou inexistente, enviada vazia (esperado DD/MM/AAAA)")

    total_charges = input_fields.get("totalcharges")
    monthly_bill_range = map_monthly_bill_range(total_charges)
    if total_charges not in (None, "") and monthly_bill_range == "":
        log(function_name, "valor da conta (totalcharges) não é número, faixa de valor mensal enviada vazia")

    properties = {
        "razao_social": input_fields.get("customername") or "",
        "logradouro": input_fields.get("customeraddressstreetandnumber") or "",
        "bairro": input_fields.get("customeraddressdistrict") or "",
        "cep": (input_fields.get("customeraddresszipcode") or "").replace("-", ""),
        "cidade": input_fields.get("customeraddresscity") or "",
        "estado": STATE_NAMES.get(input_fields.get("customeraddressstate")) or "",
        "distribuidora": input_fields.get("providername") or "",
        "cnpj_da_distribuidora": input_fields.get("providercnpj") or "",
        "id_leitura_de_fatura": input_fields.get("transactionid") or "",
        "demanda_contratada_p_kw": raw_or_empty(input_fields.get("demand")),
        "demanda_contratada_fp_kw": raw_or_empty(input_fields.get("demand")),
        "consumo_pico": raw_or_empty(input_fields.get("peak")),
        "consumo_fora_pico": raw_or_empty(input_fields.get("offpeak")),
        "modalidade_tarifaria": TARIFF_MODALITY_NAMES.get(input_fields.get("tariffmodality")) or "",
        "subgrupo_tarifario": (input_fields.get("subgroup") or "").upper(),
        "data_de_vencimento_da_fatura": due_date_timestamp,
        "leitura_de_fatura___quantidade_de_dias_de_leitura": raw_or_empty(input_fields.get("readingdays")),
        "leitura_de_fatura___tem_demanda_contratado_excedida_na_fatura_": js_truthy_number(input_fields.get("exceededdemand")),
        "leitura_de_fatura___quantidade_de_demanda_excedida_em_kwh": raw_or_empty(input_fields.get("exceededdemandquantity")),
        "leitura_de_fatura___tem_debitos_anteriores_identificados_na_fatura_": raw_or_empty(input_fields.get("hasdebts")),
        "leitura_de_fatura___insights_da_ia": input_fields.get("transactionnotes") or "",
        "valor": raw_or_empty(total_charges),
        "consumo_total_em_kwh": raw_or_empty(input_fields.get("total")),
        "leitura_de_fatura___score_de_confianca_da_ia": raw_or_empty(input_fields.get("transactionreliability")),
        "leitura_de_fatura___flag_de_confianca": to_js_string(raw_or_empty(input_fields.get("transactiontrust"))).upper(),
        "tem_energia_injetada": raw_or_empty(input_fields.get("hasinjectedenergy")),
        "leitura_de_fatura___quantidade_de_energia_injetada_em_kwh": raw_or_empty(input_fields.get("injected")),
        "leitura_da_fatura_automatica": bool(input_fields.get("customername")),
        "faixa_de_valor_mensal_da_conta_de_luz": monthly_bill_range,
    }

    empty_properties = sorted(name for name, value in properties.items() if value in ("", None))
    log(function_name, f"fim: {len(properties) - len(empty_properties)} propriedades preenchidas, vazias: {empty_properties}, {elapsed_since(start_time)}")
    return properties


def to_js_string(value):
    # Equivalente ao String() do JavaScript para os tipos que chegam nos input fields.
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def update_uc(object_id, properties, uc_token, deadline):
    function_name = "update_uc"
    start_time = time.monotonic()
    log(function_name, f"início: UC {object_id}, {len(properties)} propriedades")
    try:
        send_request(
            UPDATE_UC_OPERATION,
            "PATCH",
            f"{UC_OBJECT_URL}/{object_id}",
            headers={"Authorization": f"Bearer {uc_token}"},
            json_body={"properties": properties},
            read_timeout=HUBSPOT_READ_TIMEOUT_SECONDS,
            retry_status_codes=TRANSIENT_STATUS_CODES,
            retry_after_read_failure=True,
            deadline=deadline,
        )
    except Exception as error:
        log(function_name, f"fim com erro em {UPDATE_UC_OPERATION}: {type(error).__name__}, {elapsed_since(start_time)}")
        raise
    log(function_name, f"fim: UC {object_id} atualizada, {elapsed_since(start_time)}")


def build_output(object_id, error_message):
    # Sempre SUCCESS: o erro vai nas saídas houve_erro e mensagem_erro, para a ramificação do workflow
    # notificar alguém, em vez de interromper a automação.
    if error_message:
        error_message = f"UC {object_id or '?'}: {error_message}"
    return {
        "outputFields": {
            "hs_execution_state": "SUCCESS",
            "hs_object_id": object_id or "",
            "houve_erro": bool(error_message),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
        }
    }


def main(event):
    function_name = "main"
    start_time = time.monotonic()
    deadline = start_time + TIME_BUDGET_SECONDS
    current_step = "validação das entradas"
    object_id = None
    log(function_name, "início")

    try:
        object_id = (event.get("object") or {}).get("objectId")
        input_fields = event.get("inputFields") or {}
        uc_token = os.getenv("UNIDADE_CONSUMIDORA_TOKEN")
        missing_inputs = [] if object_id else ["objectId"]
        if not uc_token:
            missing_inputs.append("secret UNIDADE_CONSUMIDORA_TOKEN")
        if missing_inputs:
            log(function_name, f"fim com erro: faltando {missing_inputs}, UC não atualizada, {elapsed_since(start_time)}")
            return build_output(object_id, f"Entrada: faltando {missing_inputs}")

        current_step = "montagem das propriedades"
        properties = build_uc_properties(input_fields)

        current_step = UPDATE_UC_OPERATION
        update_uc(object_id, properties, uc_token, deadline)
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, a automação segue e o erro é notificado.
        error_message = f"{current_step}: {describe_error(error)}"
        log(function_name, f"fim com erro: {error_message}, UC não atualizada, {elapsed_since(start_time)}")
        return build_output(object_id, error_message)

    log(function_name, f"fim: UC {object_id} atualizada com os dados da leitura de fatura, {elapsed_since(start_time)}")
    return build_output(object_id, "")
