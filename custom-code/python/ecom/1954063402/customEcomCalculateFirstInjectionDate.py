"""
Calcula a data estimada da 1ª injeção de crédito a partir da data de assinatura do contrato.
Cliente: ecom | Workflow de ticket 1954063402, action 1 | Secret: nenhuma
Regra: assinatura do dia 1 ao 20 soma 90 dias; do dia 21 em diante soma 120 dias. O dia é lido em UTC.
Entrada: data_assinatura_input (propriedade data_da_assinatura_do_contrato, em milissegundos).
Saídas: data_calculada (data, meia-noite UTC em milissegundos, vazia em caso de erro),
  houve_erro (booleano: data vazia ou inválida) e reason (texto), que começa com CALCULATED ou FAILED.
"""
from datetime import datetime, timedelta, timezone

LAST_DAY_OF_SHORT_TERM = 20
SHORT_TERM_DAYS = 90
LONG_TERM_DAYS = 120


def calculate_first_injection_date(signature_date):
    days_to_add = SHORT_TERM_DAYS if signature_date.day <= LAST_DAY_OF_SHORT_TERM else LONG_TERM_DAYS
    midnight_utc = signature_date.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight_utc + timedelta(days=days_to_add), days_to_add


def main(event):
    has_error = False
    injection_timestamp = ""
    try:
        raw_signature = str((event.get("inputFields") or {}).get("data_assinatura_input") or "").strip()
        if not raw_signature:
            raise ValueError("input field data_assinatura_input vazio")
        signature_timestamp = int(raw_signature)
        if signature_timestamp <= 0:
            raise ValueError(f"data de assinatura inválida: {raw_signature[:30]}")

        signature_date = datetime.fromtimestamp(signature_timestamp / 1000, tz=timezone.utc)
        injection_date, days_to_add = calculate_first_injection_date(signature_date)
        injection_timestamp = int(injection_date.timestamp() * 1000)
        reason = f"CALCULATED | {signature_date:%Y-%m-%d} + {days_to_add} dias = {injection_date:%Y-%m-%d}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)
    return {"outputFields": {"data_calculada": injection_timestamp, "houve_erro": has_error, "reason": reason}}
