"""
Script: valida o CPF ou CNPJ do parceiro e devolve o tipo do documento e se ele é válido.
Cliente: ecom | Workflow: 1952476256 (lista de workflows em ../sumario.md). Action 19, única action de código.
Contexto: custom code action de workflow do HubSpot (Python 3.14), workflow de parceiro (objeto personalizado
2-28091991). Roda quando o parceiro está na etapa Validação Inicial e tem contato associado. A ramificação
seguinte usa a saída Resultado para avisar o responsável e mover o parceiro de etapa.
Regra: confere o formato e os dois dígitos verificadores. Não consulta a situação cadastral na Receita.
- CPF: 11 números.
- CNPJ: 14 caracteres, sendo 12 letras ou números e 2 números no fim (aceita o CNPJ alfanumérico).
- CNPJ só com números e 13 dígitos: completa com o zero inicial que faltou.
- Ponto, traço, barra e espaço são ignorados. Documento com todos os caracteres iguais é inválido.
Entradas (input fields; cadastre na action com estes nomes):
- Documento: a propriedade cnpj do parceiro (CPF ou CNPJ do Parceiro).
Saídas (cadastre na action com estes tipos):
- Resultado (texto): CPF_valido, CPF_invalido, CNPJ_valido, CNPJ_invalido ou Documento_invalido. O último vale
  para documento vazio ou com tamanho que não é de CPF nem de CNPJ. A ramificação compara esses textos: mudar
  um deles aqui exige mudar lá.
Secret usada: nenhuma; a action não chama nenhuma API.
Origem: a action já era Python no portal. Esta versão mantém os mesmos resultados, com nomes descritivos e
logs. A única diferença é que um evento sem input fields devolve Documento_invalido, em vez de interromper.
Logs: registram só o tamanho do documento e o resultado, nunca o número.
"""
import re

CPF_LENGTH = 11
CNPJ_LENGTH = 14
CPF_FIRST_DIGIT_WEIGHTS = range(10, 1, -1)
CPF_SECOND_DIGIT_WEIGHTS = range(11, 1, -1)
CNPJ_FIRST_DIGIT_WEIGHTS = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
CNPJ_SECOND_DIGIT_WEIGHTS = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)


def log(function_name, message):
    print(f"[{function_name}] {message}")


def calculate_check_digit(base, weights):
    # O valor de cada caractere é o código ASCII menos 48: os números valem eles mesmos e o A vale 17.
    weighted_sum = sum((ord(character) - 48) * weight for character, weight in zip(base, weights))
    remainder = weighted_sum % 11
    return str(0 if remainder < 2 else 11 - remainder)


def has_valid_check_digits(document, first_digit_weights, second_digit_weights):
    if len(set(document)) == 1:
        return False
    base = document[:-2]
    first_digit = calculate_check_digit(base, first_digit_weights)
    second_digit = calculate_check_digit(base + first_digit, second_digit_weights)
    return document[-2:] == first_digit + second_digit


def clean_document(raw_document):
    document = re.sub(r"[.\-/\s]", "", raw_document.strip(), flags=re.ASCII)
    if re.fullmatch(r"[0-9]{13}", document):
        log("clean_document", "CNPJ com 13 dígitos, completado com o zero inicial")
        document = document.zfill(CNPJ_LENGTH)
    return document


def validate_document(raw_document):
    function_name = "validate_document"
    if not isinstance(raw_document, str):
        log(function_name, "documento ausente")
        return "Documento_invalido"

    document = clean_document(raw_document)
    log(function_name, f"documento com {len(document)} caracteres, sem pontuação")

    if len(document) == CPF_LENGTH:
        is_valid = bool(re.fullmatch(r"[0-9]{11}", document)) and has_valid_check_digits(
            document, CPF_FIRST_DIGIT_WEIGHTS, CPF_SECOND_DIGIT_WEIGHTS
        )
        return "CPF_valido" if is_valid else "CPF_invalido"

    if len(document) == CNPJ_LENGTH:
        # O formato é conferido antes de passar para maiúsculas, para não aceitar letras fora do ASCII.
        is_valid = bool(re.fullmatch(r"[A-Za-z0-9]{12}[0-9]{2}", document)) and has_valid_check_digits(
            document.upper(), CNPJ_FIRST_DIGIT_WEIGHTS, CNPJ_SECOND_DIGIT_WEIGHTS
        )
        return "CNPJ_valido" if is_valid else "CNPJ_invalido"

    return "Documento_invalido"


def main(event):
    function_name = "main"
    log(function_name, "início")
    input_fields = (event or {}).get("inputFields") or {}
    result = validate_document(input_fields.get("Documento"))
    log(function_name, f"fim: {result}")
    return {"outputFields": {"Resultado": result}}
