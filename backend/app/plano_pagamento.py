"""Plano de pagamento da proposta: leitura, normalização e validação.

Por que existe (pedido de 02/10): a forma de pagamento era um monte de
campos de texto livre (sinal, parcelas, "1ª parcela em"...) sem nenhuma
conferência entre eles. Resultado real em produção: entrada "8.999" lida
como R$ 9,00, 1ª parcela "20/10/206", proposta de R$ 89,99 em vez de
R$ 89.990,00, e um resumo "100x de R$ 719,92" que não batia com "5x de
R$ 1.798,00" nos campos. Tudo isso foi parar no contrato.

Agora a proposta só é criada se o plano fechar:

    entrada + (nº de parcelas x valor da parcela) + chave = valor proposto

(casas do Veneza, 29/10: + balões anuais + financiamento bancário)

(no centavo), com entrada obrigatória (valor, forma
-- pagamento único ou parcelada --, meio e data), datas de verdade (nada de
ano "206") e confirmação explícita do corretor. A mesma regra roda no
navegador (frontend/src/lib/pagamento.ts) pra avisar na hora, e aqui no
servidor pra garantir que nada inconsistente seja gravado, mesmo que
alguém chame a API direto.

Todos os 661 lotes cadastrados seguem exatamente essa soma no plano de
tabela (conferido no banco em 02/10), então a regra não barra nenhuma
venda legítima.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

MEIOS_PAGAMENTO = {
    "pix": "PIX",
    "transferencia": "transferência bancária (TED)",
    "boleto": "boleto bancário",
    "cheque": "cheque",
    "dinheiro": "dinheiro",
}

# Valor proposto pode ser diferente da tabela (desconto negociado), mas fora
# dessa faixa é quase certamente dígito a mais/a menos -- bloqueia.
LIMITE_INFERIOR_TABELA = 0.5
LIMITE_SUPERIOR_TABELA = 1.5
MAX_PARCELAS_ENTRADA = 24
MAX_PARCELAS = 480
MAX_BALOES = 20
ANO_MIN, ANO_MAX = 2020, 2100


# --------------------------------------------------------------------------
# Valores e datas
# --------------------------------------------------------------------------

# Formatos aceitos (depois de tirar "R$" e espaços) -- os MESMOS de
# frontend/src/lib/pagamento.ts::lerValor:
#   8.999 / 8.999,00 / 1.234.567,8   (milhar com ponto, centavos com vírgula)
#   8999 / 8999,5 / 8999,50          (sem milhar, centavos com vírgula)
#   8999.5 / 8999.50                 (centavos com ponto, 1 ou 2 casas)
# Qualquer outra coisa ("8,999.00", "333,333", "1e3", "nan", "8999.",
# ",5", "1_000", negativo) é inválida -- melhor recusar e pedir pra digitar
# de novo do que adivinhar e o contrato sair com valor errado.
_RE_MILHAR_BR = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?")
_RE_SIMPLES_BR = re.compile(r"\d+(?:,\d{1,2})?")
_RE_DECIMAL_PONTO = re.compile(r"\d+\.\d{1,2}")


def normalizar_valor_br(texto: str) -> str:
    """'R$ 8.999,00' / '8.999' / '8999.50' / '8999,50' -> '8999.00' / '8999' /
    '8999.50' / '8999.50' (string pronta pro float()). Ponto seguido de
    EXATAMENTE 3 dígitos é separador de milhar no padrão brasileiro ("8.999" =
    oito mil novecentos e noventa e nove) -- antes isso virava 8,999 e o
    contrato da proposta 0002 saiu com "Entrada: R$ 9,00" (achado em 02/10).
    Formato não reconhecido -> "" (float("") levanta ValueError)."""
    limpo = str(texto).strip().replace("R$", "")
    limpo = re.sub(r"\s", "", limpo)
    if _RE_MILHAR_BR.fullmatch(limpo):
        return limpo.replace(".", "").replace(",", ".")
    if _RE_SIMPLES_BR.fullmatch(limpo):
        return limpo.replace(",", ".")
    if _RE_DECIMAL_PONTO.fullmatch(limpo):
        return limpo
    return ""


def valor(texto) -> Optional[float]:
    """Texto/número -> float (ou None se vazio/inválido)."""
    if texto is None or texto == "" or isinstance(texto, bool):
        return None
    if isinstance(texto, (int, float)):
        v = float(texto)
        return v if math.isfinite(v) else None
    try:
        return float(normalizar_valor_br(str(texto)))
    except ValueError:
        return None


def fmt_brl(v: Optional[float]) -> str:
    """8999.5 -> '8.999,50' (sem o 'R$')."""
    if v is None:
        return "-"
    return f"{v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


_RE_DATA_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_RE_DATA_BR = re.compile(r"(\d{2})/(\d{2})/(\d{4})")


def data(texto) -> Optional[date]:
    """'AAAA-MM-DD' (input date do navegador) ou 'DD/MM/AAAA' -> date, só se
    for uma data real com ano entre 2020 e 2100 (pega "20/10/206"). Formato
    exato -- "2026-1-5" ou "2026-10-205" são inválidos (mesma regra de
    frontend/src/lib/pagamento.ts::lerData)."""
    if not texto or not isinstance(texto, str):
        return None
    s = texto.strip()
    m = _RE_DATA_ISO.fullmatch(s)
    if m:
        a, mes, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = _RE_DATA_BR.fullmatch(s)
        if not m:
            return None
        d, mes, a = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (ANO_MIN <= a <= ANO_MAX):
        return None
    try:
        return date(a, mes, d)
    except ValueError:
        return None


def fmt_data(d: Optional[date]) -> str:
    return d.strftime("%d/%m/%Y") if d else "-"


def dividir_em_parcelas(total: float, n: int) -> list[float]:
    """Divide em n parcelas de centavos iguais; o resto do arredondamento vai
    nas primeiras (ex.: 8.999,00 em 3 = 2.999,67 + 2.999,67 + 2.999,66)."""
    centavos = round(total * 100)
    base = centavos // n
    valores = [base] * n
    # distribui o resto (se houver) nas primeiras, igual boleto bancário
    resto = centavos - base * n
    for i in range(resto):
        valores[i] += 1
    return [v / 100 for v in valores]


# --------------------------------------------------------------------------
# Plano lido do formulário
# --------------------------------------------------------------------------

@dataclass
class Plano:
    a_vista: Optional[bool]
    valor_proposto: Optional[float]
    renda: Optional[float]
    # à vista
    avista_meio: Optional[str] = None
    avista_data: Optional[date] = None
    # entrada
    entrada: Optional[float] = None
    entrada_forma: Optional[str] = None  # "unica" | "parcelada"
    entrada_parcelas: int = 1
    entrada_meio: Optional[str] = None
    entrada_data: Optional[date] = None
    entrada_avista: Optional[float] = None  # "mista": parte paga à vista agora
    entrada_resto_primeira: Optional[date] = None  # "mista": 1ª parcela do saldo
    # valor de cada parcela digitado à mão (None = parcela inválida/vazia)
    entrada_valores_manuais: Optional[list] = None
    # parcelas mensais
    parcelas: Optional[int] = None
    parcela_valor: Optional[float] = None
    # Parcelas em faixas de valor (10/12): [(50, 800.0), (50, 700.0)] =
    # 50 primeiras de 800 e 50 seguintes de 700. Com faixas, `parcelas` é o
    # total e `parcela_valor` é o valor da primeira faixa.
    parcelas_grupos: Optional[list] = None
    primeira_parcela: Optional[date] = None
    primeira_parcela_texto: Optional[str] = None  # legado (texto livre)
    dia_vencimento: Optional[str] = None
    # chave
    chave: Optional[float] = None
    chave_data: Optional[date] = None
    # Desconto aplicado na entrada (17/11). `entrada` acima JÁ É a líquida
    # (o que o cliente paga = sinal digitado - desconto); `entrada_bruta` é a
    # digitada, só pra mostrar "R$ 10.000 - desconto R$ 1.000". Assim parcelas
    # da entrada, saldo da mista, resumo, PDF e contrato usam o mesmo número.
    desconto_entrada: Optional[float] = None
    entrada_bruta: Optional[float] = None
    # Casas do Veneza (tabela de 27/10): balões anuais e o saldo pago por
    # financiamento bancário. Vazios em todos os outros empreendimentos.
    balao_qtd: Optional[int] = None
    balao_valor: Optional[float] = None
    financiamento: Optional[float] = None
    # venda sem entrada (25/11): valor cheio do lote, antes do desconto
    valor_base: Optional[float] = None
    # metadado
    estruturado: bool = False  # True = proposta feita no formulário novo (02/10)
    erros: list = field(default_factory=list)

    def _manuais_ok(self, n: int) -> Optional[list[float]]:
        m = self.entrada_valores_manuais
        if m and len(m) == n and all(v is not None and v > 0 for v in m):
            return list(m)
        return None

    @property
    def sem_entrada(self) -> bool:
        """Venda sem entrada (24/11, ex.: lote para funcionário): o preço todo
        nas parcelas mensais (+ chave/balões, se houver). Só o financeiro
        cria proposta assim (ver crm._checar_sem_entrada)."""
        return self.entrada_forma == "sem_entrada" and not self.a_vista

    def desconto_sem_entrada(self, vp: Optional[float]) -> float:
        """Venda sem entrada com valor cheio informado (25/11): desconto =
        valor cheio do lote − valor proposto (o que vai nas parcelas). O
        contrato imprime o valor cheio e esse desconto. 0 se não se aplica."""
        if not self.sem_entrada or not self.valor_base or not vp or self.valor_base <= vp:
            return 0.0
        return round(self.valor_base - vp, 2)

    @property
    def entrada_valores(self) -> list[float]:
        """Parcelas da entrada ("parcelada"): as digitadas à mão, se houver,
        senão partes iguais."""
        if not self.entrada:
            return []
        n = self.entrada_parcelas if self.entrada_forma == "parcelada" else 1
        if n > 1:
            manuais = self._manuais_ok(n)
            if manuais:
                return manuais
        return dividir_em_parcelas(self.entrada, max(1, n))

    @property
    def saldo_entrada(self) -> Optional[float]:
        if self.entrada_forma != "mista" or not self.entrada or not self.entrada_avista:
            return None
        return round(self.entrada - self.entrada_avista, 2)

    @property
    def saldo_valores(self) -> list[float]:
        """Parcelas do saldo da entrada ("mista"): digitadas ou iguais."""
        resto = self.saldo_entrada
        if not resto or resto <= 0:
            return []
        n = max(1, self.entrada_parcelas)
        return self._manuais_ok(n) or dividir_em_parcelas(resto, n)

    @property
    def desconto_entrada_aplicado(self) -> float:
        """Desconto na entrada que valeu (0 se vazio/inválido). O preço do lote
        cai esse tanto: o plano é montado com os valores cheios (os da tabela),
        e o cliente paga a entrada menos o desconto (17/11)."""
        if self.entrada_bruta and self.entrada is not None and self.entrada < self.entrada_bruta:
            return round(self.entrada_bruta - self.entrada, 2)
        return 0.0

    def abatimento_no_preco(self, vp: Optional[float]) -> float:
        """Quanto o preço impresso cai por causa do desconto na entrada. Aceita
        os dois jeitos de preencher (17/11): valor proposto CHEIO (soma do plano
        = valor proposto - desconto -> o preço cai o desconto) ou valor
        proposto JÁ COM o desconto (soma = valor proposto -> não cai de novo)."""
        dsc = self.desconto_entrada_aplicado
        if not dsc or not vp or self.a_vista:
            return 0.0
        return dsc if abs(self.total_calculado - (vp - dsc)) <= 0.005 else 0.0

    @property
    def baloes_total(self) -> float:
        return (self.balao_qtd or 0) * (self.balao_valor or 0.0)

    @property
    def total_calculado(self) -> float:
        if self.a_vista:
            return self.valor_proposto or 0.0
        return ((self.entrada or 0.0) + self.parcelas_total + (self.chave or 0.0)
                + self.baloes_total + (self.financiamento or 0.0))

    @property
    def parcelas_total(self) -> float:
        if self.parcelas_grupos:
            return round(sum(q * v for q, v in self.parcelas_grupos), 2)
        return (self.parcelas or 0) * (self.parcela_valor or 0.0)


def ler_grupos_parcelas(fp: Optional[dict]) -> Optional[list]:
    """fp["parcelas_grupos"] = [{"qtd": 50, "valor": "800,00"}, ...] -> [(50, 800.0), ...].
    None se ausente ou inválido (aí vale o valor único de sempre)."""
    brutos = (fp or {}).get("parcelas_grupos")
    if not isinstance(brutos, list) or len(brutos) < 2:
        return None
    grupos = []
    for g in brutos:
        try:
            q = int((g or {}).get("qtd"))
        except (TypeError, ValueError):
            return None
        v = valor((g or {}).get("valor"))
        if q <= 0 or not v or v <= 0:
            return None
        grupos.append((q, v))
    return grupos


def texto_grupos_parcelas(grupos: list) -> str:
    """'50x de R$ 800,00 + 50x de R$ 700,00'"""
    return " + ".join(f"{q}x de R$ {fmt_brl(v)}" for q, v in grupos)


def ler_plano(fp: Optional[dict]) -> Plano:
    """Lê o plano de forma tolerante (propostas antigas, feitas antes do
    formulário novo, também passam por aqui na hora de gerar contrato)."""
    fp = fp or {}
    try:
        parcelas = int(fp.get("dividido_em_parcelas")) if fp.get("dividido_em_parcelas") not in (None, "") else None
    except (TypeError, ValueError):
        parcelas = None
    try:
        n_entrada = int(fp.get("sinal_parcelas") or 1) if fp.get("sinal_forma") in ("parcelada", "mista") else 1
    except (TypeError, ValueError):
        n_entrada = 1
    primeira_txt = fp.get("primeiro_mes")
    brutos = fp.get("sinal_valores")
    manuais = [valor(v) for v in brutos] if isinstance(brutos, list) and brutos else None
    entrada_bruta = valor(fp.get("sinal"))
    desconto_entrada = valor(fp.get("desconto_entrada_valor"))
    entrada = entrada_bruta
    if entrada_bruta and desconto_entrada and 0 < desconto_entrada < entrada_bruta:
        entrada = round(entrada_bruta - desconto_entrada, 2)
    if fp.get("sinal_forma") == "sem_entrada" and not fp.get("a_vista"):
        entrada = entrada_bruta = desconto_entrada = None
    try:
        balao_qtd = int(fp.get("balao_qtd")) if fp.get("balao_qtd") not in (None, "") else None
    except (TypeError, ValueError):
        balao_qtd = None
    grupos = ler_grupos_parcelas(fp)
    parcela_valor = valor(fp.get("valor_parcela"))
    if grupos:
        parcelas = sum(q for q, _ in grupos)
        parcela_valor = grupos[0][1]
    return Plano(
        a_vista=fp.get("a_vista"),
        valor_proposto=valor(fp.get("valor_proposto")),
        renda=valor(fp.get("renda")),
        avista_meio=fp.get("avista_meio"),
        avista_data=data(fp.get("avista_data")),
        entrada=entrada,
        entrada_bruta=entrada_bruta,
        entrada_forma=fp.get("sinal_forma"),
        desconto_entrada=desconto_entrada,
        entrada_parcelas=max(1, n_entrada),
        entrada_meio=fp.get("sinal_meio"),
        entrada_data=data(fp.get("sinal_vencimento")),
        entrada_avista=valor(fp.get("sinal_avista")),
        entrada_resto_primeira=data(fp.get("sinal_resto_primeira")),
        entrada_valores_manuais=manuais,
        parcelas=parcelas,
        parcela_valor=parcela_valor,
        parcelas_grupos=grupos,
        primeira_parcela=data(primeira_txt),
        primeira_parcela_texto=primeira_txt,
        dia_vencimento=(str(fp.get("vencimento")).strip() if fp.get("vencimento") not in (None, "") else None),
        chave=valor(fp.get("chave_valor")),
        chave_data=data(fp.get("chave_vencimento")),
        balao_qtd=balao_qtd,
        balao_valor=valor(fp.get("balao_valor")),
        financiamento=valor(fp.get("financiamento_valor")),
        valor_base=valor(fp.get("valor_base_sem_entrada")) if fp.get("sinal_forma") == "sem_entrada" else None,
        estruturado=bool(fp.get("sinal_forma") or fp.get("avista_meio")),
    )


def tolerancia(plano: Plano) -> float:
    """A soma tem que bater no centavo: o contrato lista entrada, parcelas e
    chave E o preço total, e os dois precisam fechar. (O plano de tabela de
    alguns lotes tem centavos de arredondamento -- o formulário já ajusta
    isso na chave, ver frontend planoDeTabela/ajuste de centavos.)"""
    return 0.005


FORMATO_VALOR = "digite só o número em reais, no formato 8.999,00."


def _invalido(fp: dict, chave: str) -> bool:
    """Campo preenchido mas que não é um valor em reais reconhecível (ex.:
    "8,999.00", "oito mil") -- diferente de vazio, que tem outra mensagem."""
    bruto = fp.get(chave)
    return bruto not in (None, "") and valor(bruto) is None


def validar(fp: Optional[dict], valor_proposto: Optional[float], valor_tabela: Optional[float]) -> list[str]:
    """Regras do formulário novo -- lista de problemas em português (vazia =
    tudo certo). Mesmas regras de frontend/src/lib/pagamento.ts."""
    fp = fp or {}
    p = ler_plano(fp)
    erros: list[str] = []
    vp = valor_proposto if valor_proposto is not None else p.valor_proposto

    if not vp or vp <= 0:
        erros.append("Informe o valor proposto.")
        return erros
    if p.valor_proposto is not None and abs(p.valor_proposto - vp) > 0.005:
        erros.append("O valor proposto da forma de pagamento não bate com o valor proposto da proposta.")
    if not p.renda or p.renda <= 0:
        erros.append("Informe a renda mensal do cliente em reais (ex.: 7.000,00).")

    if valor_tabela:
        razao = vp / valor_tabela
        if razao < LIMITE_INFERIOR_TABELA or razao > LIMITE_SUPERIOR_TABELA:
            erros.append(
                f"O valor proposto (R$ {fmt_brl(vp)}) está muito diferente do valor de tabela do lote "
                f"(R$ {fmt_brl(valor_tabela)}). Confira se não faltou ou sobrou algum dígito."
            )
        elif abs(vp - valor_tabela) > 1.0 and not fp.get("confirma_valor_fora_tabela"):
            erros.append(
                f"O valor proposto (R$ {fmt_brl(vp)}) é diferente do valor de tabela (R$ {fmt_brl(valor_tabela)}). "
                "Marque a confirmação de valor diferente da tabela."
            )

    if p.a_vista is None:
        erros.append("Escolha se o pagamento é à vista ou parcelado.")
    elif p.a_vista:
        if p.avista_meio not in MEIOS_PAGAMENTO:
            erros.append("Informe como o pagamento à vista será feito (PIX, transferência, boleto, cheque ou dinheiro).")
        if not p.avista_data:
            erros.append("Informe a data do pagamento à vista (dia/mês/ano).")
    else:
        if p.sem_entrada:
            # Venda sem entrada (24/11): nada de entrada; o resto (parcelas,
            # chave, soma) é conferido igual logo abaixo.
            if valor(fp.get("sinal")):
                erros.append("Venda sem entrada: deixe o valor da entrada em branco.")
            if _invalido(fp, "valor_base_sem_entrada"):
                erros.append(f"Valor do lote para esta venda inválido: {FORMATO_VALOR}")
            elif p.valor_base is not None and p.valor_base < vp:
                erros.append("Venda sem entrada: o valor do lote não pode ser menor que o valor proposto.")
        else:
            if _invalido(fp, "sinal"):
                erros.append(f"Valor da entrada inválido: {FORMATO_VALOR}")
            elif not p.entrada or p.entrada <= 0:
                erros.append("A entrada é obrigatória: informe o valor da entrada.")
            elif p.entrada >= vp:
                erros.append("A entrada não pode ser igual ou maior que o valor proposto -- se for tudo de uma vez, escolha \"À vista\".")
            if _invalido(fp, "desconto_entrada_valor"):
                erros.append(f"Valor do desconto na entrada inválido: {FORMATO_VALOR}")
            elif p.desconto_entrada and p.entrada_bruta and p.desconto_entrada >= p.entrada_bruta:
                erros.append("O desconto na entrada tem que ser menor que a entrada.")
            if p.entrada_forma not in ("unica", "parcelada", "mista"):
                erros.append("Informe se a entrada será paga de uma vez, parcelada ou com parte à vista.")
            elif p.entrada_forma == "parcelada":
                n_bruto = fp.get("sinal_parcelas")
                try:
                    n_ok = 2 <= int(n_bruto) <= MAX_PARCELAS_ENTRADA
                except (TypeError, ValueError):
                    n_ok = False
                if not n_ok:
                    erros.append(f"Entrada parcelada: informe em quantas vezes (de 2 a {MAX_PARCELAS_ENTRADA}).")
            elif p.entrada_forma == "mista":
                if _invalido(fp, "sinal_avista"):
                    erros.append(f"Valor pago à vista na entrada inválido: {FORMATO_VALOR}")
                elif not p.entrada_avista or p.entrada_avista <= 0:
                    erros.append("Informe quanto o cliente paga à vista agora na entrada.")
                elif p.entrada and p.entrada_avista >= p.entrada:
                    erros.append("O valor à vista não pode ser maior ou igual ao total da entrada -- se for tudo à vista, escolha \"de uma vez\".")
                n_bruto = fp.get("sinal_parcelas")
                try:
                    n_ok = 1 <= int(n_bruto) <= MAX_PARCELAS_ENTRADA
                except (TypeError, ValueError):
                    n_ok = False
                if not n_ok:
                    erros.append(f"Entrada com saldo parcelado: informe em quantas vezes (de 1 a {MAX_PARCELAS_ENTRADA}).")
                if not p.entrada_resto_primeira:
                    erros.append("Informe a data da 1ª parcela do saldo da entrada (dia/mês/ano).")
            erros += _erros_valores_entrada(fp, p)
            if p.entrada_meio not in MEIOS_PAGAMENTO:
                erros.append("Informe como a entrada será paga (PIX, transferência, boleto, cheque ou dinheiro).")
            if not p.entrada_data:
                erros.append(
                    "Informe a data de pagamento da entrada (dia/mês/ano)."
                    if p.entrada_forma != "parcelada"
                    else "Informe a data da 1ª parcela da entrada (dia/mês/ano)."
                )
        if not p.parcelas or not (1 <= p.parcelas <= MAX_PARCELAS):
            erros.append(f"Informe a quantidade de parcelas mensais (de 1 a {MAX_PARCELAS}).")
        if p.parcelas_grupos:
            pass  # faixas de valor (10/12): cada faixa já foi lida e validada
        elif _invalido(fp, "valor_parcela"):
            erros.append(f"Valor da parcela mensal inválido: {FORMATO_VALOR}")
        elif not p.parcela_valor or p.parcela_valor <= 0:
            erros.append("Informe o valor de cada parcela mensal.")
        if not p.primeira_parcela:
            erros.append("Informe a data da 1ª parcela mensal (dia/mês/ano).")
        elif p.entrada_data and p.primeira_parcela < p.entrada_data:
            erros.append("A 1ª parcela mensal não pode vencer antes do pagamento da entrada.")
        if _invalido(fp, "chave_valor"):
            erros.append(f"Valor da chave inválido: {FORMATO_VALOR}")
        erros += _erros_baloes_financiamento(fp, p)
        if not erros:
            total = p.total_calculado
            dsc = p.desconto_entrada_aplicado
            alvo = round(vp - p.abatimento_no_preco(vp), 2)
            if abs(total - alvo) > tolerancia(p):
                alvo_txt = (f"o valor proposto é R$ {fmt_brl(vp)} (ou R$ {fmt_brl(round(vp - dsc, 2))}, se já tirar o "
                            f"desconto na entrada de R$ {fmt_brl(dsc)})") if dsc else f"o valor proposto é R$ {fmt_brl(vp)}"
                soma_txt = (_texto_soma(p.entrada, p.parcelas, p.parcela_valor, p.chave or 0, p.balao_qtd, p.balao_valor, p.financiamento)
                            if not p.parcelas_grupos else
                            " + ".join(([f"entrada R$ {fmt_brl(p.entrada)}"] if p.entrada else [])
                                       + [texto_grupos_parcelas(p.parcelas_grupos)]
                                       + ([f"chave R$ {fmt_brl(p.chave)}"] if p.chave else [])))
                erros.append(
                    f"A soma não fecha: {soma_txt}"
                    f" = R$ {fmt_brl(total)}, mas {alvo_txt} (diferença de R$ {fmt_brl(abs(total - alvo))})."
                )

    if not fp.get("confirmado"):
        erros.append("Falta a confirmação final: marque que conferiu todos os valores com o cliente.")
    return erros


def _erros_valores_entrada(fp: dict, p: Plano) -> list[str]:
    """Parcelas da entrada com valor digitado à mão: uma por parcela, todas
    válidas e somando o total (entrada inteira ou o saldo, na mista)."""
    brutos = fp.get("sinal_valores")
    if p.entrada_forma not in ("parcelada", "mista") or not isinstance(brutos, list) or not brutos:
        return []
    n = p.entrada_parcelas
    if len(brutos) != n:
        return [f"Parcelas da entrada: informe o valor de cada uma das {n} parcelas."]
    erros: list[str] = []
    for i, bruto in enumerate(brutos, 1):
        v = valor(bruto)
        if bruto in (None, ""):
            erros.append(f"Informe o valor da {i}ª parcela da entrada.")
        elif v is None:
            erros.append(f"Valor da {i}ª parcela da entrada inválido: {FORMATO_VALOR}")
        elif v <= 0:
            erros.append(f"A {i}ª parcela da entrada tem que ser maior que zero.")
    if erros:
        return erros
    alvo = p.entrada if p.entrada_forma == "parcelada" else p.saldo_entrada
    if not alvo:
        return []
    soma = round(sum(valor(b) for b in brutos), 2)
    if abs(soma - alvo) > 0.005:
        o_que = "o valor da entrada" if p.entrada_forma == "parcelada" else "o saldo da entrada (entrada menos o valor à vista)"
        erros.append(
            f"As parcelas da entrada somam R$ {fmt_brl(soma)}, mas tinham que somar {o_que}, R$ {fmt_brl(alvo)} "
            f"(diferença de R$ {fmt_brl(abs(soma - alvo))})."
        )
    return erros


def grupos_parcelas(valores: list[float]) -> list[tuple[int, float]]:
    """[4000, 4000, 3670] -> [(2, 4000.0), (1, 3670.0)] (iguais em sequência)."""
    grupos: list[tuple[int, float]] = []
    for v in valores:
        if grupos and abs(grupos[-1][1] - v) < 0.005:
            grupos[-1] = (grupos[-1][0] + 1, grupos[-1][1])
        else:
            grupos.append((1, v))
    return grupos


def texto_curto_parcelas(valores: list[float]) -> str:
    """'3x de R$ 4.000,00' ou '2x de R$ 4.000,00 + 1x de R$ 3.670,00'."""
    return " + ".join(f"{k}x de R$ {fmt_brl(v)}" for k, v in grupos_parcelas(valores))


def _erros_baloes_financiamento(fp: dict, p: Plano) -> list[str]:
    """Balões (quantidade e valor, os dois juntos) e financiamento -- só
    aparecem no plano das casas do Veneza; vazios = não há."""
    erros: list[str] = []
    bruto_qtd = fp.get("balao_qtd")
    if bruto_qtd not in (None, "", 0):
        try:
            qtd_ok = 1 <= int(bruto_qtd) <= MAX_BALOES
        except (TypeError, ValueError):
            qtd_ok = False
        if not qtd_ok:
            erros.append(f"Balões: informe a quantidade (de 1 a {MAX_BALOES}).")
    if _invalido(fp, "balao_valor"):
        erros.append(f"Valor do balão inválido: {FORMATO_VALOR}")
    elif (p.balao_qtd or 0) > 0 and not (p.balao_valor and p.balao_valor > 0):
        erros.append("Balões: informe o valor de cada balão.")
    elif (p.balao_valor or 0) > 0 and not (p.balao_qtd or 0) > 0:
        erros.append("Balões: informe a quantidade de balões.")
    if _invalido(fp, "financiamento_valor"):
        erros.append(f"Valor do financiamento inválido: {FORMATO_VALOR}")
    return erros


def _texto_soma(entrada, parcelas, parcela_valor, chave, balao_qtd, balao_valor, financiamento) -> str:
    """'entrada R$ X + 36 x R$ Y [+ 3 balões x R$ Z] [+ financiamento R$ W] + chave R$ K'."""
    partes = ([f"entrada R$ {fmt_brl(entrada)}"] if entrada is not None else []) + [f"{parcelas} x R$ {fmt_brl(parcela_valor)}"]
    if balao_qtd or balao_valor:
        partes.append(f"{balao_qtd or 0} balões x R$ {fmt_brl(balao_valor or 0)}")
    if financiamento:
        partes.append(f"financiamento R$ {fmt_brl(financiamento)}")
    if chave or not (balao_qtd or financiamento):
        partes.append(f"chave R$ {fmt_brl(chave or 0)}")
    return " + ".join(partes)


def normalizar(fp: dict) -> dict:
    """Grava os valores sempre no mesmo formato ('8.999,00', datas
    AAAA-MM-DD) e preenche os campos derivados (dia de vencimento, valor de
    cada parcela da entrada), pra PDF/contrato/listas lerem tudo igual."""
    out = dict(fp)
    p = ler_plano(fp)
    for chave in ("sinal", "sinal_avista", "valor_parcela", "chave_valor", "renda", "balao_valor", "financiamento_valor",
                  "desconto_entrada_valor", "valor_base_sem_entrada"):
        v = valor(fp.get(chave))
        if v is not None:
            out[chave] = fmt_brl(v)
    for chave, d in (("avista_data", p.avista_data), ("sinal_vencimento", p.entrada_data),
                     ("sinal_resto_primeira", p.entrada_resto_primeira), ("primeiro_mes", p.primeira_parcela)):
        if d:
            out[chave] = d.isoformat()
    # Chave não tem data (09/10): é paga na entrega das chaves, que não tem
    # dia certo. Some com qualquer data antiga digitada.
    out["chave_vencimento"] = None
    if p.primeira_parcela:
        out["vencimento"] = str(p.primeira_parcela.day)
    if p.a_vista:
        # à vista não tem entrada/parcelas -- limpa resto de digitação anterior
        for chave in ("sinal", "sinal_avista", "sinal_resto_primeira", "sinal_forma", "sinal_parcelas", "sinal_meio", "sinal_vencimento",
                      "sinal_valor_parcela", "dividido_em_parcelas", "valor_parcela", "vencimento",
                      "primeiro_mes", "chave_valor", "chave_vencimento", "balao_qtd", "balao_valor",
                      "financiamento_valor", "desconto_entrada_valor"):
            out[chave] = None
    elif p.sem_entrada:
        # sem entrada (24/11): limpa qualquer resto de entrada digitada antes
        for chave in ("sinal", "sinal_avista", "sinal_resto_primeira", "sinal_parcelas", "sinal_meio",
                      "sinal_vencimento", "sinal_valor_parcela", "desconto_entrada_valor"):
            out[chave] = None
    elif p.entrada_forma == "parcelada" and p.entrada:
        out["sinal_valor_parcela"] = fmt_brl(p.entrada_valores[0])
    elif p.entrada_forma == "mista" and p.saldo_valores:
        out["sinal_valor_parcela"] = fmt_brl(p.saldo_valores[0])
    else:
        out["sinal_parcelas"] = 1 if p.entrada_forma == "unica" else out.get("sinal_parcelas")
        out["sinal_valor_parcela"] = None
    # parcelas digitadas à mão: mesmo formato dos outros valores; só valem
    # na entrada parcelada/mista
    brutos = fp.get("sinal_valores")
    if p.a_vista or p.entrada_forma not in ("parcelada", "mista") or not isinstance(brutos, list) or not brutos:
        out["sinal_valores"] = None
    else:
        out["sinal_valores"] = [fmt_brl(valor(b)) if valor(b) is not None else b for b in brutos]
    # parcelas em faixas (10/12): mesmo formato e total/1º valor coerentes
    if p.parcelas_grupos and not p.a_vista:
        out["parcelas_grupos"] = [{"qtd": q, "valor": fmt_brl(v)} for q, v in p.parcelas_grupos]
        out["dividido_em_parcelas"] = p.parcelas
        out["valor_parcela"] = fmt_brl(p.parcela_valor)
    else:
        out["parcelas_grupos"] = None
    if not p.sem_entrada:
        out["valor_base_sem_entrada"] = None  # só vale na venda sem entrada (25/11)
        out["sem_entrada_modo"] = None
    elif out.get("sem_entrada_modo") == "valor_cheio":
        out["valor_base_sem_entrada"] = None  # valor cheio: sem desconto no contrato
    return out


def resumo(fp: Optional[dict]) -> str:
    """Resumo de uma linha (vai em propostas.condicoes_pagamento, nas listas
    e no PDF) -- sempre gerado do plano, nunca digitado à parte."""
    p = ler_plano(fp)
    if p.a_vista:
        meio = MEIOS_PAGAMENTO.get(p.avista_meio or "", "")
        return f"À vista: R$ {fmt_brl(p.valor_proposto)}" + (f" via {meio}" if meio else "") + \
            (f" em {fmt_data(p.avista_data)}" if p.avista_data else "")
    partes = []
    if p.sem_entrada:
        partes.append("Sem entrada")
    if p.entrada:
        desc_txt = (f" (R$ {fmt_brl(p.entrada_bruta)} - desconto R$ {fmt_brl(p.desconto_entrada)})"
                    if p.entrada_bruta and p.entrada != p.entrada_bruta else "")
        if p.entrada_forma == "mista" and p.entrada_avista:
            sv = p.saldo_valores
            saldo = texto_curto_parcelas(sv) if p.entrada_valores_manuais and len(grupos_parcelas(sv)) > 1 else f"{p.entrada_parcelas}x do saldo"
            partes.append(f"Entrada R$ {fmt_brl(p.entrada)}{desc_txt} ({fmt_brl(p.entrada_avista)} à vista + {saldo})")
        elif p.entrada_forma == "parcelada" and p.entrada_parcelas > 1:
            ev = p.entrada_valores
            partes.append(f"Entrada R$ {fmt_brl(p.entrada)}{desc_txt} em "
                          + (texto_curto_parcelas(ev) if p.entrada_valores_manuais and len(grupos_parcelas(ev)) > 1 else f"{p.entrada_parcelas}x"))
        else:
            partes.append(f"Entrada R$ {fmt_brl(p.entrada)}{desc_txt}")
    if p.parcelas_grupos:
        partes.append(texto_grupos_parcelas(p.parcelas_grupos))
    elif p.parcelas and p.parcela_valor:
        partes.append(f"{p.parcelas}x de R$ {fmt_brl(p.parcela_valor)}")
    if p.balao_qtd and p.balao_valor:
        partes.append(f"{p.balao_qtd} balões de R$ {fmt_brl(p.balao_valor)}")
    if p.financiamento:
        partes.append(f"financiamento R$ {fmt_brl(p.financiamento)}")
    if p.chave:
        partes.append(f"chave R$ {fmt_brl(p.chave)}")
    return " + ".join(partes) or "A combinar"


@dataclass
class ValoresContrato:
    """Exatamente os números que vão pro QUADRO RESUMO do contrato (mesma
    fonte que documentos_gerados._textos_pagamento usa pra escrever)."""
    a_vista: bool
    entrada: Optional[float]
    parcelas: Optional[int]
    parcela_valor: Optional[float]
    chave: float
    primeira_parcela: Optional[date]
    primeira_parcela_texto: Optional[str]
    balao_qtd: Optional[int] = None
    balao_valor: Optional[float] = None
    financiamento: float = 0.0
    parcelas_grupos: Optional[list] = None

    @property
    def total(self) -> float:
        parc = (sum(q * v for q, v in self.parcelas_grupos) if self.parcelas_grupos
                else (self.parcelas or 0) * (self.parcela_valor or 0.0))
        return ((self.entrada or 0.0) + parc + (self.chave or 0.0)
                + (self.balao_qtd or 0) * (self.balao_valor or 0.0) + (self.financiamento or 0.0))


def valores_contrato(fp: Optional[dict], lote: Optional[dict]) -> ValoresContrato:
    """Proposta do formulário novo: tudo vem do plano dela. Proposta antiga
    (ou sem forma de pagamento): o que faltar cai pro plano de tabela do
    lote, e a chave é sempre a 'entrega' do lote -- como sempre foi."""
    p = ler_plano(fp)
    lote = lote or {}
    if p.a_vista:
        return ValoresContrato(True, None, None, None, 0.0, None, None)
    try:
        qtd = p.parcelas or (int(lote["qtd_parcelas"]) if lote.get("qtd_parcelas") else None)
    except (TypeError, ValueError):
        qtd = None
    return ValoresContrato(
        a_vista=False,
        # Entrada LÍQUIDA que entra no contrato (entrada original menos
        # desconto na entrada, 17/11). Parcelas e chave ficam iguais;
        # o valor total do lote cai no mesmo tanto do desconto.
        # p.entrada já é a LÍQUIDA (sinal - desconto na entrada, 17/11).
        entrada=None if p.sem_entrada else (p.entrada or valor(lote.get("entrada"))),
        parcelas=qtd,
        parcela_valor=p.parcela_valor or valor(lote.get("parcela_mensal")),
        chave=(p.chave or 0.0) if p.estruturado else (valor(lote.get("entrega")) or 0.0),
        primeira_parcela=p.primeira_parcela,
        primeira_parcela_texto=p.primeira_parcela_texto,
        balao_qtd=p.balao_qtd if p.balao_valor else None,
        balao_valor=p.balao_valor if p.balao_qtd else None,
        financiamento=p.financiamento or 0.0,
        parcelas_grupos=p.parcelas_grupos,
    )


def resumo_contrato(fp: Optional[dict], lote: Optional[dict], valor_total: Optional[float]) -> str:
    """Resumo com os MESMOS números que o contrato imprime (proposta antiga
    inclusive, em que a chave vem da tabela do lote)."""
    if ler_plano(fp).estruturado:
        return resumo(fp)
    v = valores_contrato(fp, lote)
    if v.a_vista:
        return f"À vista: R$ {fmt_brl(valor_total)}"
    partes = []
    if v.entrada:
        partes.append(f"Entrada R$ {fmt_brl(v.entrada)}")
    if v.parcelas and v.parcela_valor:
        partes.append(f"{v.parcelas}x de R$ {fmt_brl(v.parcela_valor)}")
    if v.balao_qtd and v.balao_valor:
        partes.append(f"{v.balao_qtd} balões de R$ {fmt_brl(v.balao_valor)}")
    if v.financiamento:
        partes.append(f"financiamento R$ {fmt_brl(v.financiamento)}")
    if v.chave:
        partes.append(f"chave R$ {fmt_brl(v.chave)}")
    return " + ".join(partes) or "A combinar"


def conferir_contrato(fp: Optional[dict], valor_total: Optional[float], lote: Optional[dict]) -> list[str]:
    """Última trava, antes de emitir o contrato (e na aprovação): os números
    que VÃO ser impressos têm que fechar com o preço impresso, no centavo.
    Vale pra qualquer proposta, venha de onde vier (formulário novo,
    proposta antiga, qualificação pelo link público)."""
    problemas: list[str] = []
    if not valor_total or valor_total <= 0:
        return ["A proposta não tem valor."]
    v = valores_contrato(fp, lote)
    if v.a_vista:
        return problemas
    # o preço impresso já desconta o desconto na entrada (17/11)
    valor_total = round(valor_total - ler_plano(fp).abatimento_no_preco(valor_total), 2)
    if (not v.entrada or v.entrada <= 0) and not ler_plano(fp).sem_entrada:
        problemas.append("A proposta não tem o valor da entrada.")
    if not v.parcelas or not v.parcela_valor:
        problemas.append("A proposta não tem a quantidade e o valor das parcelas mensais.")
    if v.primeira_parcela_texto and not v.primeira_parcela:
        problemas.append(f"A data da 1ª parcela (\"{v.primeira_parcela_texto}\") é inválida.")
    if not problemas and abs(v.total - valor_total) > 0.005:
        problemas.append(
            f"A forma de pagamento não fecha: "
            f"{_texto_soma(v.entrada, v.parcelas, v.parcela_valor, v.chave, v.balao_qtd, v.balao_valor, v.financiamento)}"
            f" = R$ {fmt_brl(v.total)}, "
            f"mas o preço da proposta é R$ {fmt_brl(valor_total)} (diferença de R$ {fmt_brl(abs(v.total - valor_total))})."
        )
    return problemas


def problemas_para_aprovar(fp: Optional[dict], valor_proposto: Optional[float], lote: Optional[dict]) -> list[str]:
    """Trava da aprovação: proposta cuja forma de pagamento não fecha não
    vira contrato.

    - Formulário novo: confere de novo o plano GRAVADO (entrada, meios,
      datas, soma, confirmação do corretor). NÃO compara de novo com o valor
      de tabela atual do lote -- isso já foi conferido (e confirmado pelo
      corretor) na criação; se a tabela mudar depois, a proposta já
      negociada continua valendo.
    - Proposta antiga / sem plano: valor perto da tabela (pega dígito a
      mais/a menos) e os números do contrato fechando com o preço."""
    fp = fp or {}
    lote = lote or {}
    p = ler_plano(fp)
    vp = valor_proposto or p.valor_proposto
    if p.estruturado:
        return validar(fp, vp, None) or conferir_contrato(fp, vp, lote)
    problemas: list[str] = []
    vt = valor(lote.get("valor_total"))
    if vp and vt and not (LIMITE_INFERIOR_TABELA <= vp / vt <= LIMITE_SUPERIOR_TABELA):
        problemas.append(
            f"O valor proposto (R$ {fmt_brl(vp)}) está muito diferente do valor de tabela do lote (R$ {fmt_brl(vt)})."
        )
    return problemas + conferir_contrato(fp, vp, lote)
