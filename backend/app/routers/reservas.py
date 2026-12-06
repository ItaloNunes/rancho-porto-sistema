from datetime import datetime, timezone
import logging

from fastapi import APIRouter, Depends, HTTPException

from ..database import get_supabase
from ..schemas import (
    Reserva,
    ReservaComLote,
    ReservaCreateInterna,
    ReservaStatusUpdate,
    ReservaUpdate,
)
from ..auditoria import registrar_log
from ..estoque import MSG_CONEXAO_FALHOU, PROPOSTA_SEGURA_LOTE, desfazer_trava_orfa, detentores, liberar_lote_se_livre, liberar_lotes_adicionais, lote_em_empreendimento_ativo, proposta_viva_da_reserva
from ..precos import congelar_preco_lote
from ..security import eh_admin, get_current_corretor

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/lotes", tags=["reservas"])
admin_router = APIRouter(prefix="/reservas", tags=["reservas"])

# Status que ainda estão "vivos" — só esses entram na checagem de expiração.
# Confirmada/cancelada já são estados finais, não vencem mais.
#
# 'em_analise_financeira' SAIU dessa lista em 28/09: enquanto a reserva está
# nessa fase, a decisão já está nas mãos do financeiro/admin, não do
# corretor — não é justo o cliente perder o lote só porque alguém demorou
# pra decidir (mesmo raciocínio da exclusão por proposta abaixo).
_STATUS_ATIVOS = ["pendente", "em_atendimento", "aguardando_qualificacao"]

# Status de proposta em que a decisão já saiu da mão do corretor e está com
# o financeiro/admin — reserva vinculada a uma proposta nesse status não
# expira mais sozinha, não importa quanto tempo passe (ver _expirar_vencidas).
_PROPOSTA_STATUS_TRAVA_LOTE = list(PROPOSTA_SEGURA_LOTE)  # aguardando, aprovada, enviada, aceita (03/10)

# Transições de status da reserva (03/10). Reserva cancelada não volta à
# vida (o lote já pode estar com outra pessoa); 'em_analise_financeira' é
# posto pelo fluxo de qualificação, não à mão; 'confirmada' só admin.
_TRANSICOES_RESERVA = {
    "pendente": {"em_atendimento", "aguardando_qualificacao", "cancelada", "confirmada"},
    "em_atendimento": {"pendente", "aguardando_qualificacao", "cancelada", "confirmada"},
    "aguardando_qualificacao": {"pendente", "em_atendimento", "cancelada", "confirmada"},
    "em_analise_financeira": {"cancelada", "confirmada"},
    "confirmada": {"cancelada"},
    "cancelada": set(),
}
_SO_ADMIN_RESERVA = {"confirmada", "em_analise_financeira"}


def _pode_mexer_na_reserva(corretor: dict, reserva: dict) -> bool:
    return eh_admin(corretor) or reserva.get("corretor_id") == corretor["id"]


def _expirar_vencidas(sb) -> int:
    """Regra de negócio: reserva que passou de 72h sem confirmar a compra
    expira sozinha e libera o lote de volta pra 'disponivel' (só admin pode
    confirmar — ver atualizar_status_reserva). O prazo em si é o DEFAULT da
    coluna reservas.expira_em no banco (ver migration 0018) — não um valor
    fixo aqui no Python; já foi 24h (migration 0009) e subiu pra 72h depois
    de um caso real onde a reserva expirou antes do corretor terminar a
    qualificação e tentar gerar a proposta a partir dela. Chamada em toda
    listagem (checagem "preguiçosa" — não depende de ninguém ter o painel
    aberto); POST /reservas/expirar-vencidas existe à parte pra um cron
    externo reforçar isso mesmo sem ninguém abrir o painel.

    Exceção adicionada em 28/09 (caso real: proposta do João Batista ficou
    'aguardando_aprovacao' e a reserva dela expirou sozinha, liberando o
    lote com a proposta ainda pendente de decisão): reserva vinculada a uma
    proposta 'aguardando_aprovacao' NUNCA expira sozinha — o prazo de 72h é
    pra cobrar o CORRETOR (terminar qualificação, montar a proposta), não
    pra punir o cliente por demora do financeiro/admin em decidir.
    """
    agora = datetime.now(timezone.utc).isoformat()
    vencidas = (
        sb.table("reservas")
        .select("id, lote_id, proposta_id")
        .in_("status", _STATUS_ATIVOS)
        .lt("expira_em", agora)
        .execute()
        .data
    )
    if not vencidas:
        return 0

    proposta_ids = [r["proposta_id"] for r in vencidas if r.get("proposta_id")]
    propostas = {}
    if proposta_ids:
        for p in (
            sb.table("propostas").select("id, numero, status, documentos_completos_em")
            .in_("id", proposta_ids).execute().data
        ) or []:
            propostas[p["id"]] = p

    expiradas = 0
    for r in vencidas:
        prop = propostas.get(r.get("proposta_id"))
        # Proposta com o financeiro (aguardando, aprovada, vendida) ou com a
        # documentação completa: a decisão não é mais do corretor -- não
        # expira (03/10: antes só 'aguardando_aprovacao' era poupada, e uma
        # venda APROVADA voltava pro catálogo depois de 72h).
        if prop and (prop["status"] in _PROPOSTA_STATUS_TRAVA_LOTE or prop.get("documentos_completos_em")):
            continue
        cancelou = (
            sb.table("reservas").update({"status": "cancelada"})
            .eq("id", r["id"]).in_("status", _STATUS_ATIVOS).execute().data
        )
        if not cancelou:
            continue  # alguém mexeu nela nesse meio tempo
        if prop and prop["status"] == "rascunho":
            # Rascunho abandonado (sem documentos completos em 72h) expira
            # junto -- senão ele continuaria segurando o lote sozinho.
            sb.table("propostas").update({"status": "cancelada"}).eq("id", prop["id"]).eq("status", "rascunho").execute()
            liberar_lotes_adicionais(sb, prop["id"])
            registrar_log(
                sb, None, "proposta_expirou", "proposta", prop["id"],
                f"Proposta Nº {int(prop.get('numero') or 0):04d} (rascunho, sem documentos completos) expirou junto com a reserva.",
            )
        liberou = liberar_lote_se_livre(sb, r["lote_id"], exceto_reserva_id=r["id"],
                                        exceto_proposta_id=r.get("proposta_id"))
        registrar_log(
            sb, None, "reserva_expirou", "reserva", r["id"],
            "Reserva expirou sozinha (venceu o prazo sem confirmação)"
            + (" e o lote voltou a ficar disponível." if liberou else "; o lote continua preso por outra reserva/proposta."),
        )
        expiradas += 1
    return expiradas


@router.post("/{lote_id}/reservar", response_model=Reserva)
def reservar_lote(lote_id: str):
    """DESATIVADO — decisão de negócio: só o corretor pode criar uma reserva
    (pelo painel, ver `criar_reserva` logo abaixo); o cliente não reserva mais
    sozinho pelo catálogo público (formulário removido de DetalheLote.tsx).
    Mantida a rota, em vez de apagada, só pra quem ainda chamar essa URL
    antiga receber uma mensagem clara em vez de um 404 sem explicação.
    """
    raise HTTPException(403, "Reservas não são mais feitas diretamente pelo cliente — fale com um corretor.")


@admin_router.get("", response_model=list[ReservaComLote])
def listar_reservas(corretor: dict = Depends(get_current_corretor)):
    """Painel interno: fila de pedidos de reserva para confirmar/cancelar.

    Admin/developer vê todas; um corretor comum vê SÓ as próprias. Leads sem
    corretor responsável (corretor_id nulo) não aparecem pra ele — o contato
    do cliente não pode vazar pra quem não está cuidando dele; cabe ao
    admin/financeiro distribuir esses leads."""
    sb = get_supabase()
    _expirar_vencidas(sb)
    query = sb.table("reservas").select("*, lote:lotes(*), corretor:corretores(nome)").order("created_at", desc=True)
    if not eh_admin(corretor):
        # Privacidade: cada corretor só enxerga as próprias reservas. Leads sem
        # dono (corretor_id nulo) NÃO aparecem pra ele — o contato do cliente
        # não pode vazar pra quem não está cuidando dele; o admin/financeiro
        # distribui os leads sem dono. Admin/developer continua vendo tudo.
        query = query.eq("corretor_id", corretor["id"])
    return query.execute().data


@admin_router.post("/expirar-vencidas")
def expirar_vencidas_endpoint():
    """Reforço da regra de 24h pra fora do painel: sem login de propósito,
    pra dar pra apontar um cron externo gratuito (ex.: cron-job.org) direto
    nessa URL a cada 15-30min e liberar lotes vencidos mesmo sem ninguém com
    o painel aberto. Não expõe nada sensível — só devolve quantas expiraram."""
    sb = get_supabase()
    return {"expiradas": _expirar_vencidas(sb)}


@admin_router.post("", response_model=Reserva)
def criar_reserva(payload: ReservaCreateInterna, corretor: dict = Depends(get_current_corretor)):
    """Cria um pedido manualmente pelo painel (ex.: lead que chegou por telefone
    ou WhatsApp, sem passar pelo formulário público).

    Trava o lote de forma atômica: o UPDATE abaixo só marca 'reservado' se o
    lote AINDA estiver 'disponivel' no exato instante da escrita — quem
    resolve a corrida é o Postgres (uma única instrução SQL), não uma
    checagem em Python. Antes desta correção, o código lia o status, sempre
    inseria a reserva e só atualizava o lote se ele *tivesse estado*
    disponível na leitura lá em cima — deixando uma janela em que dois
    corretores clicando "reservar" no mesmo lote quase ao mesmo tempo
    conseguiam criar duas reservas ativas pro mesmo lote (double booking).

    Congela o preço do lote na própria reserva (valor_total_congelado etc,
    ver ..precos.congelar_preco_lote) — é a "data corte" pedida pelo Italo:
    se o preço do empreendimento for reajustado depois, essa negociação já
    em andamento continua valendo o preço de quando ela começou."""
    sb = get_supabase()
    lote = (
        sb.table("lotes")
        .select("id, status, valor_total, entrada, entrega, parcela_mensal, qtd_parcelas, prazo_entrega_meses")
        .eq("id", payload.lote_id)
        .limit(1)
        .execute()
        .data
    )
    if not lote:
        raise HTTPException(404, "Lote não encontrado.")
    if not eh_admin(corretor) and not lote_em_empreendimento_ativo(sb, payload.lote_id):
        raise HTTPException(409, "Este empreendimento ainda não foi liberado para vendas — aguarde a tabela atualizada.")
    if lote[0]["status"] != "disponivel":
        raise HTTPException(409, f"Este lote não está disponível (status atual: {lote[0]['status']}).")

    try:
        travou = (
            sb.table("lotes")
            .update({"status": "reservado"})
            .eq("id", payload.lote_id)
            .eq("status", "disponivel")
            .execute()
            .data
        )
    except Exception:
        # A conexão caiu durante a trava: o UPDATE pode ter chegado ao banco
        # sem a resposta voltar (12/11/2026, Lote 01 Q15 do Porto Franco
        # ficou 'reservado' sem reserva). Confere e libera se ficou órfão.
        logger.exception("Falha ao travar o lote %s para reserva.", payload.lote_id)
        desfazer_trava_orfa(sb, payload.lote_id)
        raise HTTPException(503, MSG_CONEXAO_FALHOU)
    if not travou:
        # A checagem lá em cima passou, mas alguém "ganhou" o lote entre a
        # leitura e esta escrita — 0 linhas afetadas é exatamente esse caso.
        raise HTTPException(409, "Este lote acabou de ser reservado por outra pessoa — atualize a página.")

    data = payload.model_dump()
    data.update(congelar_preco_lote(lote[0]))
    if not eh_admin(corretor):
        data["corretor_id"] = corretor["id"]
    try:
        criada = sb.table("reservas").insert(data).execute().data[0]
    except Exception:
        # Já travamos o lote como 'reservado' antes de tentar gravar a
        # reserva em si — se essa gravação falhar, desfaz a trava (só se o
        # lote ficou mesmo sem reserva por trás; a gravação pode ter chegado
        # ao banco mesmo com a conexão caindo na resposta).
        logger.exception("Falha ao gravar a reserva do lote %s.", payload.lote_id)
        desfazer_trava_orfa(sb, payload.lote_id)
        raise HTTPException(503, MSG_CONEXAO_FALHOU)
    registrar_log(
        sb, corretor, "criou_reserva", "reserva", criada["id"],
        f"Criou reserva pro lote (cliente: {criada.get('nome') or 'sem nome'}).",
        {"lote_id": payload.lote_id},
    )
    return criada


@admin_router.patch("/{reserva_id}", response_model=Reserva)
def atualizar_reserva(reserva_id: str, payload: ReservaUpdate, corretor: dict = Depends(get_current_corretor)):
    """Edita nome/contato/observação do pedido (o status muda só pelo endpoint abaixo)."""
    sb = get_supabase()
    existente = sb.table("reservas").select("*").eq("id", reserva_id).limit(1).execute().data
    if not existente:
        raise HTTPException(404, "Reserva não encontrada.")
    existente = existente[0]
    if not _pode_mexer_na_reserva(corretor, existente):
        raise HTTPException(403, "Esta reserva é de outro corretor.")
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not updates:
        return existente
    atualizado = sb.table("reservas").update(updates).eq("id", reserva_id).execute().data[0]
    registrar_log(
        sb, corretor, "editou_reserva", "reserva", reserva_id,
        f"Editou dados da reserva (campos: {', '.join(updates.keys())}).",
        {"campos_alterados": list(updates.keys())},
    )
    return atualizado


@admin_router.delete("/{reserva_id}", status_code=204)
def excluir_reserva(reserva_id: str, corretor: dict = Depends(get_current_corretor)):
    """Remove o pedido definitivamente. Se o lote ainda estiver 'reservado' por
    causa dele, libera de volta pra 'disponível' (mesmo efeito de cancelar)."""
    sb = get_supabase()
    existente = sb.table("reservas").select("*").eq("id", reserva_id).limit(1).execute().data
    if not existente:
        raise HTTPException(404, "Reserva não encontrada.")
    existente = existente[0]
    if not _pode_mexer_na_reserva(corretor, existente):
        raise HTTPException(403, "Esta reserva é de outro corretor.")
    viva = proposta_viva_da_reserva(sb, existente)
    if viva:
        raise HTTPException(
            409,
            f"Esta reserva é da proposta Nº {int(viva.get('numero') or 0):04d} ({viva['status']}) — "
            "cancele a proposta primeiro.",
        )
    sb.table("reservas").delete().eq("id", reserva_id).execute()
    if existente["status"] != "cancelada":
        liberar_lote_se_livre(sb, existente["lote_id"], exceto_reserva_id=reserva_id)
    registrar_log(
        sb, corretor, "excluiu_reserva", "reserva", reserva_id,
        f"Excluiu a reserva (cliente: {existente.get('nome') or 'sem nome'}).",
    )


@admin_router.patch("/{reserva_id}/status", response_model=Reserva)
def atualizar_status_reserva(reserva_id: str, payload: ReservaStatusUpdate, corretor: dict = Depends(get_current_corretor)):
    """Confirma ou cancela um pedido de reserva.

    Cancelar libera o lote de volta para 'disponivel' automaticamente;
    confirmar mantém o lote 'reservado' até virar venda (atualizada à parte
    no lote, via PATCH /condominios/lotes/{id}/status). Um corretor comum que
    age numa reserva ainda sem dono a "reivindica" automaticamente.

    Confirmar (status='confirmada') exige admin — mesmo padrão de aprovar
    proposta (ver PATCH /crm/propostas/{id}/status): é a etapa que retém o
    lote de vez, então passa por uma segunda pessoa antes de valer. O
    corretor comum continua livre pra criar, editar, cancelar e gerar o link
    de qualificação normalmente.
    """
    sb = get_supabase()
    reserva = sb.table("reservas").select("*").eq("id", reserva_id).limit(1).execute().data
    if not reserva:
        raise HTTPException(404, "Reserva não encontrada.")
    reserva = reserva[0]
    if not _pode_mexer_na_reserva(corretor, reserva):
        raise HTTPException(403, "Esta reserva é de outro corretor.")
    if payload.status == "confirmada" and not eh_admin(corretor):
        raise HTTPException(403, "Só um administrador pode confirmar a reserva.")
    if payload.status in _SO_ADMIN_RESERVA and not eh_admin(corretor):
        raise HTTPException(403, "Só um administrador pode colocar a reserva nesse status.")
    if payload.corretor_id and payload.corretor_id != reserva.get("corretor_id") and not eh_admin(corretor):
        raise HTTPException(403, "Só um administrador pode passar a reserva pra outro corretor.")
    atual = reserva["status"]
    if payload.status == atual and not payload.corretor_id:
        return reserva  # nada muda (ex.: cancelar de novo uma reserva já cancelada)
    if payload.status != atual and payload.status not in _TRANSICOES_RESERVA.get(atual, set()):
        if atual == "cancelada":
            raise HTTPException(
                409,
                "Reserva cancelada não pode ser reaberta (o lote pode já estar com outra pessoa). "
                "Se o lote estiver disponível, crie uma reserva nova.",
            )
        raise HTTPException(409, f"Não dá pra mudar a reserva de '{atual}' para '{payload.status}'.")
    if payload.status == "cancelada" and atual != "cancelada":
        viva = proposta_viva_da_reserva(sb, reserva)
        if viva:
            raise HTTPException(
                409,
                f"Esta reserva é da proposta Nº {int(viva.get('numero') or 0):04d} ({viva['status']}) — "
                "cancele a proposta (o lote é liberado junto).",
            )
    if payload.status == "confirmada":
        outros = detentores(sb, reserva["lote_id"], exceto_reserva_id=reserva_id,
                            exceto_proposta_id=reserva.get("proposta_id"))
        if outros:
            raise HTTPException(409, "O lote desta reserva está com outra pessoa: " + "; ".join(outros) + ".")
        lote_atual = sb.table("lotes").select("status").eq("id", reserva["lote_id"]).limit(1).execute().data
        if lote_atual and lote_atual[0]["status"] == "vendido" and not reserva.get("proposta_id"):
            raise HTTPException(409, "Este lote já consta como vendido.")

    updates: dict = {"status": payload.status}
    if payload.corretor_id:
        updates["corretor_id"] = payload.corretor_id
    elif reserva.get("corretor_id") is None and not eh_admin(corretor):
        updates["corretor_id"] = corretor["id"]

    updated = sb.table("reservas").update(updates).eq("id", reserva_id).execute().data[0]
    if payload.status == "cancelada" and atual != "cancelada":
        liberar_lote_se_livre(sb, reserva["lote_id"], exceto_reserva_id=reserva_id)
    elif payload.status == "confirmada":
        # Re-trava o lote mesmo se ele já tiver voltado a 'disponivel'
        # sozinho antes disso (ex.: a reserva expirou pelas 72h — ver
        # _expirar_vencidas — e foi confirmada na mão depois). Sem isso,
        # confirmar uma reserva "revivida" não garante que o lote está
        # realmente travado (bug real visto em 26/09 — ver comentário
        # equivalente em crm.py::_gerar_reserva_da_proposta_aprovada).
        sb.table("lotes").update({"status": "reservado"}).eq("id", reserva["lote_id"]).eq(
            "status", "disponivel"
        ).execute()
    acao = "confirmou_reserva" if payload.status == "confirmada" else (
        "cancelou_reserva" if payload.status == "cancelada" else "mudou_status_reserva"
    )
    registrar_log(
        sb, corretor, acao, "reserva", reserva_id,
        f"Mudou status da reserva (cliente: {reserva.get('nome') or 'sem nome'}) pra '{payload.status}'.",
        {"status_anterior": reserva["status"], "status_novo": payload.status},
    )
    return updated
