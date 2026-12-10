"""Geração do PDF de proposta de compra e venda em papel timbrado.

Não é o contrato definitivo (isso segue dependendo do modelo jurídico da
imobiliária) - é um documento de proposta comercial: identifica lote, cliente,
corretor e as condições (valores, entrada, parcelas) propostas, pra formalizar
e enviar ao cliente antes da negociação virar contrato.
"""

import io
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

from fpdf import FPDF

from .cadastro_proposta import tem_conjuge
from .plano_pagamento import MEIOS_PAGAMENTO, fmt_brl, fmt_data, ler_plano, texto_curto_parcelas, texto_grupos_parcelas
from .texto_seguro import ajustar_para_latin1

logger = logging.getLogger(__name__)

LOGO_PATH = Path(__file__).parent / "assets" / "castel-logo.png"

# Logo de cada empreendimento (além da Castel) — usado no relatório de visão
# geral quando ele é filtrado por um empreendimento específico (ver
# gerar_visao_geral_pdf). Mapeado pelo slug do condomínio.
LOGO_POR_SLUG = {
    "rancho-texas": Path(__file__).parent / "assets" / "logo-rancho-texas.png",
    "porto-franco": Path(__file__).parent / "assets" / "logo-porto-franco.png",
}

AZUL = (26, 26, 74)
VERMELHO = (196, 42, 42)
CINZA = (110, 110, 120)
CINZA_CLARO = (240, 241, 245)

# CAUSA REAL do "gerar PDF" falhando com "Não foi possível conectar ao
# servidor" (100% reproduzível): a fonte core "Helvetica" só suporta
# latin-1. Qualquer texto livre (observações, nome, endereço...) com um
# travessão "—", aspas curvas, reticências "…" etc. — comuns em texto colado
# do WhatsApp/Word ou digitado com corretor automático — fazia o fpdf2
# lançar FPDFUnicodeEncodingException NO MEIO da geração. Essa exceção não
# tratada derrubava a resposta sem chegar a virar um HTTP normal, e o
# fetch() do painel via isso como "erro de rede" puro, indistinguível de
# servidor fora do ar. Ver normalize_text() abaixo, que corrige isso de vez
# pra qualquer campo de texto, atual ou futuro.
_TROCAS_CARACTERES = {
    "—": "-",   # — em dash
    "–": "-",   # – en dash
    "‘": "'",   # ‘
    "’": "'",   # ’
    "“": '"',   # “
    "”": '"',   # ”
    "…": "...", # …
    " ": " ",   # espaço sem quebra
    "•": "-",   # •
}


def _fmt_money(v: Optional[float]) -> str:
    if v is None:
        return "-"
    s = f"{v:,.2f}"
    s = s.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {s}"


def _fmt_area(v: Optional[float]) -> str:
    """'m²' fica sem o glifo de superscrito nas fontes core do PDF (some
    silenciosamente, sem erro) — por isso 'm2' em texto puro, não 'm²'."""
    if v is None:
        return "-"
    s = f"{v:,.2f}"
    s = s.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{s} m2"


def _fmt_emissor(pessoa: Optional[dict]) -> Optional[str]:
    """Linha de auditoria: quem gerou o documento e com que nível de acesso.
    Hífen normal, não travessão — a fonte core do PDF não tem o glifo "—"."""
    if not pessoa or not pessoa.get("nome"):
        return None
    papel = (pessoa.get("papel") or "-").upper()
    return f"Gerado por {pessoa['nome']} - perfil: {papel}"


def _fmt_data(dt: Optional[str]) -> str:
    if not dt:
        return "-"
    try:
        return datetime.fromisoformat(dt.replace("Z", "+00:00")).strftime("%d/%m/%Y")
    except Exception:
        return "-"


class _CastelPDF(FPDF):
    """Base do papel timbrado Castel — cada documento só troca o título do
    cabeçalho e o aviso do rodapé (ver TITULO/RODAPE nas subclasses)."""

    TITULO = ""
    RODAPE = ""
    # Rastro de auditoria: quem gerou o documento + o nível de perfil (admin/
    # corretor). Setado na instância (não na classe) antes do add_page() —
    # ver gerar_proposta_pdf/gerar_visao_geral_pdf. Aparece em toda página.
    EMISSOR: Optional[str] = None
    # Logo do empreendimento específico (além da Castel) — setado por
    # instância antes do add_page() quando o documento é de um empreendimento
    # só (ver gerar_visao_geral_pdf). None = mostra só a logo Castel.
    LOGO_EMPREENDIMENTO: Optional[Path] = None
    # Número/versão do documento (hoje só a Proposta usa, ver
    # gerar_proposta_pdf) — "Nº 0001-v2", desenhado logo abaixo do título.
    # None = não desenha nada (relatórios sem número próprio continuam iguais).
    NUMERO_DOC: Optional[str] = None

    def normalize_text(self, text: str) -> str:
        """Sobrescreve o normalize_text do fpdf2 (chamado por cell/multi_cell
        antes de desenhar QUALQUER texto) pra nunca mais lançar
        FPDFUnicodeEncodingException — troca os caracteres comuns fora do
        latin-1 (ver _TROCAS_CARACTERES) e, pra qualquer outro que sobrar,
        substitui pelo "?" em vez de derrubar a geração inteira do PDF."""
        if not self.is_ttf_font and self.core_fonts_encoding:
            # letra estilizada / espaço invisível (ex.: nome colado do
            # WhatsApp) vira a letra simples em vez de "?" (29/10)
            text = ajustar_para_latin1(text)
            for original, troca in _TROCAS_CARACTERES.items():
                text = text.replace(original, troca)
            return text.encode(self.core_fonts_encoding, "replace").decode("latin-1")
        return text

    def header(self):
        if LOGO_PATH.exists():
            self.image(str(LOGO_PATH), x=15, y=12, w=45)
        largura_direita = self.w - 15
        if self.LOGO_EMPREENDIMENTO and Path(self.LOGO_EMPREENDIMENTO).exists():
            logo_w = 30
            self.image(str(self.LOGO_EMPREENDIMENTO), x=self.w - 15 - logo_w, y=10, w=logo_w)
            largura_direita = self.w - 15 - logo_w - 6
        self.set_xy(0, 14)
        self.set_font("Helvetica", "B", 16)
        self.set_text_color(*AZUL)
        self.cell(largura_direita, 8, self.TITULO, align="R", new_x="LMARGIN", new_y="NEXT")
        y_linha = 22
        if self.NUMERO_DOC:
            self.set_xy(0, y_linha)
            self.set_font("Helvetica", "B", 10)
            self.set_text_color(*VERMELHO)
            self.cell(largura_direita, 6, self.NUMERO_DOC, align="R", new_x="LMARGIN", new_y="NEXT")
            y_linha += 6
        self.set_xy(0, y_linha)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(*CINZA)
        self.cell(
            largura_direita,
            6,
            datetime.now().strftime("Emitido em %d/%m/%Y às %H:%M"),
            align="R",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        y_linha += 6
        if self.EMISSOR:
            self.set_xy(0, y_linha)
            self.set_font("Helvetica", "BI", 8.5)
            self.set_text_color(*VERMELHO)
            self.cell(largura_direita, 5, self.EMISSOR, align="R", new_x="LMARGIN", new_y="NEXT")
            y_linha += 6
        # Linha divisória e início do corpo — antes eram valores fixos
        # (34/42), certos só quando "Emitido em" + EMISSOR eram as únicas
        # duas linhas possíveis abaixo do título. NUMERO_DOC (Nº da proposta)
        # é uma terceira linha opcional que empurra as demais pra baixo —
        # calculando a partir de y_linha em vez de um número fixo, a régua
        # (linha azul) e o início do corpo do documento acompanham, não
        # importa quantas linhas o cabeçalho desta página tiver.
        self.set_draw_color(*AZUL)
        self.set_line_width(0.6)
        self.line(15, y_linha, self.w - 15, y_linha)
        self.set_y(y_linha + 8)

    def footer(self):
        self.set_y(-20)
        self.set_draw_color(*CINZA_CLARO)
        self.line(15, self.get_y(), self.w - 15, self.get_y())
        self.set_font("Helvetica", "I", 7.5)
        self.set_text_color(*CINZA)
        self.set_y(-16)
        self.multi_cell(0, 4, self.RODAPE, align="C")

    def _garante_espaco(self, altura: float):
        """Quebra a página ANTES de desenhar, se o bloco não couber inteiro
        no que resta dela — sem isso, uma `linha()`/`secao()` que estoura o
        fim da página é cortada ao meio pela quebra automática do fpdf
        (rótulo fica numa página, valor aparece sozinho na próxima)."""
        if self.get_y() + altura > self.page_break_trigger:
            self.add_page()

    def _estima_linhas(self, texto: str, largura_mm: float) -> int:
        """Estimativa (não exata) de quantas linhas um texto vai ocupar numa
        coluna de `largura_mm`, só pra reservar altura suficiente antes de
        desenhar — não precisa ser pixel-perfeito, só não subestimar muito."""
        texto = str(texto or "")
        if not texto:
            return 1
        caracteres_por_linha = max(int(largura_mm / 1.9), 10)
        # cada quebra de linha explícita conta (lista de lotes, 06/12)
        return sum(max(1, -(-len(parte) // caracteres_por_linha)) for parte in texto.split("\n"))

    def secao(self, titulo: str):
        self._garante_espaco(20)
        self.ln(3)
        self.set_font("Helvetica", "B", 10.5)
        self.set_text_color(*AZUL)
        self.cell(0, 7, titulo.upper(), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*VERMELHO)
        self.set_line_width(0.8)
        self.line(15, self.get_y(), 40, self.get_y())
        self.ln(3)

    def _rotulo_valor(self, x: float, y: float, label: str, valor: str, largura: float):
        """Desenha um campo em duas linhas empilhadas (rótulo pequeno em cima,
        valor embaixo) numa posição x/y fixa — não mexe no cursor "de fluxo"."""
        self.set_xy(x, y)
        self.set_font("Helvetica", "B", 8)
        self.set_text_color(*CINZA)
        self.cell(largura, 4, label.upper())
        self.set_xy(x, y + 4.3)
        self.set_font("Helvetica", "", 10.5)
        self.set_text_color(30, 30, 35)
        self.multi_cell(largura, 5, valor)

    def linha(self, label1: str, valor1: str, label2: Optional[str] = None, valor2: Optional[str] = None):
        """Uma linha de campos (um ou dois lado a lado) e avança o cursor pro
        próximo bloco, já contando o espaço que o texto ocupou. Garante que
        rótulo+valor sempre caem na mesma página (ver _garante_espaco)."""
        largura1 = 88 if label2 else 180
        n1 = self._estima_linhas(valor1, largura1)
        n2 = self._estima_linhas(valor2, 85) if label2 else 0
        self._garante_espaco(4.3 + max(n1, n2, 1) * 5 + 4)

        y0 = self.get_y()
        self._rotulo_valor(15, y0, label1, valor1, largura1)
        y_fim = self.get_y()
        if label2:
            self._rotulo_valor(110, y0, label2, valor2 or "-", 85)
            y_fim = max(y_fim, self.get_y())
        self.set_xy(15, y_fim + 3)


class _PropostaPDF(_CastelPDF):
    """Reproduz o layout do formulário em papel (Proposta de Compra/Venda
    Castel, operado com a JR Imóveis) — uma grade de campos com borda
    própria (rótulo em cima, valor embaixo), não os "cartões" com seção
    usados no relatório de visão geral. Ver `campo_grade`/`campo_titulo`."""

    TITULO = "PROPOSTA DE COMPRA E VENDA"
    RODAPE = (
        "Este documento é uma proposta comercial e não constitui contrato de compra e venda. "
        "Valores e condições sujeitos à confirmação e disponibilidade do lote no momento da formalização."
    )

    def campo_grade(self, *campos: tuple[str, str, float]):
        """Uma linha da grade: um ou mais campos lado a lado, cada um numa
        caixa com borda própria (rótulo pequeno em cima, valor embaixo) —
        igual ao formulário em papel. `campos`: cada um (rótulo, valor, peso
        de largura relativo dentro da linha)."""
        x0 = 15
        largura_total = self.w - 30
        soma_pesos = sum(peso for _, _, peso in campos)
        larguras = [largura_total * (peso / soma_pesos) for _, _, peso in campos]
        linhas = [self._estima_linhas(valor or "-", w - 4.4) for (_, valor, _), w in zip(campos, larguras)]
        altura = 5.6 + max(linhas) * 4.2 + 1.6
        self._garante_espaco(altura)
        y = self.get_y()
        x = x0
        for (label, valor, _), w in zip(campos, larguras):
            self.set_draw_color(180, 183, 192)
            self.set_line_width(0.25)
            self.rect(x, y, w, altura)
            self.set_xy(x + 2.2, y + 1.3)
            self.set_font("Helvetica", "B", 7.3)
            self.set_text_color(*CINZA)
            self.cell(w - 4.4, 3.4, label.upper())
            self.set_xy(x + 2.2, y + 5.1)
            self.set_font("Helvetica", "", 9.3)
            self.set_text_color(20, 20, 25)
            self.multi_cell(w - 4.4, 4.2, valor or "-")
            x += w
        self.set_xy(x0, y + altura)

    def campo_titulo(self, texto: str):
        """Cabeçalho de bloco dentro da grade (ex.: 'Dados complementares
        para contrato', 'Forma de pagamento') — negrito, sem caixa, igual ao
        formulário em papel."""
        self._garante_espaco(7.5)
        self.ln(1.5)
        self.set_font("Helvetica", "B", 9.7)
        self.set_text_color(*AZUL)
        self.cell(0, 6, texto.upper(), new_x="LMARGIN", new_y="NEXT")


ESTADO_CIVIL_LABEL = {
    "solteiro": "Solteiro(a)",
    "casado": "Casado(a)",
    "uniao_estavel": "União estável",
    "viuvo": "Viúvo(a)",
    "divorciado": "Divorciado(a)",
    "outros": "Outros",
}

# Mesmo texto/condições exigidas do modelo em papel (Proposta de Compra/Venda
# Castel, operada em conjunto com a JR Imóveis | A&S Imobiliária) — ver
# painel-mudancas: adaptação do modelo real enviado pelo cliente.
DISCLAIMER_PROPOSTA = (
    "1. Todas as parcelas acima descritas serao corrigidas mensalmente pela variacao do INCC ate a entrega, "
    "e apos a entrega do lote, pelo IGPM/FGV + 1% a.m. (um por cento ao mes) sobre o saldo devedor.\n"
    "2. Esta proposta so sera aceita com copia legivel dos seguintes documentos: identidade (RG), CPF, "
    "comprovante de residencia do proponente, certidao de nascimento ou casamento, comprovante de renda "
    "e, em caso de casamento, os documentos do conjuge (RG e CPF).\n\n"
    "Estou de pleno acordo com esta proposta e comprometo-me a mante-la nas condicoes dos dados acima mencionados."
)

RODAPE_JR_IMOVEIS = (
    "JR IMOVEIS | A&S IMOBILIARIA\n"
    "Av. Joao da Escossia, 176 - Jr Center - Nova Betania - Mossoro/RN - CEP: 59.607-330\n"
    "Fones: (84) 3317-3493 / (84) 3312-4885 - www.jrcenter.com.br"
)


def _fmt_data_livre(v: Optional[str]) -> str:
    """Datas do formulário do cliente podem chegar como 'YYYY-MM-DD' (input
    date do navegador) ou já em texto livre — tenta o formato ISO primeiro,
    cai pro texto puro se não bater."""
    if not v:
        return "-"
    try:
        return datetime.strptime(v[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except Exception:
        return v


def _endereco_linha1(end: dict) -> str:
    partes = [end.get("rua"), end.get("complemento")]
    return ", ".join(p for p in partes if p) or "-"


def _cidade_uf(end: dict) -> str:
    cidade, estado = end.get("cidade"), end.get("estado")
    if cidade and estado:
        return f"{cidade}/{estado}"
    return cidade or estado or "-"


def _checkbox_linha(opcoes: list[str], selecionado: Optional[str]) -> str:
    """'( X ) Casado(a)   (   ) Solteiro(a) ...' — mesma marcação por
    parênteses do formulário em papel (lá, preenchida à mão)."""
    return "     ".join(f"({'X' if o == selecionado else ' '}) {o}" for o in opcoes)


MESES_PT = [
    "", "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
]


def gerar_proposta_pdf(
    *,
    proposta: dict,
    lote: dict,
    cliente: dict,
    corretor: Optional[dict],
    condominio_nome: str,
    gerado_por: Optional[dict] = None,
    dados_qualificacao: Optional[dict] = None,
) -> bytes:
    """Gera a Proposta de Compra/Venda em papel timbrado Castel (mantendo a
    JR Imóveis | A&S Imobiliária, parceira nas vendas, no rodapé — igual ao
    modelo em papel). Quando a proposta veio de uma qualificação de cliente
    (formulário público preenchido + documentos), `dados_qualificacao` traz
    todos os campos extras (RG, endereços, cônjuge, forma de pagamento
    detalhada); sem isso, cai de volta pro resumo simples (proposta criada
    manualmente pelo painel, sem qualificação)."""
    dq = dados_qualificacao or {}
    proponente = dq.get("proponente") or {}
    conjuge = dq.get("conjuge") or {}
    end_res = dq.get("endereco_residencial") or {}
    end_com = dq.get("endereco_comercial") or {}
    fp = dq.get("forma_pagamento") or {}
    estado_civil = dq.get("estado_civil")

    pdf = _PropostaPDF(format="A4", unit="mm")
    pdf.EMISSOR = _fmt_emissor(gerado_por)
    numero = proposta.get("numero")
    if numero is not None:
        pdf.NUMERO_DOC = f"Nº {numero:04d}-v{proposta.get('versao') or 1}"
    pdf.set_auto_page_break(auto=True, margin=26)
    pdf.add_page()

    # Grade de campos com borda própria (rótulo em cima, valor embaixo) —
    # mesma estrutura e ordem do formulário em papel (Proposta de
    # Compra/Venda Castel, operada com a JR Imóveis), campo a campo.
    pdf.campo_grade(
        ("Empreendimento", condominio_nome, 2),
        ("Quadra(s)", lote.get("quadra") or "-", 1),
        ("Lote(s)", f"{len(lote['lotes_lista'])} lotes (lista abaixo)" if len(lote.get("lotes_lista") or []) > 1
         else lote.get("identificador", "-"), 1),
        ("Área (m²)", _fmt_area(lote.get("tamanho_m2")), 1),
    )
    if len(lote.get("lotes_lista") or []) > 1:
        # Vários lotes na mesma proposta (06/12): um por linha, com área e
        # valor de tabela; os campos acima já trazem a soma.
        pdf.campo_grade((
            f"Lotes desta proposta ({len(lote['lotes_lista'])})",
            "\n".join(
                f"{lo.get('identificador') or lo.get('lote_numero') or '-'}  |  {_fmt_area(lo.get('tamanho_m2'))}"
                f"  |  {_fmt_money(lo.get('valor_total'))}"
                for lo in lote["lotes_lista"]
            ),
            1,
        ))

    if dq.get("tipo_pessoa") == "pj":
        # Comprador empresa (05/12): a empresa e, abaixo, o representante legal
        empresa = dq.get("empresa") or {}
        pdf.campo_grade(
            ("Empresa compradora (razão social)", empresa.get("razao_social") or cliente.get("nome") or "-", 2),
            ("CNPJ", empresa.get("cnpj") or "-", 1),
        )
        pdf.campo_grade(("Representante legal", proponente.get("nome") or "-", 2), ("Cargo", empresa.get("cargo_representante") or "-", 1))
    else:
        pdf.campo_grade(("Proponente", proponente.get("nome") or cliente.get("nome") or "-", 1))
    if dq:
        pdf.campo_grade(
            ("RG", proponente.get("rg") or "-", 1),
            ("Órgão expedidor", proponente.get("orgao_expedidor") or "-", 1),
            ("CPF/CNPJ", proponente.get("cpf_cnpj") or cliente.get("cpf") or "-", 1),
            ("Data de nascimento", _fmt_data_livre(proponente.get("data_nascimento")), 1),
        )
        pdf.campo_grade(("Nacionalidade", proponente.get("nacionalidade") or "-", 1))
        pdf.campo_grade(
            ("E-mail", proponente.get("email") or cliente.get("email") or "-", 2),
            ("Profissão", proponente.get("profissao") or "-", 1),
        )
        opcoes_estado_civil = [ESTADO_CIVIL_LABEL[v] for v in ("solteiro", "casado", "uniao_estavel", "viuvo", "divorciado", "outros")]
        pdf.campo_grade(("Estado civil", _checkbox_linha(opcoes_estado_civil, ESTADO_CIVIL_LABEL.get(estado_civil)), 1))
    else:
        pdf.campo_grade(
            ("CPF/CNPJ", cliente.get("cpf") or "-", 1),
            ("Contato", cliente.get("telefone") or cliente.get("email") or "-", 1),
        )

    if tem_conjuge(dados_qualificacao or {}):
        pdf.campo_grade(("Cônjuge / companheiro(a)", conjuge.get("nome") or "-", 1))
        pdf.campo_grade(
            ("RG", conjuge.get("rg") or "-", 1),
            ("Órgão expedidor", conjuge.get("orgao_expedidor") or "-", 1),
            ("CPF/CNPJ", conjuge.get("cpf_cnpj") or "-", 1),
            ("Data de nascimento", _fmt_data_livre(conjuge.get("data_nascimento")), 1),
        )
        pdf.campo_grade(("Nacionalidade", conjuge.get("nacionalidade") or "-", 1))
        pdf.campo_grade(
            ("E-mail", conjuge.get("email") or "-", 2),
            ("Profissão", conjuge.get("profissao") or "-", 1),
        )

    if end_res.get("rua") or end_res.get("bairro"):
        pdf.campo_grade(("Endereço residencial (Rua/Avenida)", _endereco_linha1(end_res), 1))
        pdf.campo_grade(
            ("Número", end_res.get("numero") or "-", 1),
            ("Complemento", end_res.get("complemento") or "-", 2),
        )
        pdf.campo_grade(
            ("Bairro", end_res.get("bairro") or "-", 1),
            ("Cidade", end_res.get("cidade") or "-", 1),
            ("Estado", end_res.get("estado") or "-", 1),
            ("CEP", end_res.get("cep") or "-", 1),
        )

    if dq.get("endereco_comercial_nao_possui"):
        pdf.campo_grade(("Endereço comercial", "Não possui", 1))
    elif end_com.get("rua") or end_com.get("bairro"):
        pdf.campo_grade(("Endereço comercial (Rua/Avenida)", _endereco_linha1(end_com), 1))
        pdf.campo_grade(
            ("Número", end_com.get("numero") or "-", 1),
            ("Complemento", end_com.get("complemento") or "-", 2),
        )
        pdf.campo_grade(
            ("Bairro", end_com.get("bairro") or "-", 1),
            ("Cidade", end_com.get("cidade") or "-", 1),
            ("Estado", end_com.get("estado") or "-", 1),
            ("CEP", end_com.get("cep") or "-", 1),
        )
        # Mesmo campo "Comercial ( ) / Residencial ( )" da lateral do
        # formulário em papel — só faz sentido perguntar quando existe um
        # endereço comercial pra escolher entre os dois.
        corresp = dq.get("endereco_correspondencia")
        if corresp:
            pdf.campo_grade(("Endereço para correspondência", "Comercial" if corresp == "comercial" else "Residencial", 1))

    if dq.get("telefone_residencial") or dq.get("telefone_comercial") or dq.get("telefone_celular") or dq.get("telefone_recados"):
        pdf.campo_titulo("Dados complementares para contrato")
        pdf.campo_grade(
            ("Telefone residencial", dq.get("telefone_residencial") or "-", 1),
            ("Telefone comercial", dq.get("telefone_comercial") or "-", 1),
            ("Telefone celular", dq.get("telefone_celular") or cliente.get("telefone") or "-", 1),
        )
        pdf.campo_grade(
            ("Telefone para recados", dq.get("telefone_recados") or "-", 1),
            ("Falar com", dq.get("falar_com") or "-", 1),
        )

    pdf.campo_titulo("Corretor responsável")
    if corretor:
        pdf.campo_grade(
            ("Nome", corretor.get("nome") or "-", 1),
            ("Contato", " · ".join(filter(None, [corretor.get("telefone"), corretor.get("email")])) or "-", 1),
        )
    else:
        pdf.campo_grade(("Corretor", "Lead ainda sem corretor responsável definido.", 1))

    pdf.campo_titulo("Forma de pagamento")
    a_vista = fp.get("a_vista")
    plano = ler_plano(fp)
    if dq:
        pdf.campo_grade(
            ("À vista", _checkbox_linha(["Sim", "Não"], "Sim" if a_vista else ("Não" if a_vista is False else None)), 1),
            ("Renda informada", f"R$ {fmt_brl(plano.renda)}" if plano.renda else (fp.get("renda") or "-"), 1),
        )
    pdf.campo_grade(
        ("Valor de tabela do lote", _fmt_money(lote.get("valor_total")), 1),
        ("Valor proposto", _fmt_money(proposta.get("valor_proposto") or fp.get("valor_proposto")), 1),
    )
    # Desconto na entrada (18/11): o preço do contrato é o valor proposto
    # cheio; o cliente paga a entrada menos o desconto, que sai da comissão.
    _vp_pdf = proposta.get("valor_proposto") or fp.get("valor_proposto")
    _abat = plano.abatimento_no_preco(_vp_pdf) if plano.estruturado else 0.0
    if _abat:
        pdf.campo_grade(
            ("Desconto na entrada (sai da comissão)", _fmt_money(_abat), 1),
            ("Total pago pelo cliente", _fmt_money(round(float(_vp_pdf) - _abat, 2)), 1),
        )
    if plano.estruturado and a_vista:
        pdf.campo_grade(
            ("Pagamento à vista via", MEIOS_PAGAMENTO.get(plano.avista_meio or "", "-"), 1),
            ("Data do pagamento", fmt_data(plano.avista_data), 1),
        )
    elif plano.estruturado and a_vista is False:
        if plano.entrada_forma == "parcelada" and plano.entrada_parcelas > 1:
            forma_entrada = f"Parcelada: {texto_curto_parcelas(plano.entrada_valores)}"
            data_rot = "1ª parcela da entrada em"
        elif plano.entrada_forma == "mista" and plano.saldo_valores:
            forma_entrada = (f"R$ {fmt_brl(plano.entrada_avista)} à vista + saldo em {texto_curto_parcelas(plano.saldo_valores)}"
                             f" (1ª em {fmt_data(plano.entrada_resto_primeira)})")
            data_rot = "Parte à vista paga em"
        else:
            forma_entrada = "Pagamento único"
            data_rot = "Entrada paga em"
        if plano.sem_entrada:
            # venda sem entrada (24/11): o preço todo nas parcelas mensais
            pdf.campo_grade(
                ("Entrada (sinal/arras)", "Não há (venda sem entrada)", 1),
                ("Forma da entrada", "-", 1),
            )
        else:
            pdf.campo_grade(
                ("Entrada (sinal/arras)", f"R$ {fmt_brl(plano.entrada)}", 1),
                ("Forma da entrada", forma_entrada, 1),
            )
            pdf.campo_grade(
                ("Entrada paga via", MEIOS_PAGAMENTO.get(plano.entrada_meio or "", "-"), 1),
                (data_rot, fmt_data(plano.entrada_data), 1),
                ("Banco/Agência", " / ".join(p for p in [fp.get("sinal_banco"), fp.get("sinal_agencia")] if p) or "-", 1),
            )
        pdf.campo_grade(
            ("Parcelas mensais", texto_grupos_parcelas(plano.parcelas_grupos) if plano.parcelas_grupos
             else f"{plano.parcelas}x de R$ {fmt_brl(plano.parcela_valor)}", 1),
            ("1ª parcela em", fmt_data(plano.primeira_parcela), 1),
            ("Dia de vencimento", plano.dia_vencimento or "-", 1),
        )
        if plano.balao_qtd or plano.financiamento:
            # Casas do Veneza (29/10): balões anuais + saldo por financiamento.
            pdf.campo_grade(
                ("Balões", f"{plano.balao_qtd or 0}x de R$ {fmt_brl(plano.balao_valor or 0)}" if plano.balao_qtd else "Não há", 1),
                ("Financiamento bancário", f"R$ {fmt_brl(plano.financiamento)}" if plano.financiamento else "Não há", 1),
                ("Chave (entrega)", f"R$ {fmt_brl(plano.chave)}" if plano.chave else "Não há", 1),
            )
            pdf.campo_grade(
                ("Total conferido (entrada + parcelas + balões + financiamento)", f"R$ {fmt_brl(plano.total_calculado)}", 3),
            )
        else:
            pdf.campo_grade(
                ("Chave (entrega)", f"R$ {fmt_brl(plano.chave)}" if plano.chave else "Não há", 1),
                ("Total conferido (entrada + parcelas + chave)", f"R$ {fmt_brl(plano.total_calculado)}", 2),
            )
    elif a_vista is False:
        # proposta antiga (antes do formulário de 02/10): campos como vieram
        if fp.get("sinal") or fp.get("sinal_banco"):
            pdf.campo_grade(
                ("Sinal", fp.get("sinal") or "-", 1),
                ("Banco/Agência do sinal", " / ".join(p for p in [fp.get("sinal_banco"), fp.get("sinal_agencia")] if p) or "-", 1),
            )
        pdf.campo_grade(
            ("Dividido em parcelas de", f"{fp['dividido_em_parcelas']}x de {fp.get('valor_parcela') or '-'}" if fp.get("dividido_em_parcelas") else "-", 1),
            ("Vencimento", fp.get("vencimento") or "-", 1),
            ("1ª parcela em", _fmt_data_livre(fp.get("primeiro_mes")), 1),
        )
        if fp.get("intercaladas_valor") or fp.get("intercaladas_vencimento_dia"):
            pdf.campo_grade(
                ("Parcelas intercaladas no valor de", fp.get("intercaladas_valor") or "-", 1),
                ("Dia de vencimento", fp.get("intercaladas_vencimento_dia") or "-", 1),
            )
    pdf.campo_grade(("Condições de pagamento (resumo)", proposta.get("condicoes_pagamento") or "A combinar", 1))

    observacoes = " ".join(filter(None, [fp.get("observacoes"), proposta.get("observacoes")]))
    if observacoes:
        pdf.campo_grade(("Obs", observacoes, 1))

    pdf.ln(4)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*CINZA)
    pdf.multi_cell(0, 4.1, DISCLAIMER_PROPOSTA)

    agora = datetime.now()
    pdf._garante_espaco(8)
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 9.5)
    pdf.set_text_color(30, 30, 35)
    pdf.cell(0, 6, f"Mossoró (RN), {agora.day} de {MESES_PT[agora.month]} de {agora.year}.", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(9)
    y = pdf.get_y()
    if y > 246:
        pdf.add_page()
        y = pdf.get_y() + 10
    pdf.set_draw_color(*CINZA)
    pdf.set_line_width(0.3)
    pdf.line(20, y, 90, y)
    pdf.line(120, y, 190, y)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*CINZA)
    pdf.set_xy(20, y + 2)
    pdf.cell(70, 5, "Proponente", align="C")
    pdf.set_xy(120, y + 2)
    pdf.cell(70, 5, "Imobiliária - CRECI", align="C")

    pdf.ln(16)
    pdf.set_font("Helvetica", "B", 7.5)
    pdf.set_text_color(*CINZA)
    pdf.multi_cell(0, 3.6, RODAPE_JR_IMOVEIS, align="C")

    out = pdf.output()
    return bytes(out)


# ---------------------------------------------------------------------------
# Relatório completo (proposta + documentos anexados) — usado por
# GET /crm/propostas/{id}/documento-completo (ver routers/crm.py). Mescla o
# PDF da proposta com cada documento anexado (RG, CPF, comprovantes...) num
# único arquivo, na ordem em que foram enviados. Documento que já é PDF entra
# com todas as páginas; imagem vira 1 página cheia com a foto.
# ---------------------------------------------------------------------------


def _detectar_tipo_por_assinatura(conteudo: bytes) -> str:
    """Mesma checagem de assinatura (magic bytes) usada no upload
    (documentos.py::_bate_assinatura), só que aqui pra IDENTIFICAR o tipo de
    um arquivo já salvo, não pra validar um tipo declarado — o registro em
    `documentos_proposta` guarda só a CATEGORIA do documento (rg, cpf...),
    não o content-type do arquivo, então não dá pra saber por ali se é PDF ou
    imagem."""
    if conteudo.startswith(b"%PDF-"):
        return "application/pdf"
    if conteudo.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if conteudo.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if conteudo[:4] == b"RIFF" and conteudo[8:12] == b"WEBP":
        return "image/webp"
    if conteudo[4:8] == b"ftyp":
        return "image/heic"
    return "application/octet-stream"


def _pagina_pdf_da_imagem(conteudo: bytes, tipo: str) -> Optional[bytes]:
    """Converte uma imagem (JPG/PNG/WEBP/HEIC) numa página de PDF só com ela,
    ocupando o quanto der da folha mantendo a proporção — pra virar 1 página
    do relatório completo. Retorna None se não conseguir abrir a imagem (ex.:
    arquivo corrompido) em vez de derrubar o relatório inteiro por causa de 1
    anexo ruim."""
    from PIL import Image

    if tipo == "image/heic":
        # Pillow sozinho não decodifica HEIC — precisa desse plugin
        # registrado antes do Image.open (ver requirements.txt).
        import pillow_heif

        pillow_heif.register_heif_opener()

    try:
        img = Image.open(io.BytesIO(conteudo))
        img.load()
    except Exception:
        logger.warning("Não foi possível abrir uma imagem (%s) pra incluir no relatório completo.", tipo)
        return None

    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")

    # Pillow desenha a página do PDF do tamanho da imagem, na resolução
    # (dpi) que a gente passar — não redimensiona a folha sozinho. Pra imagem
    # caber numa A4 com 10mm de margem, calcula o dpi que faz o tamanho em
    # pixels da imagem corresponder exatamente à área útil da folha (ou
    # menor, se a imagem já for pequena o bastante pra não precisar esticar).
    largura_pagina, altura_pagina = 595.28, 841.89  # A4 em pontos (72pt/polegada)
    margem = 28.35  # 10mm em pontos
    largura_util, altura_util = largura_pagina - 2 * margem, altura_pagina - 2 * margem
    dpi_base = 100.0
    largura_pt_no_dpi_base = img.width / dpi_base * 72
    altura_pt_no_dpi_base = img.height / dpi_base * 72
    fator = min(largura_util / largura_pt_no_dpi_base, altura_util / altura_pt_no_dpi_base, 1)
    dpi_final = dpi_base / fator if fator > 0 else dpi_base

    saida = io.BytesIO()
    img.save(saida, format="PDF", resolution=dpi_final)
    return saida.getvalue()


def montar_relatorio_completo(pdf_proposta: bytes, documentos: list[bytes]) -> bytes:
    """Mescla o PDF da proposta com os documentos anexados, nessa ordem:
    proposta primeiro, documentos depois (na ordem em que foram enviados —
    ver a consulta ordenada por enviado_em em routers/crm.py). Cada
    `documentos[i]` é o conteúdo bruto baixado do Storage, ainda sem saber se
    é PDF ou imagem — descoberto aqui pela assinatura dos bytes."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()

    leitor_proposta = PdfReader(io.BytesIO(pdf_proposta))
    for pagina in leitor_proposta.pages:
        writer.add_page(pagina)

    for conteudo in documentos:
        tipo = _detectar_tipo_por_assinatura(conteudo)
        if tipo == "application/pdf":
            try:
                leitor = PdfReader(io.BytesIO(conteudo))
                for pagina in leitor.pages:
                    writer.add_page(pagina)
            except Exception:
                logger.warning("Não foi possível ler um PDF anexado pra incluir no relatório completo.")
            continue
        if tipo == "application/octet-stream":
            # Nem PDF, nem imagem reconhecida (não deveria acontecer — o
            # upload já valida a assinatura antes de aceitar, ver
            # documentos.py::validar_e_ler) — pula em vez de quebrar tudo.
            logger.warning("Anexo com formato não reconhecido — pulando no relatório completo.")
            continue
        pagina_pdf = _pagina_pdf_da_imagem(conteudo, tipo)
        if pagina_pdf is None:
            continue
        leitor = PdfReader(io.BytesIO(pagina_pdf))
        for pagina in leitor.pages:
            writer.add_page(pagina)

    saida = io.BytesIO()
    writer.write(saida)
    return saida.getvalue()


# ---------------------------------------------------------------------------
# Relatório de disponibilidade (visão geral, só admin) — números consolidados
# por empreendimento seguidos da tabela completa e atualizada dos lotes.
# ---------------------------------------------------------------------------

STATUS_LOTE_LABEL = {"disponivel": "Disponível", "reservado": "Reservado", "vendido": "Vendido"}
# Mesma paleta sage/ochre/rust do painel (ver frontend/tailwind.config.js) —
# "vendido" também virou rust aqui pra bater com a tela (antes era cinza).
STATUS_LOTE_COR = {"disponivel": (31, 138, 87), "reservado": (193, 129, 11), "vendido": (196, 60, 60)}
# Fundo de linha inteira — a mesma cor do status acima, só que bem clareada
# (equivalente ao bg-{cor}/10 do CSS), pra reproduzir no PDF a mesma leitura
# visual "linha toda colorida" que a tabela de preços original tinha.
STATUS_LOTE_FUNDO = {
    "disponivel": (233, 243, 238),
    "reservado": (249, 242, 231),
    "vendido": (249, 236, 236),
}


def _chave_ordenacao_lote(lote: dict) -> tuple:
    """Ordena a tabela por quadra (numérica quando possível — "10" depois de
    "2", não antes) e, dentro da mesma quadra, pelo número do lote. Antes
    disso a tabela saía ordenada por `identificador` como texto puro
    ("LOTE 01 - QUADRA 1", "LOTE 01 - QUADRA 10", "LOTE 01 - QUADRA 11", ...,
    "LOTE 01 - QUADRA 2", ...) — lia como se as quadras estivessem
    embaralhadas. Quadra não-numérica (raro, mas o campo é texto livre) cai
    pro final, ordenada alfabeticamente entre si."""
    quadra = lote.get("quadra") or ""
    try:
        chave_quadra = (0, int(quadra))
    except (TypeError, ValueError):
        chave_quadra = (1, quadra)
    return (chave_quadra, lote.get("lote_numero") or 0, lote.get("identificador") or "")


class _RelatorioPDF(_CastelPDF):
    TITULO = "RELATÓRIO DE DISPONIBILIDADE"
    RODAPE = "Documento de uso interno, gerado automaticamente a partir dos dados cadastrados no sistema."

    def stats(self, itens: list[tuple[str, str]]):
        largura = (self.w - 30) / len(itens)
        y0 = self.get_y()
        for i, (label, valor) in enumerate(itens):
            x = 15 + i * largura
            self.set_xy(x, y0)
            self.set_font("Helvetica", "B", 8)
            self.set_text_color(*CINZA)
            self.cell(largura, 4, label.upper())
            self.set_xy(x, y0 + 4.3)
            self.set_font("Helvetica", "B", 13)
            self.set_text_color(*AZUL)
            self.cell(largura, 7, valor)
        self.set_xy(15, y0 + 13)

    # "Lote" alargado (30 -> 55mm) pra caber identificadores longos tipo
    # "LOTE 01 - QUADRA 11" sem cortar o texto (era o motivo do relatório
    # sair com a coluna cortada) — a folga saiu de colunas com valores
    # curtos (Tamanho, Entrada, Na entrega, Parcelamento, Prazo entrega,
    # Status), mantendo a soma dentro da largura útil da página (A4
    # paisagem, ~267mm).
    _LARGURAS = [18, 55, 25, 28, 23, 23, 36, 18, 25]
    _CABECALHO = [
        "Quadra",
        "Lote",
        "Tamanho",
        "Valor total",
        "Entrada",
        "Na entrega",
        "Parcelamento",
        "Prazo entrega",
        "Status",
    ]

    def _linha_cabecalho(self):
        self.set_font("Helvetica", "B", 8)
        self.set_fill_color(*AZUL)
        self.set_text_color(255, 255, 255)
        for w, titulo in zip(self._LARGURAS, self._CABECALHO):
            self.cell(w, 7, titulo, fill=True, align="L" if titulo in ("Quadra", "Lote") else "C")
        self.ln(7)
        self.set_font("Helvetica", "", 8)

    def tabela_lotes(self, lotes: list[dict]):
        self._linha_cabecalho()
        for lote in sorted(lotes, key=_chave_ordenacao_lote):
            if self.get_y() > self.h - 32:
                self.add_page()
                self._linha_cabecalho()
            # Linha inteira tingida pela cor do status (não mais zebra cinza/branco) —
            # mesma convenção visual da tela de Disponibilidade e da tabela de preços original.
            fundo = STATUS_LOTE_FUNDO.get(lote.get("status"), (255, 255, 255))
            self.set_fill_color(*fundo)
            self.set_text_color(30, 30, 35)
            parcelamento = (
                f"{lote.get('qtd_parcelas')}x de {_fmt_money(lote.get('parcela_mensal'))}"
                if lote.get("qtd_parcelas")
                else "-"
            )
            prazo = f"{lote['prazo_entrega_meses']} meses" if lote.get("prazo_entrega_meses") else "-"
            valores = [
                str(lote.get("quadra") or "-"),
                str(lote.get("identificador", "-")),
                _fmt_area(lote.get("tamanho_m2")),
                _fmt_money(lote.get("valor_total")),
                _fmt_money(lote.get("entrada")),
                _fmt_money(lote.get("entrega")),
                parcelamento,
                prazo,
            ]
            for w, valor, titulo in zip(self._LARGURAS, valores, self._CABECALHO):
                self.cell(w, 6.5, valor, fill=True, align="L" if titulo in ("Quadra", "Lote") else "C")
            self.set_text_color(*STATUS_LOTE_COR.get(lote.get("status"), (30, 30, 35)))
            self.set_font("Helvetica", "B", 8)
            self.cell(self._LARGURAS[-1], 6.5, STATUS_LOTE_LABEL.get(lote.get("status"), "-"), fill=True, align="C")
            self.set_font("Helvetica", "", 8)
            self.ln(6.5)


def gerar_visao_geral_pdf(
    *, resumo: list[dict], lotes_por_condominio: dict[str, list[dict]], gerado_por: Optional[dict] = None
) -> bytes:
    # Paisagem: a tabela de lotes tem 9 colunas (quadra, tamanho, valores,
    # parcelamento, prazo, status) — não cabe legível em retrato.
    pdf = _RelatorioPDF(format="A4", unit="mm", orientation="L")
    pdf.EMISSOR = _fmt_emissor(gerado_por)
    pdf.set_auto_page_break(auto=True, margin=24)

    # Cada empreendimento começa numa página nova — assim a logo do cabeçalho
    # (Castel + a do empreendimento) sempre corresponde ao que está naquela
    # página, mesmo quando o relatório sai com "todos os empreendimentos".
    for item in resumo:
        pdf.LOGO_EMPREENDIMENTO = LOGO_POR_SLUG.get(item.get("slug"))
        pdf.add_page()
        pdf.secao(item["nome"])
        pdf.stats(
            [
                ("Total de lotes", str(item["total_lotes"])),
                ("Disponíveis", str(item["disponiveis"])),
                ("Reservados", str(item["reservados"])),
                ("Vendidos", str(item["vendidos"])),
                ("Valor total vendido", _fmt_money(item["valor_total_vendido"])),
            ]
        )
        pdf.ln(2)
        pdf.tabela_lotes(lotes_por_condominio.get(item["condominio_id"], []))

    out = pdf.output()
    return bytes(out)
