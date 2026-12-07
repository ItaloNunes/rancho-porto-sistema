-- 0041 — Porto Franco pós-Black (07/12/2026): lotes maiores que 200 m² não
-- vendidos passam a R$ 475/m² (mesma proporção do lote de 200 m² a
-- R$ 95.000), plano 10% entrada + 100 parcelas + 10% chave. Já aplicado
-- direto no banco em 07/12 (log 'campanha_preco', ator INV).
with novos as (
  select l.id, round(l.tamanho_m2*475, 2) v from lotes l join condominios c on c.id=l.condominio_id
  where c.nome='Porto Franco Residencial' and l.tamanho_m2 > 200 and l.status <> 'vendido'
)
update lotes l set valor_total = n.v, entrada = round(n.v*0.10,2), entrega = round(n.v*0.10,2),
  parcela_mensal = round((n.v - 2*round(n.v*0.10,2))/100, 2), qtd_parcelas = 100
from novos n where n.id = l.id;
