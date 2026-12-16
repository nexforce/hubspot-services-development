"""
Atualiza a Unidade Consumidora (UC) com os dados do webhook da Nexgy e prepara os textos da nota.
Cliente: ecom | Workflow de UC 1953438740, action 1 | Secret: ACCESS_TOKEN_HUBSPOT
Entradas: campos do evento da Nexgy (dataconsumerid obrigatório; name, dataphase e os demais data*).
Saídas: card_uc_atualizado_id, houve_observacao (Observação, Pendência ou Não), nexgy_content, nexgy_author_name,
  nexgy_occurred_at, nexgy_pendencies (textos), houve_erro (booleano: a UC não foi atualizada por completo) e
  reason (texto), que começa com UPDATED, NO_CHANGES, NOT_FOUND, PARTIAL ou FAILED.
"""
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import requests

UC_URL = "https://api.hubapi.com/crm/v3/objects/2-28158895"
TIME_BUDGET_SECONDS = 17  # a action é encerrada pelo HubSpot aos 20 segundos
REQUEST_TIMEOUT_SECONDS = 5
RETRY_WAIT_SECONDS = 1
BRASILIA_TIMEZONE = timezone(timedelta(hours=-3))

LOST_STAGE_ID = "175485234"
LOST_EVENTS = {"migration.lost", "migration.deleted"}
STAGE_ID_BY_PHASE = {
    "envio_para_migracao": "1366354025",
    "envio_da_documentacao": "1366354026",
    "envio_de_documentacao": "1366354026",
    "mapeamento_da_medicao": "1366354489",
    "mapeamento_de_medicao": "1366354489",
    "adequacao_smf": "1366354493",
    "cadastro_da_medicao": "1366354490",
    "cadastro_de_medicao": "1366354490",
    "aguardando_efetivacao_da_migracao": "1366354491",
    "aguardando_efetivacao_de_migracao": "1366354491",
    "finalizacao": "1366354491",
    "aguardando_troca_de_representacao": "1366354492",
    "aguardando_troca_da_representacao": "1366354492",
    "troca_de_representacao_varejista": "1366354492",
    "aprovado": "1061105420",
    "aprovada": "1061105420",
    "ativado": "1061105420",
}

PROPERTY_BY_INPUT = {
    "dataassetacronym": "sigla_do_ativo",
    "datacceeagentcode": "codigoagenteconcessionariaunidadeconsumidora",
    "datacceeccvid": "codigo_contrato_ccv",
    "datacceemigrationid": "id_migracao_simplificada",
    "datacceeprofilecode": "codigo_do_perfil_de_energia",
    "dataconcludedat": "data_prevista_final_migracao",
    "dataconsumerassetcode": "codigo_do_ativo",
    "dataconsumercompanyname": "pseudonimo",
    "dataconsumerdocument": "cnpj",
    "datacontractedvolume": "consumo_mwm",
    "datadatesendletter": "data_envio_da_carta",
    "dataenergytype": "tipo_de_energia_contratada",
    "datainspectiondate": "data_vistoria",
    "datainspectionresult": "resultado_vistoria",
    "datalocationopinioncode": "codigo_parecer_localizacao",
    "datamigratesat": "data_prevista_final_migracao",  # se vier junto com dataconcludedat, vale esta
    "datasmfinstallationdate": "data_instalacao_smf",
    "datastartsupplyat": "inicio_do_fornecimento_servico",
    "datatype": "tipo_de_migracao",
    "datavalidatedmapping": "mapeamento_validado",
}
# Data e hora usa 03:00 UTC, meia-noite em Brasília. Data pura exige 00:00 UTC.
TIME_SUFFIX_BY_PROPERTY = {
    "data_vistoria": "T03:00:00.000Z",
    "data_prevista_final_migracao": "T03:00:00.000Z",
    "data_instalacao_smf": "T03:00:00.000Z",
    "data_envio_da_carta": "T00:00:00.000Z",
    "inicio_do_fornecimento_servico": "T00:00:00.000Z",
}
OPTIONS_BY_PROPERTY = {
    "tipo_de_energia_contratada": {
        "incentivada 0 - i0": "I0", "i0": "I0",
        "incentivada 5 - i5": "I5", "i5": "I5",
        "incentivada 8 - i8": "I8", "i8": "I8",
        "incentivada 100 - i1": "I1", "i1": "I1",
        "convencional": "CONVENCIONAL",
    },
    "tipo_de_migracao": {
        "varejo": "varejo",
        "varejo api": "varejo_api",
        "atacado": "atacado",
        "troca de representacao": "troca_de_representante",
        "troca de representacao api": "troca_de_representante_api",
    },
    "resultado_vistoria": {"aprovado": "Aprovado", "reprovado": "Reprovado"},
}


def to_text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(value).strip()


def normalize_text(text):
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(character for character in decomposed if not unicodedata.combining(character))


def format_date(text, time_suffix):
    iso_match = re.match(r"(\d{4})-(\d{2})-(\d{2})", text)
    if iso_match:
        return "-".join(iso_match.groups()) + time_suffix
    brazilian_match = re.match(r"(\d{2})/(\d{2})/(\d{4})", text)
    if brazilian_match:
        return "-".join(reversed(brazilian_match.groups())) + time_suffix
    return text


def format_occurred_at(text):
    try:
        if not text:
            moment = datetime.now(timezone.utc)
        elif text.isdigit():
            moment = datetime.fromtimestamp(int(text) / 1000, timezone.utc)
        else:
            moment = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(BRASILIA_TIMEZONE).strftime("%d/%m/%Y - %H:%M")
    except (ValueError, OverflowError, OSError):
        return text


def resolve_stage_id(event_name, phase):
    if event_name.lower() in LOST_EVENTS:
        return LOST_STAGE_ID
    stage_id = STAGE_ID_BY_PHASE.get(re.sub(r"\s+", "_", normalize_text(phase)))
    if phase and not stage_id:
        print(f"Fase '{phase}' sem etapa equivalente no HubSpot, card não movido")
    return stage_id


def build_properties(inputs):
    properties = {}
    stage_id = resolve_stage_id(inputs.get("name", ""), inputs.get("dataphase", ""))
    if stage_id:
        properties["hs_pipeline_stage"] = stage_id

    for input_name, property_name in PROPERTY_BY_INPUT.items():
        value = inputs.get(input_name)
        if not value:
            continue
        if property_name in OPTIONS_BY_PROPERTY:
            option_key = normalize_text(value)
            option = OPTIONS_BY_PROPERTY[property_name].get(option_key)
            if not option and property_name == "tipo_de_migracao":
                continue  # datatype também traz o tipo do comentário (ex.: ccee), que não é tipo de migração
            value = option or re.sub(r"\s+", "_", option_key)
        elif property_name in TIME_SUFFIX_BY_PROPERTY:
            value = format_date(value, TIME_SUFFIX_BY_PROPERTY[property_name])
        properties[property_name] = value
    return properties


def build_note_outputs(inputs):
    content = inputs.get("datacontent", "")
    pendencies = inputs.get("datapendencies", "")
    return {
        "houve_observacao": "Observação" if content else "Pendência" if pendencies else "Não",
        "nexgy_content": content,
        "nexgy_author_name": inputs.get("dataownername") or inputs.get("actorname") or "Sistema/Não Informado",
        "nexgy_occurred_at": format_occurred_at(inputs.get("occurredat", "")),
        "nexgy_pendencies": pendencies,
    }


def call_hubspot(method, url, body, hubspot_token, deadline):
    for is_last_attempt in (False, True):
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds < 1:
            raise TimeoutError("sem tempo para concluir dentro do limite da action")
        try:
            response = requests.request(
                method, url, json=body,
                headers={"Authorization": f"Bearer {hubspot_token}"},
                timeout=min(REQUEST_TIMEOUT_SECONDS, remaining_seconds),
            )
            if is_last_attempt or (response.status_code != 429 and response.status_code < 500):
                return response
        except (requests.ConnectionError, requests.Timeout):
            if is_last_attempt:
                raise
        time.sleep(RETRY_WAIT_SECONDS)


def raise_if_failed(response):
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")


def find_uc_id(nexgy_uc_id, hubspot_token, deadline):
    body = {
        "filterGroups": [{"filters": [{"propertyName": "nexgy_uc_id", "operator": "EQ", "value": nexgy_uc_id}]}],
        "limit": 1,
    }
    response = call_hubspot("POST", f"{UC_URL}/search", body, hubspot_token, deadline)
    raise_if_failed(response)
    results = response.json().get("results") or []
    return results[0]["id"] if results else ""


def update_uc(uc_id, properties, hubspot_token, deadline):
    # Devolve os nomes das propriedades que não foram gravadas.
    uc_url = f"{UC_URL}/{uc_id}"
    response = call_hubspot("PATCH", uc_url, {"properties": properties}, hubspot_token, deadline)
    if response.status_code != 400:
        raise_if_failed(response)
        return []

    # Um valor inválido derruba o envio inteiro: grava uma a uma para salvar as demais.
    print("Envio único recusado, gravando uma propriedade por vez")
    failed_properties = []
    for property_name, value in properties.items():
        try:
            body = {"properties": {property_name: value}}
            raise_if_failed(call_hubspot("PATCH", uc_url, body, hubspot_token, deadline))
        except Exception as error:
            print(f"Falha ao gravar {property_name}: {type(error).__name__}: {error}")
            failed_properties.append(property_name)
    return failed_properties


def main(event):
    deadline = time.monotonic() + TIME_BUDGET_SECONDS
    input_fields = (event or {}).get("inputFields") or {}
    inputs = {name.lower().strip(): to_text(value) for name, value in input_fields.items()}
    note_outputs = build_note_outputs(inputs)
    uc_id = ""
    has_error = False
    try:
        nexgy_uc_id = inputs.get("dataconsumerid")
        if not nexgy_uc_id:
            raise ValueError("faltando dataconsumerid")

        hubspot_token = os.environ["ACCESS_TOKEN_HUBSPOT"]
        uc_id = find_uc_id(nexgy_uc_id, hubspot_token, deadline)
        properties = build_properties(inputs)
        if not uc_id:
            note_outputs["houve_observacao"] = "Não"  # sem UC atualizada, o workflow não cria nota
            reason = f"NOT_FOUND | nenhuma UC com nexgy_uc_id {nexgy_uc_id}"
        elif not properties:
            reason = f"NO_CHANGES | evento sem dados para a UC {uc_id}"
        else:
            failed_properties = update_uc(uc_id, properties, hubspot_token, deadline)
            has_error = bool(failed_properties)
            if has_error:
                reason = f"PARTIAL | UC {uc_id}, não gravadas: {', '.join(failed_properties)}"
            else:
                reason = f"UPDATED | UC {uc_id}: {', '.join(properties)}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(reason)  # só nomes de propriedades, nunca os valores nem o token
    return {"outputFields": {
        "card_uc_atualizado_id": uc_id, **note_outputs, "houve_erro": has_error, "reason": reason,
    }}
