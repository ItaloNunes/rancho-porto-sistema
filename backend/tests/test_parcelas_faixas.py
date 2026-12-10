"""Parcelas mensais em faixas de valor (10/12): ex. sem entrada e sem chave,
50 primeiras de R$ 800 e 50 seguintes de R$ 700 = R$ 75.000."""
from app.plano_pagamento import conferir_contrato, normalizar, resumo, validar

FP = {"a_vista": False, "renda": "8.000,00", "sinal_forma": "sem_entrada", "sem_entrada_modo": "valor_cheio",
      "valor_proposto": 75000, "confirma_valor_fora_tabela": True, "dividido_em_parcelas": 100,
      "parcelas_grupos": [{"qtd": 50, "valor": "800,00"}, {"qtd": 50, "valor": "700,00"}],
      "primeiro_mes": "2027-01-30", "confirmado": True}


def test_faixas_fecham_o_valor():
    fp = normalizar(FP)
    assert validar(fp, 75000, 74990) == []
    assert conferir_contrato(fp, 75000, None) == []
    assert resumo(fp) == "Sem entrada + 50x de R$ 800,00 + 50x de R$ 700,00"
    assert fp["valor_parcela"] == "800,00" and fp["dividido_em_parcelas"] == 100


def test_faixas_que_nao_fecham_sao_barradas():
    fp = normalizar({**FP, "valor_proposto": 74990})
    erros = validar(fp, 74990, 74990)
    assert any("50x de R$ 800,00 + 50x de R$ 700,00" in e for e in erros)


def test_contrato_porto_franco_lista_as_faixas():
    from datetime import date
    from app.documentos_gerados import preencher_contrato_porto_franco
    from .test_documentos import CLIENTE, CORRETOR, proposta, texto_docx
    lote = {"identificador": "LOTE 12 - QUADRA 14", "lote_numero": 12, "quadra": "14", "tamanho_m2": 200.0, "valor_total": 74990.0}
    t = texto_docx(preencher_contrato_porto_franco(proposta=proposta(normalizar(FP), lote), lote=lote, cliente=CLIENTE,
                                                   corretor=CORRETOR, valor_comissao=0, data_contrato=date(2026, 12, 10)))
    assert ("100 (cem) parcelas mensais e sucessivas, sendo as 50 (cinquenta) primeiras de R$ 800,00 (oitocentos reais) "
            "cada e as 50 (cinquenta) seguintes de R$ 700,00 (setecentos reais) cada") in t
