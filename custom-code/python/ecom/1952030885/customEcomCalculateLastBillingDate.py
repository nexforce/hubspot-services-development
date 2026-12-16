"""
Script: calcula a data prevista do último faturamento de um ticket em retenção, a partir da data de
criação do ticket de retenção.
Cliente: ecom | Workflow: 1952030885 (lista de workflows em ../sumario.md). Única action de código.
Contexto: custom code action de workflow do HubSpot (Python, beta), workflow de ticket. Dispara quando o
ticket está na etapa "Em Retenção" (pipeline "Retenção/Cancelamento GD") com a data de criação do ticket
de retenção preenchida. A action seguinte do workflow grava a saída na propriedade
data_prevista_do_ultimo_faturamento do ticket.
Regra: ticket de retenção criado do dia 21 em diante soma 120 dias; antes do dia 21, soma 90 dias.
Entradas (input fields; cadastre na action com estes nomes):
- data_de_criacao_do_ticket_de_retencao: a propriedade de mesmo nome do ticket (tipo data). Aceita o valor
  em milissegundos, como o HubSpot entrega propriedades de data, ou no formato AAAA-MM-DD.
Saídas (sempre devolvidas; cadastre na action com estes tipos):
- data_prevista_do_ultimo_faturamento (data): a data calculada, em milissegundos à meia-noite UTC, que é
  como o HubSpot guarda propriedades só de data. Vazia quando a action falha.
- houve_erro (booleano): true quando a data de entrada falta ou é inválida.
- mensagem_erro (texto): o ticket e o motivo do erro. Vazio sem erro.
Secret usada: nenhuma; a action não chama nenhuma API.
Convertido do custom code Node do portal, com quatro mudanças:
- o input field passa a ser data_de_criacao_do_ticket_de_retencao. No portal, a action Node tinha só o
  input field data_prevista_do_ultimo_faturamento, mas o código lia data_de_criacao_do_ticket_de_retencao,
  então nunca encontrava a data e sempre devolvia vazio;
- o cálculo é feito só com datas em UTC, sem depender do fuso do servidor, e aceita a data em
  milissegundos como texto, que o Node transformava em data inválida;
- o erro sai em houve_erro e mensagem_erro, como nos outros workflows da ecom. O Node devolvia uma saída
  erro que não estava cadastrada na action, então o motivo da falha se perdia;
- o log não lista mais todos os input fields recebidos, só o ticket, a data base, os dias somados e a data
  calculada.
Logs: cada função registra início, fim e erro, com o nome da função.
"""
import datetime

TICKET_CREATION_DATE_INPUT = "data_de_criacao_do_ticket_de_retencao"
OUTPUT_DATE_FIELD = "data_prevista_do_ultimo_faturamento"
LATE_MONTH_START_DAY = 21
DAYS_TO_ADD_FROM_LATE_MONTH = 120
DAYS_TO_ADD_BEFORE_LATE_MONTH = 90
MAX_ERROR_MESSAGE_LENGTH = 1000


def log(function_name, message):
    print(f"[{function_name}] {message}")


def parse_date_input(raw_value):
    # O HubSpot entrega propriedade de data em milissegundos (às vezes como texto). AAAA-MM-DD também é aceito.
    function_name = "parse_date_input"
    text_value = str(raw_value if raw_value is not None else "").strip()
    log(function_name, f"início: valor recebido '{text_value[:30]}'")
    if not text_value:
        raise ValueError(f"input field {TICKET_CREATION_DATE_INPUT} vazio")
    if text_value.lstrip("-").isdigit():
        milliseconds = int(text_value)
        base_date = datetime.datetime.fromtimestamp(milliseconds / 1000, tz=datetime.timezone.utc).date()
    else:
        try:
            base_date = datetime.date.fromisoformat(text_value[:10])
        except ValueError:
            raise ValueError(f"input field {TICKET_CREATION_DATE_INPUT} não é uma data válida: '{text_value[:30]}'")
    log(function_name, f"fim: data base {base_date.isoformat()}")
    return base_date


def calculate_last_billing_date(base_date):
    function_name = "calculate_last_billing_date"
    log(function_name, f"início: data base {base_date.isoformat()}, dia {base_date.day}")
    if base_date.day >= LATE_MONTH_START_DAY:
        days_to_add = DAYS_TO_ADD_FROM_LATE_MONTH
    else:
        days_to_add = DAYS_TO_ADD_BEFORE_LATE_MONTH
    last_billing_date = base_date + datetime.timedelta(days=days_to_add)
    log(function_name, f"fim: soma {days_to_add} dias, data prevista {last_billing_date.isoformat()}")
    return last_billing_date


def to_hubspot_date_milliseconds(date_value):
    # Propriedade só de data: meia-noite UTC, em milissegundos.
    midnight_utc = datetime.datetime(date_value.year, date_value.month, date_value.day, tzinfo=datetime.timezone.utc)
    return int(midnight_utc.timestamp() * 1000)


def build_output(ticket_id, date_milliseconds, error_message):
    if error_message:
        error_message = f"Ticket {ticket_id or '?'}: {error_message}"
    return {
        "outputFields": {
            OUTPUT_DATE_FIELD: date_milliseconds if date_milliseconds is not None else "",
            "houve_erro": bool(error_message),
            "mensagem_erro": error_message[:MAX_ERROR_MESSAGE_LENGTH],
        }
    }


def main(event):
    function_name = "main"
    log(function_name, "início")
    ticket_id = ""
    try:
        event = event or {}
        ticket_id = str((event.get("object") or {}).get("objectId") or "").strip()
        input_fields = event.get("inputFields") or {}
        base_date = parse_date_input(input_fields.get(TICKET_CREATION_DATE_INPUT))
        last_billing_date = calculate_last_billing_date(base_date)
        date_milliseconds = to_hubspot_date_milliseconds(last_billing_date)
    except Exception as error:
        # Rede de segurança: qualquer falha vira mensagem_erro, sem interromper o workflow.
        error_message = str(error) if isinstance(error, ValueError) else type(error).__name__
        log(function_name, f"fim com erro: ticket {ticket_id or '?'}: {error_message}")
        return build_output(ticket_id, None, error_message)

    log(function_name, f"fim: ticket {ticket_id or '?'}, data prevista {last_billing_date.isoformat()} ({date_milliseconds})")
    return build_output(ticket_id, date_milliseconds, "")
