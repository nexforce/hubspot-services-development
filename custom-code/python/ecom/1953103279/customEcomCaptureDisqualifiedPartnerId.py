"""
Guarda o ID do parceiro desqualificado antes de o workflow criar o parceiro novo, para a nota citar o registro anterior.
Cliente: ecom | Workflow de contato 1953103279, action 69 | Secret: nenhuma
Entrada: hs_object_id, o ID do Parceiro associado ao contato criado por último.
Saída: unqualifiedId (texto), vazia quando o ID não chega.
"""


def main(event):
    input_fields = (event or {}).get("inputFields") or {}
    disqualified_partner_id = str(input_fields.get("hs_object_id") or "").strip()
    print(f"Parceiro desqualificado: {disqualified_partner_id or 'ID não recebido'}")
    return {"outputFields": {"unqualifiedId": disqualified_partner_id}}
