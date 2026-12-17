"""
Calcula a data do reataque do Lead desqualificado: hoje mais os meses da previsão, ou a data escolhida no card em "outro".
Cliente: ecom | Workflow de Lead 1954204716, action 2, seguida da action que grava novaData em reataque_data
Secret: REATAQUE_LEADS (só para "outro": lê o histórico de reataque_data, porque a action 1 já trocou a data por hoje)
Entradas: reataque_previsao (um_mes a seis_meses, ou outro) e reataque_data.
Saídas: novaData (data, meia-noite UTC em milissegundos, vazia em caso de erro), houve_erro (booleano)
  e reason (texto), que começa com CALCULATED, KEPT ou FAILED.
"""
import calendar
import os
import re
from datetime import datetime, timezone

import requests

LEAD_URL = "https://api.hubapi.com/crm/v3/objects/2-20848482"
MONTHS_BY_FORECAST = {"um_mes": 1, "dois_meses": 2, "tres_meses": 3, "quatro_meses": 4, "cinco_meses": 5, "seis_meses": 6}
# Gravações feitas por workflow; as do card vêm como INTEGRATION.
WORKFLOW_SOURCE_TYPE = "AUTOMATION_PLATFORM"
TIMEOUT_SECONDS = (3, 6)


def add_months(reference_date, months):
    # Mês-calendário, como a tela: dia que não existe no mês de destino vira o último dia do mês.
    month_index = reference_date.month - 1 + months
    year, month = reference_date.year + month_index // 12, month_index % 12 + 1
    day = min(reference_date.day, calendar.monthrange(year, month)[1])
    return datetime(year, month, day, tzinfo=timezone.utc)


def parse_date(raw_date):
    text = str(raw_date or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if text.isdigit():
        parsed = datetime.fromtimestamp(int(text) / 1000, tz=timezone.utc)
        return parsed.replace(hour=0, minute=0, second=0, microsecond=0)
    raise ValueError(f"reataque_data em formato desconhecido: {text[:30]}")


def get_card_date(lead_id):
    # Lê a data mais recente que não foi gravada por um workflow (a da action 1 é a de hoje).
    response = requests.get(
        f"{LEAD_URL}/{lead_id}",
        params={"propertiesWithHistory": "reataque_data"},
        headers={"Authorization": f"Bearer {os.environ['REATAQUE_LEADS']}"},
        timeout=TIMEOUT_SECONDS,
    )
    if not response.ok:
        raise RuntimeError(f"HubSpot HTTP {response.status_code} ao ler o histórico de reataque_data")
    versions = (response.json().get("propertiesWithHistory") or {}).get("reataque_data") or []
    for version in versions:
        if version.get("sourceType") != WORKFLOW_SOURCE_TYPE and version.get("value"):
            return version["value"]
    raise ValueError("previsão outro sem data escolhida no card")


def main(event):
    input_fields = event.get("inputFields") or {}
    lead_id = (event.get("object") or {}).get("objectId")
    forecast = str(input_fields.get("reataque_previsao") or "").strip()
    new_timestamp = ""
    has_error = False
    try:
        if forecast == "outro":
            card_date = parse_date(get_card_date(lead_id))
            new_timestamp = int(card_date.timestamp() * 1000)
            reason = f"KEPT | previsão outro, data do card {card_date:%Y-%m-%d}"
        elif forecast in MONTHS_BY_FORECAST:
            months = MONTHS_BY_FORECAST[forecast]
            today = datetime.now(timezone.utc)
            reattack_date = add_months(today, months)
            new_timestamp = int(reattack_date.timestamp() * 1000)
            reason = f"CALCULATED | {today:%Y-%m-%d} + {months} meses = {reattack_date:%Y-%m-%d}"
        else:
            raise ValueError(f"reataque_previsao vazia ou desconhecida: {forecast[:30] or 'vazia'}")
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(f"Lead {lead_id}: {reason}")
    return {"outputFields": {"novaData": new_timestamp, "houve_erro": has_error, "reason": reason}}
