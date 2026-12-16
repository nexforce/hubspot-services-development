"""
Busca os dados da distribuidora de energia pelo CNPJ, em uma tabela fixa, para preencher a Unidade Consumidora (UC).
Cliente: ecom | Workflow de UC 1953442988, action 1 | Secret: nenhuma
Entrada: cnpj_da_distribuidora (com ou sem pontuação).
Saídas: distributorName, concessionaireCode, codCce, thundersId (textos, vazios quando a distribuidora não tem o dado),
  houve_erro (booleano: CNPJ vazio ou fora da tabela) e reason (texto), que começa com FOUND, NO_CNPJ ou NOT_FOUND.
"""
import re

# CNPJ: (distributorName, concessionaireCode, codCce, thundersId)
DISTRIBUTORS_BY_CNPJ = {
    "02341467000120": ("AMAZONAS", "2", "2562", "122"),
    "86439510000185": ("ANITA GARIBALDI", "75", "50024", "79834609-8ee8-46e7-8cc4-3799bcdfb8e2"),
    "30460297000139": ("CASTRO", "103", "", "8a5728ee-48b8-4b48-9368-a6402b6b176a"),
    "05965546000109": ("CEA", "7", "4092", "125"),
    "07522669000192": ("CEB", "9", "1571", "108"),
    "60196987000193": ("CEDRAP", "89", "50120", "dffa3b02-fdc1-4dc8-a9e5-b85bbe9b802b"),
    "08467115000100": ("CEEE", "10", "1970", "119"),
    "86444163000189": ("CEGERO", "104", "14676", "fc6a7923-d60b-409a-9d55-ec4c5b5f08e8"),
    "08336783000190": ("CELESC", "11", "1936", "100"),
    "87776043000141": ("CELETRO", "105", "", "fad27e4d-863e-404e-b2fd-faca6212e4b0"),
    "10835932000108": ("CELPE", "14", "17", "82"),
    "06981180000116": ("CEMIG", "18", "1141", "73"),
    "06981176000158": ("CEMIG", "18", "1140", "73"),
    "45955360000185": ("CEMIG SIM", "", "", "73"),
    "52777034000190": ("CEMIRIM", "106", "76221", "921cc6bc-5c10-4650-bdc6-20353cb2c003"),
    "78274610000170": ("CEPRAG", "90", "49905", "9a582bee-b3c1-432e-bc6d-9a427957bc7c"),
    "09364804000144": ("CERACA", "68", "", "6db35d31-8b50-40db-9306-dcb3c01ad207"),
    "28610236000169": ("CERAL", "107", "70372", ""),
    "10532365000110": ("CERAL", "77", "49998", ""),
    "86433042000131": ("CERBRANORTE", "67", "3007", "3216c510-1101-42a8-97fe-ccbae1561cbf"),
    "76879295000180": ("CERCAR", "", "16175", ""),
    "27707397000102": ("CERCI", "108", "", ""),
    "31465487000101": ("CERES", "80", "", ""),
    "97505838000179": ("CERFOX", "109", "69433", "8dbe0466-2f87-45a6-bed2-f433ea9445d0"),
    "01229747000189": ("CERGAPA", "91", "70370", "135"),
    "86449170000173": ("CERGRAL", "70", "49786", "0ae4f181-934b-4bfb-8ca2-05d1e9db698c"),
    "03747565000125": ("CERGRAND", "", "85030", ""),
    "87656989000174": ("CERILUZ", "92", "149", "9933d43d-7c57-42ad-8f20-49bbf7bffe03"),
    "50235449000107": ("CERIM", "87", "70369", "234a4dc7-b848-4e1e-8699-a61cc2bf2135"),
    "49606312000132": ("CERIPA", "86", "4115", "3a03428d-41c7-401d-8799-b329bb8c4a43"),
    "86533346000170": ("CERMOFUL", "94", "70358", "132"),
    "53176038000186": ("CERNHE", "79", "70366", ""),
    "76202779000190": ("CERPA", "", "", ""),
    "85318640000105": ("CERPALO", "69", "", "ef709fb1-ff39-43fc-89de-aafa2266b5c4"),
    "44560381000139": ("CERPRO", "83", "3747", ""),
    "46598678000119": ("CERRP", "78", "57740", ""),
    "11615872000180": ("CERSAD", "110", "", "30eb8e0a-ff95-4ac6-8142-5c0e0cfd2048"),
    "86512670000102": ("CERSUL", "72", "70365", "60647ab6-772a-426d-8cbf-0ac490fa4c7d"),
    "97839922000129": ("CERTAJA", "76", "4009", "b5e9fe99-aaae-4d7d-ad0d-addca4e4be64"),
    "09257558000121": ("CERTEL", "95", "8730", "283a5df6-9769-455a-9c3d-cb19242dc98b"),
    "98042963000152": ("CERTHIL", "111", "70371", "4d6d1e47-874d-42e5-8c97-49047551885d"),
    "76583962000182": ("CERTREL", "96", "", "e9190857-aabe-406a-b49e-4f05d820f42e"),
    "55188502000180": ("CERVAM", "112", "70363", "136"),
    "01377555000110": ("CHESP", "23", "9929", "116"),
    "75805895000130": ("COCEL", "27", "7905", "90"),
    "15139629000194": ("COELBA", "28", "30", "78"),
    "03487121000106": ("COESO", "", "", ""),
    "83646653000170": ("COOPERA", "73", "", "133"),
    "83647990000181": ("COOPERALIANÇA", "30", "7322", "106"),
    "86532348000145": ("COOPERCOCAL", "97", "50876", ""),
    "95824322000161": ("COOPERLUZ", "24", "2982", "d2eab7ed-2d79-49ba-bce4-f06e31be817e"),
    "88022918000182": ("COOPERNORTE", "114", "70245", "dd9c88d8-4843-4844-876d-e59a49d8b072"),
    "87462750000163": ("COOPERSUL", "115", "70244", "1c92eb76-86ad-431e-bd28-711046e3fd03"),
    "78829843000192": ("COOPERZEM", "116", "11849", "64b2d102-2d5a-4171-b178-846b68611832"),
    "86448057000173": ("COORSEL", "66", "14095", "e0e0fcb0-6636-43d7-8115-6f9ec975d899"),
    "04368898000106": ("COPEL", "31", "81", "91"),
    "90660754000160": ("COPREL", "99", "3551", "131"),
    "08324196000181": ("COSERN", "32", "33", "80"),
    "33050196000188": ("CPFL PAULISTA", "35", "34", "74"),
    "04172213000151": ("CPFL PIRATININGA", "36", "94", "118"),
    "53859112000169": ("CPFL SANTA CRUZ", "24", "63", "65"),
    "61116265000306": ("CPFL SANTA CRUZ", "24", "", ""),
    "53859112004407": ("CPFL SANTA CRUZ", "24", "", ""),
    "53859112004660": ("CPFL SANTA CRUZ", "24", "", ""),
    "91950261000128": ("CRELUZ", "100", "4014", "b1a71529-f2eb-44c9-a55d-2107f59d05e9"),
    "89435598000155": ("CRERAL", "101", "50000", "c9e1615c-9c04-4b87-afcb-f99b0a611186"),
    "95289500000100": ("DEMEI", "38", "7280", "93"),
    "23664303000104": ("DME", "39", "103", "120"),
    "28152650000171": ("EDP ES", "54", "55", "102"),
    "02302100000106": ("EDP SP", "4", "5", "117"),
    "86531175000140": ("EFLUL", "44", "1871", "107"),
    "02328280000197": ("ELEKTRO", "45", "46", "110"),
    "02328280000278": ("ELEKTRO", "45", "", ""),
    "88446034000155": ("ELETROCAR", "47", "10469", "94"),
    "07047251000170": ("ENEL CE", "29", "31", "79"),
    "01543032000104": ("ENEL GO", "12", "15", "115"),
    "33050071000158": ("ENEL RJ", "3", "24", "71"),
    "61695227000193": ("ENEL SP", "48", "49", "98"),
    "04065033000170": ("ENERGISA AC", "46", "2576", "127"),
    "08826596000195": ("ENERGISA BORBOREMA", "53", "", "70"),
    "19527639000158": ("ENERGISA MG", "50", "8", "87"),
    "19527639007837": ("ENERGISA MINAS RIO", "50", "", ""),
    "15413826000150": ("ENERGISA MS", "51", "52", "72"),
    "03467321000199": ("ENERGISA MT", "17", "20", "75"),
    "33249046000106": ("ENERGISA NOVA FRIBURGO", "50", "", "88"),
    "09095183000140": ("ENERGISA PB", "53", "68", "114"),
    "05914650000166": ("ENERGISA RO", "20", "2556", "126"),
    "13017462000163": ("ENERGISA SE", "55", "51", "81"),
    "07282377000120": ("ENERGISA SUL SUDESTE", "6", "2036", "83"),
    "07282377008104": ("ENERGISA SUL SUDESTE", "6", "", ""),
    "07282377007051": ("ENERGISA SUL SUDESTE", "6", "", ""),
    "25086034000171": ("ENERGISA TO", "15", "18", "97"),
    "12272084000100": ("EQUATORIAL AL", "8", "10", "111"),
    "06272793000184": ("EQUATORIAL MA", "16", "19", "112"),
    "04895728000180": ("EQUATORIAL PA", "13", "16", "101"),
    "06840748000189": ("EQUATORIAL PI", "19", "22", "113"),
    "91982348000187": ("HIDROPAN", "57", "2119", "95"),
    "83855973000130": ("IGUAÇU", "58", "146", "103"),
    "86301124000122": ("JOÃO CESA", "43", "", "105"),
    "60444437000146": ("LIGHT", "59", "64", "124"),
    "97081434000103": ("MISSÕES", "93", "59791", "12281e36-6187-408c-8fd9-c9780a047ae8"),
    "97578090000134": ("MUX", "60", "16405", "96"),
    "89889604000144": ("NOVA PALMA", "", "16424", "77"),
    "79850574000109": ("PACTO", "56", "16485", "109"),
    "02016439000138": ("RGE SUL", "1", "3", "89"),
    "02016440000162": ("RGE SUL", "1", "3", "89"),
    "02341470000144": ("RORAIMA", "5", "12512", "ce0eb4c5-bcf4-4b8a-b14f-b4ad34188e9c"),
    "27485069000109": ("SANTA MARIA", "49", "8469", "104"),
    "13255658000196": ("SULGIPE", "62", "10649", "128"),
}


def main(event):
    raw_cnpj = str((event.get("inputFields") or {}).get("cnpj_da_distribuidora") or "").strip()
    distributor = DISTRIBUTORS_BY_CNPJ.get(re.sub(r"\D", "", raw_cnpj))

    if distributor:
        reason = f"FOUND | {distributor[0]}"
    elif not raw_cnpj:
        reason = "NO_CNPJ | UC sem CNPJ da distribuidora"
    else:
        reason = f"NOT_FOUND | CNPJ {raw_cnpj[:30]} não está na tabela de distribuidoras"
    print(reason)

    distributor_name, concessionaire_code, cod_cce, thunders_id = distributor or ("", "", "", "")
    return {
        "outputFields": {
            "distributorName": distributor_name,
            "concessionaireCode": concessionaire_code,
            "codCce": cod_cce,
            "thundersId": thunders_id,
            "houve_erro": distributor is None,
            "reason": reason,
        }
    }
