-- 0042 — Numeração de contrato separada por empreendimento (07/12/2026).
-- Até aqui era uma fila só (contrato_numero_seq) para todos. Agora cada
-- empreendimento tem o seu "último número" e o próximo contrato dele pega
-- o seguinte. Contratos já numerados não mudam (exceto os que forem
-- renumerados à parte, se pedido). O mesmo número pode existir em
-- empreendimentos diferentes, por isso sai o UNIQUE global.

create table if not exists contrato_numeracao (
  condominio_id uuid primary key references condominios(id),
  ultimo integer not null
);
alter table contrato_numeracao enable row level security;

alter table propostas drop constraint if exists propostas_numero_contrato_key;

create or replace function atribuir_numero_contrato(p_proposta uuid)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  n integer;
  cond uuid;
begin
  select p.numero_contrato, l.condominio_id into n, cond
  from propostas p join lotes l on l.id = p.lote_id
  where p.id = p_proposta
  for update of p;
  if not found then
    raise exception 'proposta % não encontrada', p_proposta;
  end if;
  if n is null then
    -- empreendimento sem ponto de partida cadastrado: continua do maior
    -- número que ele já tem (ou começa no 1)
    insert into contrato_numeracao (condominio_id, ultimo)
    select cond, coalesce(max(p2.numero_contrato), 0)
    from propostas p2 join lotes l2 on l2.id = p2.lote_id
    where l2.condominio_id = cond
    on conflict (condominio_id) do nothing;
    update contrato_numeracao set ultimo = ultimo + 1
    where condominio_id = cond
    returning ultimo into n;
    update propostas set numero_contrato = n where id = p_proposta;
  end if;
  return n;
end;
$$;

revoke all on function atribuir_numero_contrato(uuid) from public, anon, authenticated;
grant execute on function atribuir_numero_contrato(uuid) to service_role;

-- Rancho Texas (pedido da Nayane, 07/12): segue a numeração de fora do
-- sistema a partir do 59, na ordem: os 2 da Igreja (lote 77 e lote 204),
-- o do Andrey (lote 72) e o do Rodrigues Marques (lote 201). Próximo: 63.
update propostas set numero_contrato = 59 where id = '74e9c000-7499-49aa-be8c-934baa1ac552';
update propostas set numero_contrato = 60 where id = '56b781c5-8f92-4725-a6d2-91fe9821809b';
update propostas set numero_contrato = 61 where id = 'a8fd8b29-cf7f-4ec3-8ddc-35fa87621b91';
update propostas set numero_contrato = 62 where id = 'ae07b2d1-d818-448f-9cd2-f2ed0baccbbd';
insert into contrato_numeracao (condominio_id, ultimo)
select id, 62 from condominios where nome = 'Rancho Texas'
on conflict (condominio_id) do update set ultimo = excluded.ultimo;

-- Demais empreendimentos: continuam do maior número que já têm.
insert into contrato_numeracao (condominio_id, ultimo)
select l.condominio_id, max(p.numero_contrato)
from propostas p join lotes l on l.id = p.lote_id
where p.numero_contrato is not null
group by l.condominio_id
on conflict (condominio_id) do nothing;

insert into logs_auditoria (ator_id, ator_nome, ator_papel, acao, entidade, entidade_id, descricao, detalhes)
values (null, 'INV', 'admin', 'numeracao_contrato', 'proposta', null,
  'Numeração de contrato separada por empreendimento. Rancho Texas renumerado: Igreja lote 77 = 59 (era 123), Igreja lote 204 = 60 (era 124), Andrey lote 72 = 61 (era 131), Rodrigues Marques lote 201 = 62 (era 128). Próximo do Rancho: 63.',
  '{"rancho_texas": {"123": 59, "124": 60, "131": 61, "128": 62}}'::jsonb);
