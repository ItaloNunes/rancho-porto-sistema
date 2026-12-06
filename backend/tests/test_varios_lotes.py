"""Vários lotes na mesma proposta/contrato (06/12): o texto do modelo não
muda -- só a lista dos lotes e as somas de área/valor. Vale pra todos os
empreendimentos; os lotes têm que ser do mesmo empreendimento."""

import io
import json
from datetime import date
from pathlib import Path

import docx
import pytest
from fastapi.testclient import TestClient

from app.documentos_gerados import (
    lote_para_documento,
    preencher_contrato_porto_franco,
    preencher_contrato_rancho_texas,
    preencher_contrato_riviera,
    preencher_contrato_rota_ventos,
    preencher_contrato_veneza,
)
from app.main import app
from app.routers import crm, reservas
from app.security import get_current_corretor

from .test_api_proposta import ADMIN, _SupabaseFalso, payload
from .test_documentos import CLIENTE, CORRETOR, FP_ROTA, LOTE_RIV, LOTE_ROTA, LOTE_VEN, fp_riviera, fp_veneza, proposta, texto_docx

SEED = Path(__file__).parent.parent / "seed" / "data"
MEM_PF = {(m["quadra"], m["lote_numero"]): m for m in json.load(open(SEED / "porto_franco_memorial.json", encoding="utf-8"))}
MEM_RT = {m["lote_numero"]: m for m in json.load(open(SEED / "rancho_texas_memorial.json", encoding="utf-8"))}


def _pf(q, n):
    return {"identificador": f"LOTE {n:02d} - QUADRA {q}", "lote_numero": n, "quadra": str(q), "tamanho_m2": 200.0,
            "valor_total": 89990.0}


def fp_total(total):
    entrada = round(total * 0.1, 2)
    parcela = round((total - entrada) / 100, 2)
    entrada = round(total - parcela * 100, 2)
    br = lambda v: f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")  # noqa: E731
    return {"a_vista": False, "renda": "20.000,00", "valor_proposto": total, "sinal": br(entrada), "sinal_forma": "unica",
            "sinal_meio": "pix", "sinal_vencimento": "2026-12-10", "dividido_em_parcelas": 100, "valor_parcela": br(parcela),
            "primeiro_mes": "2027-01-10", "vencimento": "10", "confirmado": True}


def test_porto_franco_lista_os_lotes_e_soma_area_e_preco():
    principal, a, b = _pf(6, 5), _pf(7, 5), _pf(8, 5)
    extras = [{**a, "memorial": MEM_PF[("7", 5)]}, {**b, "memorial": MEM_PF[("8", 5)]}]
    total = 3 * 89990.0
    bts = preencher_contrato_porto_franco(
        proposta=proposta(fp_total(total), principal), lote=principal, cliente=CLIENTE, corretor=CORRETOR,
        valor_comissao=0, data_contrato=date(2026, 12, 6), memorial=MEM_PF[("6", 5)], lotes_adicionais=extras)
    t = texto_docx(bts)
    area = sum(MEM_PF[(q, 5)]["area_privativa"] for q in ("6", "7", "8"))
    area_fmt = f"{area:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    assert f"LOTE N° 5 QUADRA N° 6, LOTE N° 5 QUADRA N° 7 e LOTE N° 5 QUADRA N° 8, com área total de {area_fmt} m²" in t
    for q in ("6", "7", "8"):
        assert MEM_PF[(q, 5)]["confrontacoes"][0] in t
    assert "269.970,00" in t


def test_rancho_texas_lista_os_lotes_com_o_memorial_de_cada():
    lotes = [{"identificador": f"LOTE {n:03d}", "lote_numero": n, "quadra": str(n), "tamanho_m2": 800.0,
              "valor_total": 200000.0} for n in (76, 77, 78)]
    total = 600000.0
    bts = preencher_contrato_rancho_texas(
        proposta=proposta(fp_total(total), lotes[0]), lote=lotes[0], cliente=CLIENTE, data_contrato=date(2026, 12, 6),
        memorial=MEM_RT[76], lotes_adicionais=[{**lo, "memorial": MEM_RT[lo["lote_numero"]]} for lo in lotes[1:]])
    t = texto_docx(bts)
    area = sum(MEM_RT[n]["area_privativa"] for n in (76, 77, 78))
    area_fmt = f"{area:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    assert f"LOTE Nº 76, LOTE Nº 77 e LOTE Nº 78, com área total de {area_fmt} m²" in t
    for n in (76, 77, 78):
        assert f"LOTE Nº {n}: {MEM_RT[n]['area_texto']}" in t
        assert all(c in t for c in MEM_RT[n]["confrontacoes"])
    assert "600.000,00" in t


def test_riviera_lista_e_soma():
    b = {**LOTE_RIV, "identificador": "LOTE 21 - QUADRA A", "lote_numero": 21}
    total = 2 * 195000.0
    fp = {**fp_riviera(), **{k: v for k, v in fp_total(total).items() if k != "vencimento"}}
    t = texto_docx(preencher_contrato_riviera(proposta=proposta(fp, LOTE_RIV), lote=LOTE_RIV, cliente=CLIENTE,
                                              data_contrato=date(2026, 12, 6), lotes_adicionais=[b]))
    assert "LOTE Nº 20 QUADRA Nº A e LOTE Nº 21 QUADRA Nº A, com área total de 400,00 m²" in t
    assert "390.000,00" in t


def test_veneza_lista_casas_e_soma_areas():
    b = {**LOTE_VEN, "identificador": "CASA 32 - QUADRA 2", "lote_numero": 32}
    t = texto_docx(preencher_contrato_veneza(proposta=proposta(fp_veneza(), LOTE_VEN), lote=LOTE_VEN, cliente=CLIENTE,
                                             valor_comissao=0, data_contrato=date(2026, 12, 6), lotes_adicionais=[b]))
    assert "casa n.º 31 da quadra 2 e casa n.º 32 da quadra 2" in t
    assert "área privativa de 151,54" in t and "terreno de 400,00 m²" in t


def test_rota_dos_ventos_lista_lotes_e_soma_area():
    b = {**LOTE_ROTA, "identificador": "LOTE 28 - QUADRA 1", "lote_numero": 28}
    total = 2 * LOTE_ROTA["valor_total"]
    t = texto_docx(preencher_contrato_rota_ventos(
        proposta=proposta(fp_total(total), LOTE_ROTA), lote=LOTE_ROTA, cliente=CLIENTE, data_contrato=date(2026, 12, 6),
        lotes_adicionais=[b]))
    assert f"Lote: {LOTE_ROTA['lote_numero']} (quadra {LOTE_ROTA['quadra']}) e 28 (quadra 1)" in t
    area = 2 * LOTE_ROTA["tamanho_m2"]
    assert f"Área: {area:,.2f}m²".replace(",", "X").replace(".", ",").replace("X", ".") in t
    assert "208.020,00" in t


def test_um_lote_so_continua_igual():
    lo = _pf(6, 5)
    assert lote_para_documento(lo, []) is lo
    doc = lote_para_documento(lo, [_pf(7, 5)])
    assert doc["identificador"] == "LOTE 05 - QUADRA 6 e LOTE 05 - QUADRA 7"
    assert doc["quadra"] == "6 e 7" and doc["tamanho_m2"] == 400.0 and doc["valor_total"] == 179980.0


# ------------------------------------------------------------------ API / estoque
CORRETOR_U = {"id": "cor-1", "nome": "Corretor", "papel": "corretor", "ativo": True}


@pytest.fixture()
def ambiente(monkeypatch):
    sb = _SupabaseFalso()
    for lo in sb.banco["lotes"]:
        lo["condominio_id"] = "pf"
    sb.banco["lotes"] += [
        {"id": "lote-2", "status": "disponivel", "valor_total": 89990.0, "condominio_id": "pf", "identificador": "L2"},
        {"id": "lote-3", "status": "disponivel", "valor_total": 89990.0, "condominio_id": "pf", "identificador": "L3"},
        {"id": "lote-x", "status": "disponivel", "valor_total": 89990.0, "condominio_id": "outro", "identificador": "LX"},
    ]
    monkeypatch.setattr(crm, "get_supabase", lambda: sb)
    monkeypatch.setattr(reservas, "get_supabase", lambda: sb)
    quem = {"u": CORRETOR_U}
    app.dependency_overrides[get_current_corretor] = lambda: quem["u"]
    yield TestClient(app), sb, quem
    app.dependency_overrides.clear()


def _payload_3_lotes():
    total = 3 * 89990.0
    p = payload(**fp_total(total), chave_valor=None)
    p["lotes_adicionais"] = ["lote-2", "lote-3"]
    return p


def _status(sb):
    return {lo["id"]: lo["status"] for lo in sb.banco["lotes"]}


def test_proposta_trava_vende_e_libera_todos_os_lotes(ambiente):
    api, sb, quem = ambiente
    r = api.post("/crm/propostas", json=_payload_3_lotes())
    assert r.status_code == 200, r.text
    prop = sb.banco["propostas"][-1]
    assert prop["lotes_adicionais"] == ["lote-2", "lote-3"]
    assert prop["dados_qualificacao"]["forma_pagamento"]["valor_tabela"] == 269970.0
    assert _status(sb) == {"lote-1": "reservado", "lote-2": "reservado", "lote-3": "reservado", "lote-x": "disponivel"}
    quem["u"] = ADMIN
    assert api.patch(f"/crm/propostas/{prop['id']}/status", json={"status": "aprovada"}).status_code == 200
    assert {k: v for k, v in _status(sb).items() if k != "lote-x"} == {"lote-1": "vendido", "lote-2": "vendido", "lote-3": "vendido"}
    assert api.patch(f"/crm/propostas/{prop['id']}/status", json={"status": "cancelada"}).status_code == 200
    assert set(_status(sb).values()) == {"disponivel"}


def test_lote_de_outro_empreendimento_e_recusado_sem_travar_nada(ambiente):
    api, sb, _ = ambiente
    p = _payload_3_lotes()
    p["lotes_adicionais"] = ["lote-2", "lote-x"]
    r = api.post("/crm/propostas", json=p)
    assert r.status_code == 422 and "mesmo empreendimento" in r.text
    assert set(_status(sb).values()) == {"disponivel"} and not sb.banco.get("propostas")


def test_lote_adicional_ja_reservado_e_recusado(ambiente):
    api, sb, _ = ambiente
    sb.banco["lotes"][2]["status"] = "reservado"  # lote-3
    r = api.post("/crm/propostas", json=_payload_3_lotes())
    assert r.status_code == 409 and "L3" in r.text
    assert _status(sb)["lote-1"] == "disponivel" and _status(sb)["lote-2"] == "disponivel"


def test_valor_de_tabela_e_a_soma(ambiente):
    api, sb, _ = ambiente
    p = payload()  # 89.990 para 3 lotes: muito abaixo da soma
    p["lotes_adicionais"] = ["lote-2", "lote-3"]
    r = api.post("/crm/propostas", json=p)
    assert r.status_code == 422 and "valor de tabela" in r.text
