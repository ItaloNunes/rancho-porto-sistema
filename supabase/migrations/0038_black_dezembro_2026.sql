-- Black do Corretor (05 e 06/12/2026) — pedido do Ítalo, valores confirmados
-- pelo financeiro em 04/12.
--
--   Sábado 05/12 00:00 (Fortaleza/Brasília) -> aplica os preços do panfleto
--   Segunda 07/12 00:00                      -> encerra e aplica a tabela nova
--
-- Black (só o que está no panfleto):
--   Porto Franco, lotes de 200 m²: R$ 74.990 = 10% entrada + 100 x 599,92 + 10% chaves
--   Rancho Texas, todos os lotes:  R$ 249,875/m² (199.900 / 800) = 10% + 100x + 10% chaves
--   Riviera, lotes de 200 m²:      R$ 185.250 = 10% entrada + 100 x 1.667,25 (sem chave)
--   Veneza: casa 75 m² R$ 310.000 / casa 67 m² R$ 285.000 (plano recalculado: 5% + 36x + 3 balões + financiamento)
--
-- Depois da Black (segunda):
--   Porto Franco, lotes de 200 m²: R$ 95.000 = 10% + 100 x 760,00 + 10% chaves
--   Riviera, todos: preço normal, mas com 10% de entrada (era 5%)
--   Rancho Texas e Veneza: voltam exatamente ao preço de antes da Black
--
-- Lote vendido não é tocado. Cada troca entra no histórico de preços (trigger
-- da 0025) e no log de auditoria como INV.

create table if not exists precos_antes_black_2026 as
select l.id as lote_id, c.slug, l.status, l.tamanho_m2, l.area_construida_m2,
       l.valor_total, l.entrada, l.entrega, l.parcela_mensal, l.qtd_parcelas,
       l.qtd_baloes, l.valor_balao, l.financiamento, now() as salvo_em
from lotes l join condominios c on c.id = l.condominio_id
where c.slug in ('porto-franco', 'rancho-texas', 'riviera', 'veneza')
  and l.status <> 'vendido';

alter table precos_antes_black_2026 enable row level security;

create or replace function black_2026_aplicar() returns void
language plpgsql security definer set search_path = public as $$
declare n_pf int; n_rt int; n_rv int; n_vz int;
begin
  -- Porto Franco 200 m²
  update lotes l set valor_total = 74990, entrada = 7499, entrega = 7499,
         parcela_mensal = 599.92, qtd_parcelas = 100
  from precos_antes_black_2026 b
  where b.lote_id = l.id and b.slug = 'porto-franco' and b.tamanho_m2 = 200 and l.status <> 'vendido';
  get diagnostics n_pf = row_count;

  -- Rancho Texas: R$ 249,875/m²; a chave absorve a diferença de centavos
  with calc as (
    select b.lote_id, round(b.tamanho_m2 * 249.875, 2) as v from precos_antes_black_2026 b
    where b.slug = 'rancho-texas'
  ), c2 as (
    select lote_id, v, round(v * 0.10, 2) as e, round((v - 2 * round(v * 0.10, 2)) / 100, 2) as p from calc
  )
  update lotes l set valor_total = c2.v, entrada = c2.e, parcela_mensal = c2.p,
         entrega = c2.v - c2.e - 100 * c2.p, qtd_parcelas = 100
  from c2 where c2.lote_id = l.id and l.status <> 'vendido';
  get diagnostics n_rt = row_count;

  -- Riviera 200 m²
  update lotes l set valor_total = 185250, entrada = 18525, parcela_mensal = 1667.25, qtd_parcelas = 100
  from precos_antes_black_2026 b
  where b.lote_id = l.id and b.slug = 'riviera' and b.tamanho_m2 = 200 and l.status <> 'vendido';
  get diagnostics n_rv = row_count;

  -- Veneza: só as duas casas do panfleto, mesmo plano de hoje
  -- (5% entrada + 36 parcelas = 15% + 3 balões = 10% + financiamento = resto)
  with v as (
    select b.lote_id, case b.valor_total when 343000 then 310000 else 285000 end::numeric as v
    from precos_antes_black_2026 b
    where b.slug = 'veneza' and b.valor_total in (343000, 299000)
  ), c as (
    select lote_id, v, round(v * 0.05, 2) as e, round(v * 0.15 / 36, 2) as p, round(v * 0.10 / 3, 2) as bl from v
  )
  update lotes l set valor_total = c.v, entrada = c.e, parcela_mensal = c.p, qtd_parcelas = 36,
         valor_balao = c.bl, qtd_baloes = 3, financiamento = c.v - c.e - 36 * c.p - 3 * c.bl
  from c
  where c.lote_id = l.id and l.status <> 'vendido';
  get diagnostics n_vz = row_count;

  insert into logs_auditoria (ator_id, ator_nome, ator_papel, acao, entidade, entidade_id, descricao, detalhes)
  values (null, 'INV', 'admin', 'campanha_preco', 'lote', null,
          'Black do Corretor: preços promocionais aplicados (válidos até domingo 06/12).',
          jsonb_build_object('porto_franco', n_pf, 'rancho_texas', n_rt, 'riviera', n_rv, 'veneza', n_vz));
end $$;

create or replace function black_2026_encerrar() returns void
language plpgsql security definer set search_path = public as $$
declare n_pf int; n_rt int; n_rv int; n_vz int;
begin
  -- Rancho Texas e Veneza: exatamente o preço de antes
  update lotes l set valor_total = b.valor_total, entrada = b.entrada, entrega = b.entrega,
         parcela_mensal = b.parcela_mensal, qtd_parcelas = b.qtd_parcelas
  from precos_antes_black_2026 b
  where b.lote_id = l.id and b.slug = 'rancho-texas' and l.status <> 'vendido';
  get diagnostics n_rt = row_count;

  update lotes l set valor_total = b.valor_total, entrada = b.entrada, parcela_mensal = b.parcela_mensal,
         qtd_parcelas = b.qtd_parcelas, valor_balao = b.valor_balao, qtd_baloes = b.qtd_baloes,
         financiamento = b.financiamento
  from precos_antes_black_2026 b
  where b.lote_id = l.id and b.slug = 'veneza' and l.status <> 'vendido' and l.valor_total <> b.valor_total;
  get diagnostics n_vz = row_count;

  -- Porto Franco 200 m²: nova tabela R$ 95.000
  update lotes l set valor_total = 95000, entrada = 9500, entrega = 9500,
         parcela_mensal = 760.00, qtd_parcelas = 100
  from precos_antes_black_2026 b
  where b.lote_id = l.id and b.slug = 'porto-franco' and b.tamanho_m2 = 200 and l.status <> 'vendido';
  get diagnostics n_pf = row_count;

  -- Riviera: preço normal com 10% de entrada; a entrada absorve os centavos
  with c as (
    select b.lote_id, b.valor_total as v, round(b.valor_total * 0.90 / 100, 2) as p
    from precos_antes_black_2026 b where b.slug = 'riviera'
  )
  update lotes l set valor_total = c.v, parcela_mensal = c.p, entrada = c.v - 100 * c.p, qtd_parcelas = 100
  from c where c.lote_id = l.id and l.status <> 'vendido';
  get diagnostics n_rv = row_count;

  insert into logs_auditoria (ator_id, ator_nome, ator_papel, acao, entidade, entidade_id, descricao, detalhes)
  values (null, 'INV', 'admin', 'campanha_preco', 'lote', null,
          'Fim da Black do Corretor: Rancho Texas e Veneza voltaram ao preço normal; Porto Franco 200 m² em R$ 95.000; Riviera com 10% de entrada.',
          jsonb_build_object('porto_franco', n_pf, 'rancho_texas', n_rt, 'riviera', n_rv, 'veneza', n_vz));
end $$;

revoke all on function black_2026_aplicar() from public, anon, authenticated;
revoke all on function black_2026_encerrar() from public, anon, authenticated;

-- Agendamento (UTC): 05/12 03:00 = sábado 00:00; 07/12 03:00 = segunda 00:00.
-- O job se desagenda depois de rodar, pra não repetir em dezembro de 2027.
create extension if not exists pg_cron;

select cron.schedule('black-2026-inicio', '0 3 5 12 *',
  $$ select black_2026_aplicar(); select cron.unschedule('black-2026-inicio'); $$);
select cron.schedule('black-2026-fim', '0 3 7 12 *',
  $$ select black_2026_encerrar(); select cron.unschedule('black-2026-fim'); $$);

-- 05/12 (aplicado direto no banco, a pedido do financeiro): lotes maiores do
-- Porto Franco também na Black, pelo m² (R$ 74.990 / 200 = R$ 374,95/m²),
-- 10% entrada + 100x + chaves (a chave absorve os centavos). A
-- black_2026_encerrar() foi recriada para devolver esses lotes ao preço de
-- antes (precos_antes_black_2026) na segunda.
