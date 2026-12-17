"""
Busca o telefone da empresa pelo CNPJ do contato: primeiro na ReceitaWS, depois na BrasilAPI. Sem secret.
Cliente: ecom | Workflow de contato 1954268080, action 1, seguida da action que grava telefone em phone
Entradas: cnpj e phone (telefone atual do contato).
Saídas: telefone (texto: o novo no formato +55, ou o atual quando não houver novo, para a gravação seguinte
  nunca apagar o telefone), houve_erro (booleano: nenhuma das duas APIs respondeu) e reason (texto),
  que começa com FOUND, NOT_FOUND, SKIPPED ou FAILED.
"""
import re

import requests

RECEITAWS_URL = "https://receitaws.com.br/v1/cnpj"
BRASILAPI_URL = "https://brasilapi.com.br/api/cnpj/v1"
HEADERS = {"User-Agent": "HubSpot-Custom-Code-Nexforce"}
# Duas consultas de até 8 segundos cabem no limite de 20 segundos da action.
TIMEOUT_SECONDS = (3, 5)


def fetch_company(url):
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS)
    if not response.ok:
        raise requests.HTTPError(response=response)
    company = response.json()
    # A ReceitaWS devolve 200 com status ERROR para CNPJ inválido ou não encontrado.
    if not isinstance(company, dict) or company.get("status") == "ERROR":
        raise ValueError(str((company or {}).get("message") or "resposta sem dados")[:120])
    return company


def format_phone(raw_phone):
    # A ReceitaWS pode trazer vários números separados por "/": usa o primeiro.
    digits = re.sub(r"\D", "", str(raw_phone or "").split("/")[0])
    if len(digits) < 10:
        return ""
    has_country_code = digits.startswith("55") and len(digits) > 11
    return f"+{digits}" if has_country_code else f"+55{digits}"


def main(event):
    input_fields = event.get("inputFields") or {}
    current_phone = str(input_fields.get("phone") or "")
    cnpj = re.sub(r"\D", "", str(input_fields.get("cnpj") or ""))
    phone = ""
    has_error = False
    if len(cnpj) != 14:
        reason = "SKIPPED | contato sem CNPJ válido"
    else:
        # A ordem é a prioridade: a ReceitaWS vale mais, a BrasilAPI preenche quando ela não tem telefone.
        sources = (
            ("ReceitaWS", f"{RECEITAWS_URL}/{cnpj}", "telefone"),
            ("BrasilAPI", f"{BRASILAPI_URL}/{cnpj}", "ddd_telefone_1"),
        )
        failures = []
        any_source_answered = False
        for source_name, url, phone_field in sources:
            try:
                phone = format_phone(fetch_company(url).get(phone_field))
            except requests.HTTPError as error:
                status_code = error.response.status_code
                # 400 e 404: a API respondeu que o CNPJ é inválido ou não existe.
                any_source_answered = any_source_answered or status_code in (400, 404)
                failures.append(f"{source_name} HTTP {status_code}")
                continue
            except ValueError as error:
                any_source_answered = True
                failures.append(f"{source_name} sem dados: {error}")
                continue
            except Exception as error:
                failures.append(f"{source_name} {type(error).__name__}")
                continue
            any_source_answered = True
            if phone:
                reason = f"FOUND | telefone da {source_name}"
                break
            failures.append(f"{source_name} sem telefone")
        else:
            # Uma API que respondeu sem o telefone ou sem o CNPJ não é erro: o dado só não existe lá.
            has_error = not any_source_answered
            status = "FAILED" if has_error else "NOT_FOUND"
            reason = f"{status} | {'; '.join(failures)}"

    print(reason)  # nunca registrar o telefone
    return {"outputFields": {"telefone": phone or current_phone, "houve_erro": has_error, "reason": reason}}
