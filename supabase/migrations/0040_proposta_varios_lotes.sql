-- 0040 — Vários lotes na mesma proposta/contrato (06/12/2026).
-- lote_id continua sendo o lote principal; os demais lotes do mesmo
-- empreendimento comprados juntos ficam aqui. Contrato e proposta listam
-- todos e somam áreas e valores.
alter table propostas add column if not exists lotes_adicionais uuid[] not null default '{}';
create index if not exists propostas_lotes_adicionais_idx on propostas using gin (lotes_adicionais);
comment on column propostas.lotes_adicionais is 'Lotes do mesmo empreendimento vendidos junto com lote_id na mesma proposta/contrato (06/12/2026).';
