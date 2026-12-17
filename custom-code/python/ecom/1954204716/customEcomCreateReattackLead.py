"""
Cria o Lead de reataque: copia as propriedades preenchidas do Lead desqualificado para um Lead novo na etapa
Agendamento de Reunião do mesmo pipeline, e copia as associações com contatos, empresas e UCs.
Cliente: ecom | Workflow de Lead 1954204716, action 10 | Secret: REATAQUE_LEADS
Entradas: hs_pipeline, reataque_ciclo, reataque_id_cadeia, reataque_id_origem e registro_de_teste.
Saídas: idNovoLead (texto, vazio se o Lead não foi criado), houve_erro (booleano: o Lead novo não foi criado) e
  reason (texto), que começa com CREATED, PARTIAL (criado, mas alguma associação falhou), SKIPPED (regra do
  reataque impediu) ou FAILED. PARTIAL não é erro: o Lead existe e o fluxo precisa registrar o ID dele.
"""
import os
import time

import requests

API_URL = "https://api.hubapi.com"
LEAD_OBJECT = "2-20848482"
# Pipeline: (etapa Agendamento de Reunião, etapa Desqualificado)
STAGES_BY_PIPELINE = {
    "66372696": ("1159900841", "129894573"),   # Pré-vendas - Inbound
    "153172021": ("258365095", "258365098"),   # Lead Parceiro
    "790861148": ("1157154064", "1157221212"),  # Pré Vendas - Outbound
}
ASSOCIATED_OBJECTS = {"0-1": "contatos", "0-2": "empresas", "2-28158895": "UCs"}
REATTACK_LIMIT = 2
CANCELLED_SITUATIONS = ("cancelado_manual", "cancelado_automatico")
# IDs de sistema e campos de reataque do ciclo anterior: nunca copiados. Os de reataque da cadeia são recalculados.
EXCLUDED_PROPERTIES = {
    "hs_object_id", "hs_createdate", "hs_lastmodifieddate", "createdate", "lastmodifieddate",
    "hs_created_by_user_id", "hs_updated_by_user_id", "hs_all_owner_ids", "hs_user_ids_of_all_owners",
    "hs_merged_object_ids", "hs_all_accessible_team_ids", "hs_all_team_ids", "hs_unique_creation_key",
    "hs_was_imported", "hs_object_source", "hs_object_source_id", "hs_object_source_label",
    "hs_object_source_detail_1", "hs_object_source_detail_2", "hs_object_source_detail_3", "hs_read_only",
    "hs_pipeline", "hs_pipeline_stage", "reataque_eh_reataque", "reataque_ciclo", "reataque_id_origem",
    "reataque_id_cadeia", "reataque_id_anterior", "reataque_situacao", "reataque_deseja", "reataque_previsao",
    "reataque_data", "reataque_motivo", "reataque_tipo", "reataque_pipeline_criacao", "reataque_etapa_criacao",
    "reataque_chave_idempotencia", "reataque_id_solicitacao", "reataque_programado_em", "reataque_programado_por",
    "reataque_cancelado_em", "reataque_cancelado_por", "reataque_motivo_cancelamento",
    "reataque_origem_cancelamento", "reataque_historico", "reataque_ultimo_erro", "reataque_realizados",
    "reataque_id_registro_criado", "reataque_criado_em", "reataque_id_causador_cancelamento",
    "reataque_desqualificado_em",
}
# A action é encerrada aos 20 segundos; as associações só começam se ainda houver folga.
TOTAL_BUDGET_SECONDS = 18
ASSOCIATIONS_CUTOFF_SECONDS = 14
TIMEOUT_SECONDS = (3, 6)
RETRY_WAIT_SECONDS = 1


class SkipReattack(Exception):
    pass


def hubspot_request(method, path, deadline, can_repeat=True, **options):
    headers = {"Authorization": f"Bearer {os.environ['REATAQUE_LEADS']}"}
    for is_last_attempt in (False, True):
        read_timeout = min(TIMEOUT_SECONDS[1], max(1, deadline - time.monotonic()))
        try:
            response = requests.request(
                method, f"{API_URL}{path}", headers=headers, timeout=(TIMEOUT_SECONDS[0], read_timeout), **options
            )
            if response.ok:
                return response.json() if response.content else {}
            failure = f"HubSpot HTTP {response.status_code} em {method} {path.split('?')[0]}"
            # Criar o Lead não é repetível: só tenta de novo quando o HubSpot com certeza não criou (429).
            can_retry = response.status_code == 429 or (can_repeat and response.status_code >= 500)
        except requests.ConnectTimeout:
            failure, can_retry = f"HubSpot sem conexão em {method}", True
        except (requests.ConnectionError, requests.Timeout) as error:
            failure, can_retry = f"HubSpot {type(error).__name__} em {method}", can_repeat
        if is_last_attempt or not can_retry or deadline - time.monotonic() < RETRY_WAIT_SECONDS + 2:
            raise RuntimeError(failure)
        print(f"{failure}, nova tentativa")
        time.sleep(RETRY_WAIT_SECONDS)


def read_original_lead(lead_id, deadline):
    schema = hubspot_request("GET", f"/crm/v3/properties/{LEAD_OBJECT}", deadline).get("results") or []
    if not schema:
        raise RuntimeError("HubSpot não devolveu as propriedades do objeto Lead")
    read_only = {
        prop["name"] for prop in schema
        if (prop.get("modificationMetadata") or {}).get("readOnlyValue") or prop.get("calculated")
    }
    # batch/read leva a lista de propriedades no corpo: na URL, centenas de nomes passariam do limite.
    batch = hubspot_request(
        "POST", f"/crm/v3/objects/{LEAD_OBJECT}/batch/read", deadline,
        json={"inputs": [{"id": lead_id}], "properties": [prop["name"] for prop in schema]},
    )
    results = batch.get("results") or []
    if not results:
        raise RuntimeError(f"Lead {lead_id} não encontrado")
    return results[0].get("properties") or {}, read_only


def build_new_lead(original, read_only, input_fields, lead_id):
    pipeline = str(input_fields.get("hs_pipeline") or "")
    if pipeline not in STAGES_BY_PIPELINE:
        # Erro de configuração, não regra do reataque: o pipeline precisa entrar em STAGES_BY_PIPELINE.
        raise ValueError(f"pipeline {pipeline or 'vazio'} sem etapa de reataque mapeada")
    meeting_stage, disqualified_stage = STAGES_BY_PIPELINE[pipeline]
    current_cycle = int(str(input_fields.get("reataque_ciclo") or "0").strip() or 0)
    if current_cycle + 1 > REATTACK_LIMIT:
        raise SkipReattack(f"limite de {REATTACK_LIMIT} reataques atingido")
    if original.get("hs_pipeline_stage") != disqualified_stage:
        raise SkipReattack("Lead não está mais em Desqualificado")
    if original.get("reataque_situacao") in CANCELLED_SITUATIONS:
        raise SkipReattack(f"reataque cancelado ({original['reataque_situacao']})")

    # No ciclo 0 o Lead é a origem da cadeia; num reataque, herda origem e cadeia.
    first_cycle = current_cycle == 0
    origin_id = lead_id if first_cycle else str(input_fields.get("reataque_id_origem") or lead_id)
    chain_id = lead_id if first_cycle else str(input_fields.get("reataque_id_cadeia") or lead_id)
    properties = {
        name: value for name, value in original.items()
        if name not in EXCLUDED_PROPERTIES and name not in read_only and value not in (None, "")
    }
    properties.update({
        "hs_pipeline": pipeline,
        "hs_pipeline_stage": meeting_stage,
        "reataque_eh_reataque": "true",
        "reataque_ciclo": str(current_cycle + 1),
        "reataque_id_origem": origin_id,
        "reataque_id_cadeia": chain_id if chain_id.startswith("LEAD-") else f"LEAD-{chain_id}",  # formato da tela
        "reataque_id_anterior": lead_id,
        "reataque_situacao": "nenhuma",
    })
    if input_fields.get("registro_de_teste"):
        properties["registro_de_teste"] = input_fields["registro_de_teste"]
    return properties


def copy_associations(original_id, new_id, deadline):
    failures, copied = [], 0
    for object_type, label in ASSOCIATED_OBJECTS.items():
        if time.monotonic() > deadline - (TOTAL_BUDGET_SECONDS - ASSOCIATIONS_CUTOFF_SECONDS):
            failures.append(f"{label}: sem tempo na action")
            continue
        try:
            path = f"/crm/v4/objects/{LEAD_OBJECT}/{original_id}/associations/{object_type}"
            records = hubspot_request("GET", path, deadline).get("results") or []
            if not records:
                continue
            # Associar de novo o mesmo par não duplica, então as gravações em lote podem ser repetidas.
            typed, untyped = [], []
            for record in records:
                pair = {"from": {"id": new_id}, "to": {"id": str(record["toObjectId"])}}
                kinds = [
                    {"associationCategory": kind["category"], "associationTypeId": kind["typeId"]}
                    for kind in record.get("associationTypes") or []
                ]
                (typed if kinds else untyped).append({**pair, "types": kinds} if kinds else pair)
            batch_path = f"/crm/v4/associations/{LEAD_OBJECT}/{object_type}/batch"
            if typed:
                hubspot_request("POST", f"{batch_path}/create", deadline, json={"inputs": typed})
            if untyped:
                hubspot_request("POST", f"{batch_path}/associate/default", deadline, json={"inputs": untyped})
            copied += len(records)
        except Exception as error:
            failures.append(f"{label}: {error}")
    return copied, failures


def main(event):
    deadline = time.monotonic() + TOTAL_BUDGET_SECONDS
    lead_id = str((event.get("object") or {}).get("objectId") or "")
    input_fields = event.get("inputFields") or {}
    new_lead_id = ""
    has_error = False
    try:
        if not lead_id:
            raise ValueError("evento sem o ID do Lead")
        original, read_only = read_original_lead(lead_id, deadline)
        properties = build_new_lead(original, read_only, input_fields, lead_id)
        created = hubspot_request(
            "POST", f"/crm/v3/objects/{LEAD_OBJECT}", deadline, can_repeat=False, json={"properties": properties}
        )
        new_lead_id = str(created.get("id") or "")
        if not new_lead_id:
            raise RuntimeError("HubSpot criou o Lead sem devolver o ID")
        copied, failures = copy_associations(lead_id, new_lead_id, deadline)
        if failures:
            reason = f"PARTIAL | Lead {new_lead_id} criado, {copied} associações copiadas, falhas: {'; '.join(failures)}"
        else:
            reason = f"CREATED | Lead {new_lead_id} criado com {len(properties)} propriedades e {copied} associações"
    except SkipReattack as skip:
        has_error = True
        reason = f"SKIPPED | {skip}"
    except Exception as error:
        has_error = True
        reason = f"FAILED | {type(error).__name__}: {error}"

    print(f"Lead {lead_id}: {reason}"[:1000])  # nunca registrar o token nem os valores das propriedades
    return {"outputFields": {"idNovoLead": new_lead_id, "houve_erro": has_error, "reason": reason[:1000]}}
