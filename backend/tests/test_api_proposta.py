"""Criação/edição de proposta pela API: o servidor recusa plano de
pagamento inconsistente mesmo que alguém chame a API direto (sem passar
pelo formulário), normaliza os valores e grava o resumo derivado do plano.
Usa um Supabase falso em memória -- nada toca o banco de verdade."""

import copy
import itertools

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import crm
from app.security import get_current_corretor

_ids = itertools.count(1)


class _Consulta:
    def __init__(self, banco, tabela):
        self.banco, self.tabela = banco, tabela
        self.filtros, self.op, self.dados = [], "select", None

    def select(self, *_a, **_k):
        return self

    def eq(self, campo, valor):
        if "->>" in campo:  # filtro em campo de JSON (detalhes->>ip)
            col, chave = campo.split("->>")
            self.filtros.append(lambda r: str((r.get(col) or {}).get(chave)) == str(valor))
        else:
            self.filtros.append(lambda r: r.get(campo) == valor)
        return self

    def neq(self, campo, valor):
        self.filtros.append(lambda r: r.get(campo) != valor)
        return self

    def in_(self, campo, valores):
        valores = list(valores)
        self.filtros.append(lambda r: r.get(campo) in valores)
        return self

    def contains(self, campo, valores):
        valores = list(valores)
        self.filtros.append(lambda r: all(v in (r.get(campo) or []) for v in valores))
        return self

    def gte(self, campo, valor):
        self.filtros.append(lambda r: r.get(campo) is not None and r.get(campo) >= valor)
        return self

    def lt(self, campo, valor):
        self.filtros.append(lambda r: r.get(campo) is not None and r.get(campo) < valor)
        return self

    def delete(self):
        self.op = "delete"
        return self

    def limit(self, *_a):
        return self

    def order(self, *_a, **_k):
        return self

    def insert(self, dados):
        self.op, self.dados = "insert", dados
        return self

    def update(self, dados):
        self.op, self.dados = "update", dados
        return self

    def execute(self):
        linhas = self.banco.setdefault(self.tabela, [])
        if self.op == "insert":
            nova = {"id": f"id-{next(_ids)}", **copy.deepcopy(self.dados)}
            if self.tabela == "logs_auditoria":
                import datetime as _dt
                nova.setdefault("created_at", _dt.datetime.now(_dt.timezone.utc).isoformat())
            if self.tabela == "propostas":
                nova.setdefault("numero", 1)
                nova.setdefault("versao", 1)
                nova.setdefault("status", "rascunho")
                nova.setdefault("created_at", "2026-10-02T12:00:00+00:00")
            linhas.append(nova)
            return type("R", (), {"data": [nova]})
        alvo = [r for r in linhas if all(f(r) for f in self.filtros)]
        if self.op == "update":
            for r in alvo:
                r.update(copy.deepcopy(self.dados))
        if self.op == "delete":
            for r in alvo:
                linhas.remove(r)
        return type("R", (), {"data": alvo})


class _SupabaseFalso:
    def __init__(self):
        self.banco = {
            "lotes": [{"id": "lote-1", "status": "disponivel", "valor_total": 89990.0, "entrada": 8999.0,
                       "entrega": 8999.0, "parcela_mensal": 719.92, "qtd_parcelas": 100}],
            "clientes": [{"id": "cli-1", "nome": "Cliente", "telefone": "84999990000", "cpf": "52998224725", "corretor_id": "cor-1"}],
        }

    def table(self, nome):
        return _Consulta(self.banco, nome)

    def rpc(self, nome, params):
        """atribuir_numero_contrato (migration 0027): sequência a partir do 91."""
        assert nome == "atribuir_numero_contrato"
        prop = next(p for p in self.banco["propostas"] if p["id"] == params["p_proposta"])
        if not prop.get("numero_contrato"):
            usados = [p.get("numero_contrato") or 0 for p in self.banco["propostas"]]
            prop["numero_contrato"] = max([90, *usados]) + 1
        n = prop["numero_contrato"]
        return type("Q", (), {"execute": lambda self_: type("R", (), {"data": n})})()


@pytest.fixture()
def cliente_api(monkeypatch):
    sb = _SupabaseFalso()
    monkeypatch.setattr(crm, "get_supabase", lambda: sb)
    app.dependency_overrides[get_current_corretor] = lambda: {"id": "cor-1", "nome": "Corretor", "papel": "corretor", "ativo": True}
    yield TestClient(app), sb
    app.dependency_overrides.clear()


def payload(**fp_extra):
    fp = {"a_vista": False, "renda": "7000", "valor_proposto": 89990.0, "sinal": "8.999", "sinal_forma": "unica",
          "sinal_meio": "pix", "sinal_vencimento": "2026-10-05", "dividido_em_parcelas": 100, "valor_parcela": "719,92",
          "primeiro_mes": "2026-11-10", "chave_valor": "8999", "confirmado": True}
    fp.update(fp_extra)
    return {"lote_id": "lote-1", "cliente_id": "cli-1", "valor_proposto": fp["valor_proposto"],
            "condicoes_pagamento": "texto livre qualquer",
            "dados_qualificacao": {"proponente": {"nome": "Cliente"}, "endereco_residencial": {},
                                   "endereco_comercial": {}, "forma_pagamento": fp}}


def test_cria_com_plano_valido_normaliza_e_gera_resumo(cliente_api):
    api, sb = cliente_api
    r = api.post("/crm/propostas", json=payload())
    assert r.status_code == 200, r.text
    gravada = sb.banco["propostas"][0]
    fp = gravada["dados_qualificacao"]["forma_pagamento"]
    assert fp["sinal"] == "8.999,00" and fp["chave_valor"] == "8.999,00" and fp["vencimento"] == "10"
    assert gravada["condicoes_pagamento"] == "Entrada R$ 8.999,00 + 100x de R$ 719,92 + chave R$ 8.999,00"
    assert sb.banco["lotes"][0]["status"] == "reservado"


@pytest.mark.parametrize(
    "extra,trecho",
    [
        ({"sinal": None}, "entrada é obrigatória"),
        ({"dividido_em_parcelas": 5, "valor_parcela": "1.798,00"}, "A soma não fecha"),
        ({"primeiro_mes": "0206-10-20"}, "1ª parcela mensal"),
        ({"valor_proposto": 89.99}, "muito diferente do valor de tabela"),
        ({"confirmado": False}, "confirmação final"),
        ({"sinal_meio": None}, "como a entrada será paga"),
    ],
)
def test_recusa_plano_inconsistente_sem_gravar_nada(cliente_api, extra, trecho):
    api, sb = cliente_api
    r = api.post("/crm/propostas", json=payload(**extra))
    assert r.status_code == 422, r.text
    assert trecho in r.text
    assert not sb.banco.get("propostas")
    assert sb.banco["lotes"][0]["status"] == "disponivel"  # lote não ficou preso


def test_nao_deixa_editar_valor_de_proposta_com_plano(cliente_api):
    api, sb = cliente_api
    assert api.post("/crm/propostas", json=payload()).status_code == 200
    pid = sb.banco["propostas"][0]["id"]
    r = api.patch(f"/crm/propostas/{pid}", json={"valor_proposto": 80000.0})
    assert r.status_code == 409
    assert sb.banco["propostas"][0]["valor_proposto"] == 89990.0


def _proposta_legada(sb, fp, valor):
    sb.banco.setdefault("propostas", []).append({"id": "leg-1", "numero": 3, "versao": 1, "lote_id": "lote-1",
        "cliente_id": "cli-1", "corretor_id": "cor-1", "valor_proposto": valor, "status": "aguardando_aprovacao",
        "created_at": "2026-09-24T00:00:00+00:00", "dados_qualificacao": {"forma_pagamento": fp}})


def test_aprovacao_trava_proposta_antiga_que_nao_fecha(cliente_api, monkeypatch):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: {"id": "adm", "nome": "Admin", "papel": "admin", "ativo": True}
    # caso real da 0003: R$ 89,99 e "5x de 1.798,00"
    _proposta_legada(sb, {"a_vista": False, "sinal": "8.999,00", "dividido_em_parcelas": 5, "valor_parcela": "1.798,00",
                          "primeiro_mes": "02/10/2026", "valor_proposto": 89.99}, 89.99)
    r = api.patch("/crm/propostas/leg-1/status", json={"status": "aprovada"})
    assert r.status_code == 422 and "Não dá pra aprovar" in r.text
    assert sb.banco["propostas"][0]["status"] == "aguardando_aprovacao"


def test_aprovacao_libera_proposta_antiga_que_fecha(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: {"id": "adm", "nome": "Admin", "papel": "admin", "ativo": True}
    # igual às propostas 0001/0002 (já corrigidas): fecham com a chave do lote
    _proposta_legada(sb, {"a_vista": False, "sinal": "8.999", "dividido_em_parcelas": 100, "valor_parcela": "719,92",
                          "primeiro_mes": "20/10/2026", "valor_proposto": 89990.0}, 89990.0)
    r = api.patch("/crm/propostas/leg-1/status", json={"status": "aprovada"})
    assert r.status_code == 200, r.text


def test_recusa_proposta_sem_forma_de_pagamento(cliente_api):
    api, sb = cliente_api
    corpo = payload()
    corpo.pop("dados_qualificacao")
    r = api.post("/crm/propostas", json=corpo)
    assert r.status_code == 422 and "forma de pagamento é obrigatória" in r.text
    assert not sb.banco.get("propostas")
    assert sb.banco["lotes"][0]["status"] == "disponivel"


def test_renda_em_texto_livre_nao_quebra_o_schema(cliente_api):
    # o formulário público de qualificação salva renda como texto livre; o
    # schema não pode recusar isso (só a proposta do painel exige número)
    from app.schemas import FormaPagamentoDados
    assert FormaPagamentoDados(renda="7 mil por mês").renda == "7 mil por mês"


def test_a_vista_com_restos_de_parcelado_e_limpo(cliente_api):
    api, sb = cliente_api
    corpo = payload(a_vista=True, avista_meio="pix", avista_data="2026-10-10", sinal_forma=None)
    r = api.post("/crm/propostas", json=corpo)
    assert r.status_code == 200, r.text
    fp = sb.banco["propostas"][0]["dados_qualificacao"]["forma_pagamento"]
    assert fp["sinal"] is None and fp["valor_parcela"] is None and fp["chave_valor"] is None
    assert sb.banco["propostas"][0]["condicoes_pagamento"] == "À vista: R$ 89.990,00 via PIX em 10/10/2026"


# --------------------------------------------------------------------------
# Financeiro corrige os dados da proposta (PUT /crm/propostas/{id}/dados)
# --------------------------------------------------------------------------

ADMIN = {"id": "adm", "nome": "Admin", "papel": "admin", "ativo": True}

# Caso real da 0003: R$ 89,99, "5x de 1.798,00" (era a entrada parcelada,
# segundo a observação do corretor) e o e-mail no lugar do celular.
FP_0003 = {"renda": "10.000,00", "sinal": "8.999,00", "a_vista": False, "vencimento": "02",
           "observacoes": "cliente quer esse parcelamento e começar a pagar a parcela mensal apos a terceira parcela do sinal",
           "primeiro_mes": "02/10/2026", "valor_parcela": "1.798,00", "valor_proposto": 89.99, "dividido_em_parcelas": 5}
DQ_0003 = {"proponente": {"nome": "JOAO BATISTA XAVIER DA SILVA", "cpf_cnpj": "79153160444", "rg": "13303",
                          "email": "xaviersilva37@hotmail.com", "profissao": "servidor publico estadual",
                          "nacionalidade": "brasileira", "data_nascimento": "1971-06-02"},
           "estado_civil": "divorciado", "endereco_residencial": {"rua": "rua prudente de morais", "numero": "170"},
           "endereco_comercial": {}, "endereco_comercial_nao_possui": True,
           "telefone_celular": "xaviersilva37@hotmail.com", "telefone_residencial": "84991703788",
           "forma_pagamento": FP_0003}


def _semear_0003(sb, status="aguardando_aprovacao"):
    sb.banco.setdefault("propostas", []).append({
        "id": "p3", "numero": 3, "versao": 1, "lote_id": "lote-1", "cliente_id": "cli-1", "corretor_id": "cor-1",
        "valor_proposto": 89.99, "status": status, "created_at": "2026-09-24T00:00:00+00:00",
        "condicoes_pagamento": "100 x719,92", "dados_qualificacao": copy.deepcopy(DQ_0003)})


def _dq_corrigido(**fp_extra):
    dq = copy.deepcopy(DQ_0003)
    dq["telefone_celular"] = "(84) 99170-3788"
    dq["forma_pagamento"] = {
        "a_vista": False, "renda": "10.000,00", "valor_proposto": 89990.0,
        "sinal": "8.999,00", "sinal_forma": "parcelada", "sinal_parcelas": 5, "sinal_meio": "boleto",
        "sinal_vencimento": "2026-10-02", "dividido_em_parcelas": 100, "valor_parcela": "719,92",
        "primeiro_mes": "2026-12-02", "chave_valor": "8.999,00", "observacoes": FP_0003["observacoes"],
        "confirmado": True, **fp_extra}
    return dq


def test_financeiro_corrige_a_0003_e_depois_aprova(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    # antes: aprovação travada
    assert api.patch("/crm/propostas/p3/status", json={"status": "aprovada"}).status_code == 422

    r = api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": _dq_corrigido(), "motivo": "valor digitado errado"})
    assert r.status_code == 200, r.text
    p = sb.banco["propostas"][0]
    assert p["valor_proposto"] == 89990.0 and p["versao"] == 2
    assert p["condicoes_pagamento"] == "Entrada R$ 8.999,00 em 5x + 100x de R$ 719,92 + chave R$ 8.999,00"
    fp = p["dados_qualificacao"]["forma_pagamento"]
    assert fp["sinal_valor_parcela"] == "1.799,80" and fp["vencimento"] == "2"
    assert sb.banco["clientes"][0]["telefone"] == "(84) 99170-3788"
    assert sb.banco["clientes"][0]["email"] == "xaviersilva37@hotmail.com"
    log = sb.banco["logs_auditoria"][-1]
    assert log["acao"] == "editou_proposta" and "valor digitado errado" in log["descricao"]
    assert log["detalhes"]["alteracoes"]["telefone_celular"]["antes"] == "xaviersilva37@hotmail.com"
    assert log["detalhes"]["valor_proposto"] == {"antes": 89.99, "depois": 89990.0}

    # depois: aprova normalmente
    r = api.patch("/crm/propostas/p3/status", json={"status": "aprovada"})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    "mexer,trecho",
    [
        (lambda dq: dq["forma_pagamento"].update(valor_parcela="700,00"), "A soma não fecha"),
        (lambda dq: dq["forma_pagamento"].update(sinal=None), "entrada é obrigatória"),
        (lambda dq: dq["forma_pagamento"].update(confirmado=False), "confirmação final"),
        (lambda dq: dq.update(telefone_celular="xaviersilva37@hotmail.com"), "Celular inválido"),
        (lambda dq: dq["proponente"].update(cpf_cnpj="791.531.604-45"), "CPF/CNPJ do comprador inválido"),
        (lambda dq: dq["proponente"].update(nome=""), "nome completo"),
    ],
)
def test_financeiro_nao_grava_correcao_errada(cliente_api, mexer, trecho):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    dq = _dq_corrigido()
    mexer(dq)
    r = api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": dq})
    assert r.status_code == 422 and trecho in r.text, r.text
    assert sb.banco["propostas"][0]["versao"] == 1 and sb.banco["propostas"][0]["valor_proposto"] == 89.99


def test_so_admin_edita_dados(cliente_api):
    api, sb = cliente_api
    _semear_0003(sb)
    r = api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": _dq_corrigido()})
    assert r.status_code == 403


def test_proposta_cancelada_nao_edita(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb, status="cancelada")
    r = api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": _dq_corrigido()})
    assert r.status_code == 409


# --------------------------------------------------------------------------
# Numeração e versão do contrato (03/10)
# --------------------------------------------------------------------------

def test_identificacao_do_contrato():
    from datetime import date
    from app.documentos_gerados import identificacao_contrato, titulo_contrato
    p = {"numero": 3, "versao": 2, "numero_contrato": 91, "created_at": "2026-09-24T23:31:38+00:00"}
    assert identificacao_contrato(p, date(2027, 1, 5)) == ("0091", 2)  # sequência própria, sem ano
    assert titulo_contrato(p) == "CONTRATO Nº 0091 – VERSÃO 2"
    assert identificacao_contrato({"numero": 3, "versao": 1}) == (None, 1)  # ainda não emitido


def test_contrato_sai_numerado_versionado_e_registrado(cliente_api, monkeypatch):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    assert api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": _dq_corrigido()}).status_code == 200
    assert api.patch("/crm/propostas/p3/status", json={"status": "aprovada"}).status_code == 200
    # o select embutido (lote/cliente/corretor) não existe no Supabase falso: monta na mão
    prop = sb.banco["propostas"][0]
    prop["lote"] = {**sb.banco["lotes"][0], "identificador": "Q10-L8", "quadra": "10", "lote_numero": "8",
                    "tamanho_m2": 300, "condominio": {"nome": "Porto Franco"}}
    prop["cliente"] = sb.banco["clientes"][0]
    prop["corretor"] = {"nome": "Corretor", "cpf_cnpj": "52998224725", "creci": "123"}
    # sem o lote no memorial descritivo o contrato não sai (09/10)
    r = api.get("/crm/propostas/p3/contrato?comissao=0&data=2026-10-03")
    assert r.status_code == 422 and "memorial descritivo" in r.text
    assert not sb.banco["propostas"][0].get("numero_contrato")  # barrado não gasta número
    sb.banco["lotes_memorial"] = [{"condominio_slug": "porto-franco", "quadra": "10", "lote_numero": 8,
                                   "area_privativa": 300.0, "area_comum": 135.24, "area_real": 435.24,
                                   "area_texto": "Área privativa: 300,00m², Área comum: 135,24m² e Área real: 435,24m²",
                                   "confrontacoes": ["10,00m de frente com a Rua X", "10,00m de fundo com o lote 9",
                                                     "30,00m de comprimento pelo lado direito com o lote 7",
                                                     "30,00m de comprimento pelo lado esquerdo com o lote 9"]}]
    r = api.get("/crm/propostas/p3/contrato?comissao=0&data=2026-10-03")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert 'contrato-0091-v2-Q10-L8.pdf' in r.headers["content-disposition"]
    import io
    from pypdf import PdfReader
    texto = PdfReader(io.BytesIO(r.content)).pages[0].extract_text()
    assert "CONTRATO Nº 0091 – VERSÃO 2" in " ".join(texto.split())
    h = api.get("/crm/propostas/p3/contratos").json()
    assert h["numero_contrato"] == "0091" and h["versao_atual"] == 2
    # reemitir mantém o número (só a versão acompanha a proposta)
    r2 = api.get("/crm/propostas/p3/contrato?comissao=0&data=2026-10-04")
    assert r2.status_code == 200 and 'contrato-0091-v2' in r2.headers["content-disposition"]
    assert sb.banco["propostas"][0]["numero_contrato"] == 91
    assert h["emissoes"][0]["versao"] == 2 and h["emissoes"][0]["emitido_por"] == "Admin"


def test_conferencia_mostra_pendencias_da_0003_e_some_depois_de_corrigir(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    c = api.get("/crm/propostas/p3/conferencia").json()
    assert c["plano_estruturado"] is False
    assert any("muito diferente" in x for x in c["problemas_pagamento"])
    assert any("Celular inválido" in x for x in c["problemas_cadastro"])
    assert api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": _dq_corrigido()}).status_code == 200
    c = api.get("/crm/propostas/p3/conferencia").json()
    assert c == {"plano_estruturado": True, "problemas_pagamento": [], "problemas_contrato": [], "problemas_cadastro": []}


def test_aprovacao_trava_celular_invalido(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    dq = _dq_corrigido()
    assert api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": dq}).status_code == 200
    # alguém grava direto no banco um celular inválido depois da correção
    sb.banco["propostas"][0]["dados_qualificacao"]["telefone_celular"] = "fulano@email.com"
    r = api.patch("/crm/propostas/p3/status", json={"status": "aprovada"})
    assert r.status_code == 422 and "Celular inválido" in r.text


def _semear_0001(sb):
    # real: proposta antiga aprovada, plano fecha com a chave do lote, e-mail no celular
    fp = {"renda": "12.000,00", "sinal": "8.999,00", "a_vista": False, "vencimento": "10",
          "primeiro_mes": "10/10/2026", "valor_parcela": "719,92", "valor_proposto": 89990.0, "dividido_em_parcelas": 100}
    dq = {"proponente": {"nome": "ZAIRA", "cpf_cnpj": "52998224725", "email": "zaira@hotmail.com"},
          "estado_civil": "casado", "conjuge": {"nome": "TERCIO JUNIOR", "cpf_cnpj": "11144477735", "rg": "1700983",
          "data_nascimento": "1984-03-10", "nacionalidade": "brasileiro", "profissao": "Consultor"}, "endereco_residencial": {}, "endereco_comercial": {},
          "telefone_celular": "zaira@hotmail.com", "telefone_residencial": " 84 99917-6750", "forma_pagamento": fp}
    sb.banco.setdefault("propostas", []).append({
        "id": "p1", "numero": 1, "versao": 1, "lote_id": "lote-1", "cliente_id": "cli-1", "corretor_id": "cor-1",
        "valor_proposto": 89990.0, "status": "aprovada", "created_at": "2026-09-21T00:00:00+00:00",
        "dados_qualificacao": copy.deepcopy(dq)})
    return dq


def test_corrige_so_o_celular_de_proposta_antiga_sem_refazer_o_plano(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    dq = _semear_0001(sb)
    dq["telefone_celular"] = "(84) 99917-6750"
    dq["forma_pagamento"] = {**dq["forma_pagamento"], "primeiro_mes": "2026-10-10", "confirmado": True}  # como o form manda
    r = api.put("/crm/propostas/p1/dados", json={"dados_qualificacao": dq, "motivo": "celular"})
    assert r.status_code == 200, r.text
    p = sb.banco["propostas"][0]
    assert p["versao"] == 2 and p["dados_qualificacao"]["telefone_celular"] == "(84) 99917-6750"
    assert p["dados_qualificacao"]["forma_pagamento"]["primeiro_mes"] == "10/10/2026"  # plano antigo intacto
    assert p["valor_proposto"] == 89990.0
    assert p["condicoes_pagamento"] == "Entrada R$ 8.999,00 + 100x de R$ 719,92 + chave R$ 8.999,00"
    # mexer no valor da parcela de um plano antigo exige refazer o plano no formato novo
    dq["forma_pagamento"]["valor_parcela"] = "700,00"
    r = api.put("/crm/propostas/p1/dados", json={"dados_qualificacao": dq})
    assert r.status_code == 422 and "Informe se a entrada será paga" in r.text


# --------------------------------------------------------------------------
# Cônjuge / companheiro(a) (03/10)
# --------------------------------------------------------------------------

CONJUGE_OK = {"nome": "MARIA COMPANHEIRA", "cpf_cnpj": "11144477735", "rg": "998877", "orgao_expedidor": "SSP/RN",
              "data_nascimento": "1990-01-15", "nacionalidade": "brasileira", "profissao": "Professora",
              "email": "maria@example.com", "naturalidade": "Natal/RN"}


@pytest.mark.parametrize(
    "extra,trecho",
    [
        ({"estado_civil": "casado", "tem_conjuge": True, "conjuge": {"nome": "MARIA"}}, "Faltam dados do cônjuge"),
        ({"estado_civil": "casado", "conjuge": None}, "Faltam dados do cônjuge"),  # sem responder: pelo estado civil
        ({"estado_civil": "solteiro", "tem_conjuge": True, "conjuge": CONJUGE_OK}, "Casado(a) ou União estável"),
        ({"estado_civil": "uniao_estavel", "tem_conjuge": False}, "não tem cônjuge"),
    ],
)
def test_criacao_trava_conjuge_incompleto_ou_incoerente(cliente_api, extra, trecho):
    api, sb = cliente_api
    corpo = payload()
    corpo["dados_qualificacao"].update(extra)
    r = api.post("/crm/propostas", json=corpo)
    assert r.status_code == 422 and trecho in r.text, r.text
    assert not sb.banco.get("propostas")


def test_criacao_com_uniao_estavel_completa(cliente_api):
    api, sb = cliente_api
    corpo = payload()
    corpo["dados_qualificacao"].update({"estado_civil": "uniao_estavel", "tem_conjuge": True, "conjuge": CONJUGE_OK})
    r = api.post("/crm/propostas", json=corpo)
    assert r.status_code == 200, r.text


def test_criacao_casado_com_conjuge_fora_do_contrato(cliente_api):
    api, sb = cliente_api
    corpo = payload()
    corpo["dados_qualificacao"].update({"estado_civil": "casado", "tem_conjuge": False, "conjuge_fora_do_contrato": True})
    r = api.post("/crm/propostas", json=corpo)
    assert r.status_code == 200, r.text
    assert sb.banco["propostas"][0]["dados_qualificacao"]["conjuge_fora_do_contrato"] is True


def test_contrato_rancho_texas_trava_sem_dados_do_conjuge(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb, status="aprovada")
    p = sb.banco["propostas"][0]
    p["valor_proposto"] = 89990.0
    p["dados_qualificacao"] = _dq_corrigido()
    p["dados_qualificacao"].update({"estado_civil": "casado", "conjuge": {"nome": "ESPOSA"}})
    p["lote"] = {**sb.banco["lotes"][0], "identificador": "LOTE 12", "lote_numero": 12, "tamanho_m2": 800,
                 "condominio": {"nome": "Rancho Texas"}}
    p["cliente"] = sb.banco["clientes"][0]
    r = api.get("/crm/propostas/p3/contrato?comissao=0&data=2026-10-03")
    assert r.status_code == 422 and "Faltam dados do cônjuge" in r.text, r.text


# --------------------------------------------------------------------------
# PDF da proposta liberado pro corretor antes da aprovação (10/10)
# --------------------------------------------------------------------------

def _prop_com_joins(sb):
    prop = sb.banco["propostas"][0]
    prop["lote"] = {**sb.banco["lotes"][0], "identificador": "Q10-L8", "quadra": "10", "lote_numero": 8,
                    "tamanho_m2": 200, "condominio": {"nome": "Porto Franco"}}
    prop["cliente"] = sb.banco["clientes"][0]
    return prop


@pytest.mark.parametrize("status", ["rascunho", "aguardando_aprovacao", "aprovada"])
def test_corretor_gera_pdf_sem_esperar_aprovacao(cliente_api, status):
    api, sb = cliente_api  # corretor comum (cor-1), dono da proposta
    _semear_0003(sb, status=status)
    _prop_com_joins(sb)
    r = api.get("/crm/propostas/p3/documento")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"


@pytest.mark.parametrize("status", ["cancelada", "recusada"])
def test_corretor_nao_gera_pdf_de_proposta_cancelada_ou_recusada(cliente_api, status):
    api, sb = cliente_api
    _semear_0003(sb, status=status)
    _prop_com_joins(sb)
    r = api.get("/crm/propostas/p3/documento")
    assert r.status_code == 403 and "cancelada ou recusada" in r.text
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN  # financeiro continua podendo, pra conferência
    assert api.get("/crm/propostas/p3/documento").status_code == 200


# --------------------------------------------------------------------------
# Empreendimentos novos ocultos (10/10)
# --------------------------------------------------------------------------

def _semear_oculto(sb):
    sb.banco["condominios"] = [{"id": "c-pf", "nome": "Porto Franco Residencial", "slug": "porto-franco", "ativo": True},
                               {"id": "c-bv", "nome": "Boulevard Residence", "slug": "boulevard", "ativo": False}]
    sb.banco["lotes"][0].update({"condominio_id": "c-pf", "quadra": "10", "lote_numero": 8,
                                 "identificador": "LOTE 08 - QUADRA 10", "tamanho_m2": 200.0, "poligono": []})
    sb.banco["lotes"].append({"id": "lote-bv", "condominio_id": "c-bv", "quadra": "2", "lote_numero": 1,
                              "identificador": "LOTE 01 - QUADRA 2", "tamanho_m2": 389.03, "valor_total": 321000.0,
                              "status": "disponivel", "poligono": [], "detalhes": "Lote sombra"})


def test_corretor_nao_ve_nem_negocia_empreendimento_oculto(cliente_api):
    api, sb = cliente_api  # corretor comum
    _semear_oculto(sb)
    ids = [l["id"] for l in api.get("/crm/lotes").json()]
    assert "lote-bv" not in ids and "lote-1" in ids
    r = api.post("/crm/propostas", json={**payload(), "lote_id": "lote-bv"})
    assert r.status_code == 409 and "liberado" in r.text
    from app.routers import reservas as reservas_mod
    reservas_mod.get_supabase = lambda: sb
    r = api.post("/reservas", json={"lote_id": "lote-bv", "nome": "Fulano", "contato": "84999990000"})
    assert r.status_code == 409 and "liberado" in r.text


def test_financeiro_ve_empreendimento_oculto_marcado(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_oculto(sb)
    lotes = {l["id"]: l for l in api.get("/crm/lotes").json()}
    assert lotes["lote-bv"]["condominio_ativo"] is False and lotes["lote-bv"]["detalhes"] == "Lote sombra"
    assert lotes["lote-1"]["condominio_ativo"] is True


def test_vendas_bloqueadas_corretor_ve_mas_nao_reserva(cliente_api):
    """23/11: empreendimento no catálogo (ativo) com reservas travadas até a
    tabela atualizada -- corretor vê o lote, mas não reserva nem faz proposta;
    o financeiro continua podendo."""
    api, sb = cliente_api  # corretor comum
    _semear_oculto(sb)
    sb.banco["condominios"][1].update({"ativo": True, "vendas_bloqueadas": True})
    lotes = {l["id"]: l for l in api.get("/crm/lotes").json()}
    assert lotes["lote-bv"]["condominio_vendas_bloqueadas"] is True
    assert lotes["lote-1"]["condominio_vendas_bloqueadas"] is False
    r = api.post("/crm/propostas", json={**payload(), "lote_id": "lote-bv"})
    assert r.status_code == 409 and "tabela atualizada" in r.text
    from app.routers import reservas as reservas_mod
    reservas_mod.get_supabase = lambda: sb
    r = api.post("/reservas", json={"lote_id": "lote-bv", "nome": "Fulano", "contato": "84999990000"})
    assert r.status_code == 409 and "tabela atualizada" in r.text
    assert sb.banco["lotes"][1]["status"] == "disponivel"


def test_empreendimento_sem_modelo_nao_gera_contrato_nem_recibo():
    from app.documentos_gerados import modelo_documentos, modelo_recibo
    assert modelo_documentos("Porto Franco Residencial") == "porto_franco"
    assert modelo_documentos("Rancho Texas") == "rancho_texas"
    # 16/11: Riviera, Veneza e Rota dos Ventos têm contrato e recibo
    assert modelo_documentos("Riviera Residence Beach") == "riviera"
    assert modelo_documentos("Veneza Residencial") == "veneza"
    assert modelo_documentos("Rota dos Ventos") == "rota_ventos"
    assert modelo_recibo("Riviera Residence Beach") == "riviera" and modelo_recibo("Veneza Residencial") == "veneza"
    assert modelo_recibo("Porto Franco Residencial") == "porto_franco"
    for nome in ("Boulevard Residence", "Praia Mar"):
        assert modelo_documentos(nome) is None and modelo_recibo(nome) is None


def test_lista_mostra_prazo_do_rascunho_e_expiracao(cliente_api):
    """26/10: rascunho sem documentos mostra quando a reserva vence; o que
    expirou junto com a reserva vem marcado com a data da expiração."""
    from app.routers.crm import _com_prazo_da_reserva
    _api, sb = cliente_api
    sb.banco["reservas"] = [{"id": "r1", "proposta_id": "p1", "status": "pendente", "expira_em": "2026-10-29T12:00:00+00:00"},
                            {"id": "r2", "proposta_id": "p2", "status": "cancelada", "expira_em": "2026-10-20T12:00:00+00:00"}]
    sb.banco["logs_auditoria"] = [{"acao": "proposta_expirou", "entidade_id": "p2", "created_at": "2026-10-20T12:05:00+00:00"}]
    props = [{"id": "p1", "status": "rascunho", "documentos_completos_em": None},
             {"id": "p2", "status": "cancelada"},
             {"id": "p3", "status": "aprovada", "documentos_completos_em": "2026-10-01T00:00:00+00:00"}]
    out = {p["id"]: p for p in _com_prazo_da_reserva(sb, props)}
    assert out["p1"]["reserva_expira_em"] == "2026-10-29T12:00:00+00:00"
    assert out["p2"]["expirou_em"] == "2026-10-20T12:05:00+00:00"
    assert "reserva_expira_em" not in out["p3"] and "expirou_em" not in out["p3"]


# --------------------------------------------------------------------------
# Veneza e Riviera (29/10): balões, financiamento, valor de tabela e modelos
# --------------------------------------------------------------------------

def test_proposta_grava_o_valor_de_tabela(cliente_api):
    api, sb = cliente_api
    assert api.post("/crm/propostas", json=payload()).status_code == 200
    assert sb.banco["propostas"][0]["dados_qualificacao"]["forma_pagamento"]["valor_tabela"] == sb.banco["lotes"][0]["valor_total"]


def test_proposta_com_baloes_e_financiamento(cliente_api):
    api, sb = cliente_api
    # 8.999 + 100 x 719,92 = 80.991 -> faltam 8.999: 3 balões de 2.000 + 2.999 de financiamento
    r = api.post("/crm/propostas", json=payload(chave_valor=None, balao_qtd=3, balao_valor="2.000,00",
                                                financiamento_valor="2.999"))
    assert r.status_code == 200, r.text
    gravada = sb.banco["propostas"][0]
    fp = gravada["dados_qualificacao"]["forma_pagamento"]
    assert fp["balao_valor"] == "2.000,00" and fp["financiamento_valor"] == "2.999,00"
    assert gravada["condicoes_pagamento"] == ("Entrada R$ 8.999,00 + 100x de R$ 719,92 + 3 balões de R$ 2.000,00"
                                              " + financiamento R$ 2.999,00")


def test_proposta_com_balao_sem_valor_e_recusada(cliente_api):
    api, sb = cliente_api
    r = api.post("/crm/propostas", json=payload(balao_qtd=3))
    assert r.status_code == 422 and "valor de cada balão" in r.text


def _semear_veneza(sb, fp):
    _semear_0003(sb, status="aprovada")
    p = sb.banco["propostas"][0]
    p["valor_proposto"] = fp["valor_proposto"]
    p["dados_qualificacao"] = {**_dq_corrigido(), "forma_pagamento": fp}
    p["lote"] = {**sb.banco["lotes"][0], "identificador": "CASA 31 - QUADRA 2", "lote_numero": 31, "quadra": "2",
                 "tamanho_m2": 200, "area_construida_m2": 75.77, "valor_total": 343000.0,
                 "condominio": {"nome": "Veneza Residencial"}}
    p["cliente"] = sb.banco["clientes"][0]


FP_VENEZA = {"a_vista": False, "renda": "9.000,00", "valor_proposto": 343000.0, "valor_tabela": 343000.0,
             "sinal": "17.150,00", "sinal_forma": "unica", "sinal_meio": "pix", "sinal_vencimento": "2026-11-05",
             "dividido_em_parcelas": 36, "valor_parcela": "1.429,17", "primeiro_mes": "2026-12-05",
             "balao_qtd": 3, "balao_valor": "11.433,33", "financiamento_valor": "240.099,89", "confirmado": True}


def test_contrato_do_veneza_sai_e_recibo_tambem(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_veneza(sb, FP_VENEZA)
    r = api.get("/crm/propostas/p3/contrato?comissao=17150&data=2026-10-29")
    assert r.status_code == 200, r.text
    import io
    from pypdf import PdfReader
    texto = " ".join(" ".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(r.content)).pages).split())
    assert "CONTRATO Nº 0091" in texto and "240.099,89" in texto and "corresponde a 5% do valor total" in texto
    # 16/11: o Veneza ganhou modelo de recibo
    r = api.get("/crm/propostas/p3/recibo?valor=1000&data=2026-10-29")
    assert r.status_code == 200, r.text


def test_contrato_do_veneza_trava_chave(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_veneza(sb, {**FP_VENEZA, "financiamento_valor": "230.099,89", "chave_valor": "10.000,00"})
    r = api.get("/crm/propostas/p3/contrato?comissao=0&data=2026-10-29")
    assert r.status_code == 422 and "chave" in r.text
    assert not sb.banco["propostas"][0].get("numero_contrato")


# --------------------------------------------------------------------------
# Privacidade entre corretores (07/11): cada corretor só mexe/enxerga o que é
# dele. Leads sem dono (corretor_id nulo) NÃO aparecem pra corretor comum —
# o contato do cliente não pode vazar pra quem não está cuidando dele.
# --------------------------------------------------------------------------

def test_corretor_so_mexe_na_propria_reserva():
    from app.routers.reservas import _pode_mexer_na_reserva
    corretor = {"id": "cor-1", "papel": "corretor"}
    admin = {"id": "adm", "papel": "admin"}
    dev = {"id": "dev", "papel": "developer"}
    minha = {"id": "r1", "corretor_id": "cor-1"}
    de_outro = {"id": "r2", "corretor_id": "cor-2"}
    sem_dono = {"id": "r3", "corretor_id": None}
    assert _pode_mexer_na_reserva(corretor, minha) is True
    assert _pode_mexer_na_reserva(corretor, de_outro) is False
    assert _pode_mexer_na_reserva(corretor, sem_dono) is False  # lead sem dono não é dele
    for chefe in (admin, dev):
        assert _pode_mexer_na_reserva(chefe, de_outro) is True
        assert _pode_mexer_na_reserva(chefe, sem_dono) is True


def test_listar_reservas_corretor_filtra_por_dono(cliente_api, monkeypatch):
    """GET /reservas: corretor comum recebe filtro eq(corretor_id, ele) — some
    reserva de outro corretor E lead sem dono. Admin não filtra."""
    from app.routers import reservas as reservas_mod
    monkeypatch.setattr(reservas_mod, "_expirar_vencidas", lambda sb: 0)
    _api, sb = cliente_api  # contexto = corretor "cor-1"
    reservas_mod.get_supabase = lambda: sb
    sb.banco["reservas"] = [
        {"id": "r1", "lote_id": "lote-1", "corretor_id": "cor-1", "nome": "Cliente do Cor-1", "contato": "111", "status": "pendente", "created_at": "2026-11-07T12:00:00+00:00"},
        {"id": "r2", "lote_id": "lote-1", "corretor_id": "cor-2", "nome": "Cliente do Cor-2", "contato": "222", "status": "pendente", "created_at": "2026-11-07T12:00:00+00:00"},
        {"id": "r3", "lote_id": "lote-1", "corretor_id": None, "nome": "Lead Sem Dono", "contato": "333", "status": "pendente", "created_at": "2026-11-07T12:00:00+00:00"},
    ]
    vistos = {r["id"] for r in _api.get("/reservas").json()}
    assert vistos == {"r1"}
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    vistos_adm = {r["id"] for r in _api.get("/reservas").json()}
    assert vistos_adm == {"r1", "r2", "r3"}


FP_ROTA_API = {"a_vista": False, "renda": "7.000,00", "valor_proposto": 104010.0, "valor_tabela": 104010.0,
               "sinal": "10.401,00", "sinal_forma": "unica", "sinal_meio": "pix", "sinal_vencimento": "2026-11-20",
               "dividido_em_parcelas": 60, "valor_parcela": "1.560,15", "primeiro_mes": "2026-12-10", "confirmado": True}


def _semear_rota(sb, fp):
    _semear_0003(sb, status="aprovada")
    p = sb.banco["propostas"][0]
    p["valor_proposto"] = fp["valor_proposto"]
    p["dados_qualificacao"] = {**_dq_corrigido(), "forma_pagamento": fp}
    p["lote"] = {**sb.banco["lotes"][0], "identificador": "LOTE 27 - QUADRA 1", "lote_numero": 27, "quadra": "1",
                 "tamanho_m2": 277.36, "valor_total": 104010.0, "entrada": None, "parcela_mensal": None,
                 "qtd_parcelas": None, "entrega": None, "condominio": {"nome": "Rota dos Ventos"}}
    p["cliente"] = sb.banco["clientes"][0]


def test_contrato_e_recibo_do_rota_dos_ventos(cliente_api):
    """16/11: o contrato do Rota sai em PDF sem nenhum dado do contrato de exemplo do modelo."""
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_rota(sb, FP_ROTA_API)
    r = api.get("/crm/propostas/p3/contrato?comissao=0&data=2026-11-16")
    assert r.status_code == 200, r.text
    import io
    from pypdf import PdfReader
    texto = " ".join(" ".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(r.content)).pages).split())
    assert "Contrato nº 0091" in texto and "Lote: 27" in texto and "104.010,00" in texto
    for sobra in ("004/2024", "EPF CONSTRU", "EINSTEIN", "35.000,00", "20/03/2024"):
        assert sobra not in texto, sobra
    r = api.get("/crm/propostas/p3/recibo?valor=10401&data=2026-11-16")
    assert r.status_code == 200, r.text


def test_contrato_do_rota_trava_chave(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_rota(sb, {**FP_ROTA_API, "chave_valor": "5.000,00", "dividido_em_parcelas": 57})
    r = api.get("/crm/propostas/p3/contrato?comissao=0&data=2026-11-16")
    assert r.status_code == 422 and "chave" in r.text


def test_comissao_digitada_ja_sem_desconto_nao_desconta_duas_vezes(cliente_api):
    """Propostas 37/41 (16/11): digitaram a comissão já sem o desconto do
    corretor e o sistema abatia de novo. Cheia ou líquida, sai a mesma."""
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    assert api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": _dq_corrigido()}).status_code == 200
    assert api.patch("/crm/propostas/p3/status", json={"status": "aprovada"}).status_code == 200
    prop = sb.banco["propostas"][0]
    prop["lote"] = {**sb.banco["lotes"][0], "identificador": "Q10-L8", "quadra": "10", "lote_numero": "8",
                    "tamanho_m2": 300, "condominio": {"nome": "Porto Franco"}}
    prop["cliente"] = sb.banco["clientes"][0]
    prop["corretor"] = {"nome": "Corretor", "cpf_cnpj": "52998224725", "creci": "123"}
    sb.banco["lotes_memorial"] = [{"condominio_slug": "porto-franco", "quadra": "10", "lote_numero": 8,
                                   "area_privativa": 300.0, "area_comum": 135.24, "area_real": 435.24,
                                   "area_texto": "Área privativa: 300,00m²",
                                   "confrontacoes": ["a", "b", "c", "d"]}]
    cinco = round(prop["valor_proposto"] * 0.05, 2)
    liquida = round(cinco - 500, 2)

    def ultima():
        return [l for l in sb.banco["logs_auditoria"] if l["acao"] == "gerou_contrato"][-1]["detalhes"]

    for digitada in (cinco, liquida):  # cheia (certo) e já descontada (o erro de 16/11)
        r = api.get(f"/crm/propostas/p3/contrato?comissao={digitada}&desconto_corretor=500&data=2026-11-16")
        assert r.status_code == 200, r.text
        d = ultima()
        assert d["comissao"] == liquida and d["comissao_bruta"] == cinco, (digitada, d)
        # o desconto do corretor NÃO baixa o preço do lote no contrato (16/11)
        import io
        from pypdf import PdfReader
        from app.documentos_gerados import formatar_valor
        texto = " ".join(" ".join(pg.extract_text() for pg in PdfReader(io.BytesIO(r.content)).pages[:4]).split())
        assert f"R$ {formatar_valor(prop['valor_proposto'])}" in texto
        assert f"R$ {formatar_valor(prop['valor_proposto'] - 500)}" not in texto
    assert ultima()["comissao_digitada_liquida"] is True


def _fp_sem_entrada():
    return {"sinal": None, "sinal_forma": "sem_entrada", "sinal_meio": None, "sinal_vencimento": None,
            "chave_valor": None, "valor_proposto": 85490.0, "dividido_em_parcelas": 100, "valor_parcela": "854,90",
            "confirma_valor_fora_tabela": True}


def test_sem_entrada_so_o_financeiro(cliente_api):
    """24/11: venda sem entrada (funcionário) -- corretor não consegue."""
    api, sb = cliente_api  # corretor comum
    r = api.post("/crm/propostas", json=payload(**_fp_sem_entrada()))
    assert r.status_code == 403 and "financeiro" in r.text
    assert not sb.banco.get("propostas")
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    r = api.post("/crm/propostas", json=payload(**_fp_sem_entrada()))
    assert r.status_code == 200, r.text
    gravada = sb.banco["propostas"][0]
    assert gravada["condicoes_pagamento"] == "Sem entrada + 100x de R$ 854,90"
    assert gravada["dados_qualificacao"]["forma_pagamento"]["sinal"] is None


def test_empresa_compradora_do_formulario_ao_contrato(cliente_api):
    """05/12: proposta de empresa (representante casado) é aceita, guarda
    tipo/empresa e o contrato do Porto Franco sai em nome da empresa."""
    api, sb = cliente_api
    corpo = payload()
    corpo["dados_qualificacao"].update({
        "tipo_pessoa": "pj", "tem_conjuge": False, "estado_civil": "casado",
        "empresa": {"razao_social": "D&B Consultoria Ltda", "cnpj": "11.222.333/0001-81", "cargo_representante": "sócio-administrador"},
        "proponente": {"nome": "Representante Teste", "cpf_cnpj": "52998224725", "rg": "1", "nacionalidade": "brasileiro",
                       "profissao": "Empresário", "data_nascimento": "1980-01-01"},
    })
    r = api.post("/crm/propostas", json=corpo)
    assert r.status_code == 200, r.text
    dq_gravado = sb.banco["propostas"][0]["dados_qualificacao"]
    assert dq_gravado["tipo_pessoa"] == "pj" and dq_gravado["empresa"]["cnpj"] == "11.222.333/0001-81"
    # CNPJ errado é barrado
    ruim = copy.deepcopy(corpo)
    ruim["dados_qualificacao"]["empresa"]["cnpj"] = "11.222.333/0001-00"
    r2 = api.post("/crm/propostas", json=ruim)
    assert r2.status_code == 422 and "CNPJ" in r2.text, r2.text

    # contrato: aprova e emite pelo financeiro
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    prop = sb.banco["propostas"][0]
    assert api.patch(f"/crm/propostas/{prop['id']}/status", json={"status": "aprovada"}).status_code == 200
    prop["lote"] = {**sb.banco["lotes"][0], "identificador": "Q10-L8", "quadra": "10", "lote_numero": "8",
                    "tamanho_m2": 300, "condominio": {"nome": "Porto Franco"}}
    prop["cliente"] = {"nome": "D&B Consultoria Ltda", "cpf": "11222333000181"}
    prop["corretor"] = {"nome": "Corretor", "cpf_cnpj": "52998224725", "creci": "123"}
    sb.banco["lotes_memorial"] = [{"condominio_slug": "porto-franco", "quadra": "10", "lote_numero": 8,
                                   "area_privativa": 300.0, "area_comum": 135.24, "area_real": 435.24,
                                   "area_texto": "Área privativa: 300,00m²", "confrontacoes": ["a", "b", "c", "d"]}]
    r = api.get(f"/crm/propostas/{prop['id']}/contrato?comissao=0&data=2026-12-05")
    assert r.status_code == 200, r.text
    import io
    from pypdf import PdfReader
    texto = " ".join(" ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(r.content)).pages).split())
    assert "NOME (RAZÃO SOCIAL): D&B CONSULTORIA LTDA" in texto
    assert "CNPJ: 11.222.333/0001-81" in texto
    assert "Representada por Representante Teste – CPF 529.982.247-25" in texto


def test_corrigir_dados_de_empresa_mantem_a_empresa_no_cadastro_do_cliente(cliente_api):
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    dq = _dq_corrigido()
    dq.update({"tipo_pessoa": "pj", "tem_conjuge": False, "conjuge": None,
               "empresa": {"razao_social": "D&B Consultoria Ltda", "cnpj": "11.222.333/0001-81"}})
    r = api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": dq, "motivo": "virou empresa"})
    assert r.status_code == 200, r.text
    assert sb.banco["clientes"][0]["nome"] == "D&B Consultoria Ltda"
    assert sb.banco["clientes"][0]["cpf"] == "11222333000181"


def test_memorial_do_rancho_texas_vem_do_arquivo_quando_o_banco_nao_tem():
    from app.routers.crm import _memorial_do_lote

    class SemBanco:
        def table(self, *_):
            raise RuntimeError("sem tabela")

    m = _memorial_do_lote(SemBanco(), "rancho-texas", {"quadra": "77", "lote_numero": 77})
    assert m["area_privativa"] == 907.88
    assert m["confrontacoes"][0] == "25,03m de frente com a Alameda Indiana"
    assert _memorial_do_lote(SemBanco(), "rancho-texas", {"quadra": "999", "lote_numero": 999}) is None
    assert _memorial_do_lote(SemBanco(), "porto-franco", {"quadra": "1", "lote_numero": 1}) is None


def test_correcao_usa_a_tabela_gravada_na_proposta_preco_da_black(cliente_api):
    """07/12: proposta feita no preço da Black (tabela gravada 89.990) e o lote
    subiu depois (95.000). Corrigir os dados não pode cobrar a tabela nova."""
    api, sb = cliente_api
    app.dependency_overrides[get_current_corretor] = lambda: ADMIN
    _semear_0003(sb)
    p = sb.banco["propostas"][0]
    p["dados_qualificacao"]["forma_pagamento"] = {**_dq_corrigido()["forma_pagamento"], "valor_tabela": 89990.0}
    p["valor_proposto"] = 89990.0
    sb.banco["lotes"][0]["valor_total"] = 95000.0
    r = api.put("/crm/propostas/p3/dados", json={"dados_qualificacao": _dq_corrigido()})
    assert r.status_code == 200, r.text
    fp = sb.banco["propostas"][0]["dados_qualificacao"]["forma_pagamento"]
    assert fp["valor_tabela"] == 89990.0 and sb.banco["propostas"][0]["valor_proposto"] == 89990.0
