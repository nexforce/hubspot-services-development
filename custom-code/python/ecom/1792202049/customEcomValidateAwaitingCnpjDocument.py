"""
Script: valida o documento do parceiro e informa se é CPF, CNPJ válido ou CNPJ inválido.
Cliente: ecom | Workflow: 1792202049 (lista de workflows em ../sumario.md). Action 19, única action de código.
Contexto: custom code action de workflow do HubSpot (Python), workflow de parceiro (objeto personalizado
2-28091991). Roda quando o parceiro está na etapa Aguardando CNPJ e de novo quando a propriedade cnpj muda.
Regra: confere o formato e, no CNPJ, os dois dígitos verificadores. Não consulta a situação na Receita.
- CPF: 11 números. Os dígitos não são conferidos, porque nesta etapa todo CPF precisa ser trocado por um CNPJ.
- CNPJ: 12 letras ou números e 2 números no fim. Só com números e 13 dígitos, completa o zero inicial.
- Ponto, traço, barra e espaço são ignorados. CNPJ com todos os caracteres iguais é inválido.
Entradas (input fields; cadastre na action com estes nomes):
- Documento: a propriedade cnpj do parceiro (CPF ou CNPJ do Parceiro).
Saídas (cadastre na action com estes tipos):
- Resultado (texto): CPF, CNPJ_valido ou CNPJ_invalido. CNPJ_invalido vale também para documento vazio ou
  incompleto. A ramificação compara esses textos: mudar aqui exige mudar lá.
Secret usada: nenhuma; a action não chama nenhuma API.
Logs: registram só o tamanho do documento e o resultado, nunca o número.
"""
import re

CNPJ_FIRST_DIGIT_WEIGHTS = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
CNPJ_SECOND_DIGIT_WEIGHTS = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)


def log(function_name, message):
    print(f"[{function_name}] {message}")


def calculate_check_digit(base, weights):
    # O valor de cada caractere é o código ASCII menos 48: os números valem eles mesmos e o A vale 17.
    weighted_sum = sum((ord(character) - 48) * weight for character, weight in zip(base, weights))
    remainder = weighted_sum % 11
    return str(0 if remainder < 2 else 11 - remainder)


def has_valid_check_digits(document):
    if len(set(document)) == 1:
        return False
    base = document[:-2]
    first_digit = calculate_check_digit(base, CNPJ_FIRST_DIGIT_WEIGHTS)
    second_digit = calculate_check_digit(base + first_digit, CNPJ_SECOND_DIGIT_WEIGHTS)
    return document[-2:] == first_digit + second_digit


def validate_document(raw_document):
    function_name = "validate_document"
    document = re.sub(r"[.\-/\s]", "", str(raw_document or ""))
    log(function_name, f"documento com {len(document)} caracteres, sem pontuação")

    if re.fullmatch(r"[0-9]{11}", document):
        return "CPF"

    if re.fullmatch(r"[0-9]{13}", document):
        log(function_name, "CNPJ com 13 dígitos, completado com o zero inicial")
        document = document.zfill(14)

    if re.fullmatch(r"[A-Za-z0-9]{12}[0-9]{2}", document) and has_valid_check_digits(document.upper()):
        return "CNPJ_valido"

    return "CNPJ_invalido"


def main(event):
    input_fields = (event or {}).get("inputFields") or {}
    result = validate_document(input_fields.get("Documento"))
    log("main", f"fim: {result}")
    return {"outputFields": {"Resultado": result}}
