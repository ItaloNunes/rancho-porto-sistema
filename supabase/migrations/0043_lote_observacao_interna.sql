-- 0043 — Observação interna do lote (10/12/2026): aviso que só o financeiro
-- e a administração veem no painel (nunca no catálogo público nem para o
-- corretor). Usado, por exemplo, para lotes segurados "por fora", sem
-- reserva lançada no sistema: com observação, o lote não aparece como
-- "reservado sem dono" e a conferência não o libera.
alter table lotes add column if not exists observacao_interna text;
comment on column lotes.observacao_interna is 'Aviso interno do lote, só para financeiro/admin (10/12/2026).';
