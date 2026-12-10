import { formatArea, formatMoney } from "../lib/api";
import type { Lote } from "../types";

const STATUS_LABEL: Record<string, string> = {
  disponivel: "Disponível",
  reservado: "Reservado",
  vendido: "Vendido",
};

const ROW_COLS = "1.4fr 1fr 1.3fr 1.1fr 1.1fr 1fr";
// Casas com balões anuais + saldo por financiamento (Veneza, 10/12): o
// corretor vê o plano inteiro já na lista, sem precisar abrir a ficha.
const ROW_COLS_BALOES = "1.3fr 0.9fr 1.1fr 1fr 1fr 1.1fr 1.1fr 0.9fr";

const temBaloes = (l: Lote) => Boolean(l.qtd_baloes || l.financiamento);
const parcelaTxt = (l: Lote) =>
  l.parcela_mensal != null ? `${l.qtd_parcelas ? `${l.qtd_parcelas}× ` : ""}${formatMoney(l.parcela_mensal)}` : "—";
const baloesTxt = (l: Lote) => (l.qtd_baloes ? `${l.qtd_baloes}× ${formatMoney(l.valor_balao)}` : "—");

export default function ListaLotes({
  lotes,
  onSelecionar,
  vazioMensagem,
}: {
  lotes: Lote[];
  onSelecionar: (id: string) => void;
  vazioMensagem?: string;
}) {
  if (lotes.length === 0) {
    return (
      <div className="card p-16 text-center text-ink-soft text-sm">
        {vazioMensagem ?? "Nenhum lote encontrado com esses filtros."}
      </div>
    );
  }
  const comBaloes = lotes.some(temBaloes);
  const cols = comBaloes ? ROW_COLS_BALOES : ROW_COLS;
  return (
    <div className="card overflow-hidden">
      <div
        className="hidden md:grid gap-3 px-5 py-3 text-[11px] font-semibold tracking-wide text-ink-soft uppercase
                   bg-surface-alt border-b border-border"
        style={{ gridTemplateColumns: cols }}
      >
        <span>Lote</span>
        <span>Área</span>
        <span>Valor total</span>
        <span>Entrada</span>
        <span>Parcelas</span>
        {comBaloes && <span>Balões anuais</span>}
        {comBaloes && <span>Financiamento</span>}
        <span>Situação</span>
      </div>
      <div className="max-h-[560px] overflow-y-auto scrollbar-thin divide-y divide-border">
        {lotes.map((l) => (
          <button key={l.id} onClick={() => onSelecionar(l.id)} className="w-full text-left hover:bg-surface-alt transition-colors">
            {/* Linha em tabela — telas médias/grandes */}
            <div className="hidden md:grid items-center gap-3 px-5 py-3.5 text-sm" style={{ gridTemplateColumns: cols }}>
              <span className="font-medium text-ink">
                {l.identificador}
                <span className="block text-xs text-ink-soft font-normal">
                  {l.detalhes ?? `quadra ${l.quadra}`}
                </span>
              </span>
              <span className="text-ink-soft">
                {formatArea(l.tamanho_m2)}
                {l.area_construida_m2 ? (
                  <span className="block text-xs">{formatArea(l.area_construida_m2)} construídos</span>
                ) : null}
              </span>
              <span className="font-medium">{formatMoney(l.valor_total)}</span>
              <span className="text-ink-soft">{formatMoney(l.entrada)}</span>
              <span className="text-ink-soft">{parcelaTxt(l)}</span>
              {comBaloes && <span className="text-ink-soft">{baloesTxt(l)}</span>}
              {comBaloes && (
                <span className="text-ink-soft">
                  {l.financiamento ? formatMoney(l.financiamento) : "—"}
                  {l.financiamento ? <span className="block text-[11px]">após as parcelas</span> : null}
                </span>
              )}
              <span>
                <span className={`badge badge-${l.status}`}>{STATUS_LABEL[l.status]}</span>
              </span>
            </div>

            {/* Cartão — telas pequenas */}
            <div className="md:hidden px-5 py-4 grid gap-2.5">
              <div className="flex items-center justify-between">
                <span className="font-medium text-ink text-sm">
                  {l.identificador}
                  <span className="block text-xs text-ink-soft font-normal">
                    {l.detalhes ?? `quadra ${l.quadra}`}
                  </span>
                </span>
                <span className={`badge badge-${l.status}`}>{STATUS_LABEL[l.status]}</span>
              </div>
              <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[13px]">
                <span className="text-ink-soft">
                  Área <strong className="text-ink font-medium">{formatArea(l.tamanho_m2)}</strong>
                </span>
                <span className="text-ink-soft">
                  Entrada <strong className="text-ink font-medium">{formatMoney(l.entrada)}</strong>
                </span>
                <span className="text-ink-soft col-span-2">
                  Valor total <strong className="text-ink font-medium">{formatMoney(l.valor_total)}</strong>
                </span>
                <span className="text-ink-soft col-span-2">
                  Parcelas <strong className="text-ink font-medium">{parcelaTxt(l)}</strong>
                </span>
                {temBaloes(l) && (
                  <>
                    <span className="text-ink-soft col-span-2">
                      Balões anuais <strong className="text-ink font-medium">{baloesTxt(l)}</strong>
                    </span>
                    <span className="text-ink-soft col-span-2">
                      Financiamento <strong className="text-ink font-medium">{formatMoney(l.financiamento)}</strong>
                    </span>
                  </>
                )}
              </div>
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}
