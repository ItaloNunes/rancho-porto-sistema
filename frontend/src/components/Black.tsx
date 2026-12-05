import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

/* Black do Corretor — 05 e 06/12/2026.
   Aparece desde sexta 04/12 21:00 (contando até a Black começar) e some sozinho
   depois de domingo 23:59 (horário de Brasília).
   Para ver antes (aprovação), abra qualquer página com ?black=1 no endereço. */

const INICIO = new Date("2026-12-05T00:00:00-03:00").getTime();
// O banner já aparece antes, contando o tempo até a Black começar.
const MOSTRA_DESDE = new Date("2026-12-04T21:00:00-03:00").getTime();
const FIM = new Date("2026-12-07T00:00:00-03:00").getTime();
const WHATSAPP = "https://wa.me/5584988004885?text=" + encodeURIComponent("Olá! Quero saber das ofertas da Black do Corretor.");

export function blackAtiva(agora = Date.now()): boolean {
  try {
    if (new URLSearchParams(window.location.search).get("black") === "1") return true;
  } catch {
    /* sem window (testes) */
  }
  return agora >= MOSTRA_DESDE && agora < FIM;
}

interface Oferta {
  slug: string;
  nome: string;
  logo: string;
  rotulo: string;
  de: string;
  por: string;
  condicao: string;
  extra?: { rotulo: string; de: string; por: string };
}

export const OFERTAS: Oferta[] = [
  {
    slug: "porto-franco",
    nome: "Porto Franco",
    logo: "/brand/porto-franco-logo.png",
    rotulo: "Lote de 200 m²",
    de: "R$ 89.990",
    por: "R$ 74.990",
    condicao: "10% de entrada + 100x de R$ 599,92",
  },
  {
    slug: "rancho-texas",
    nome: "Rancho Texas",
    logo: "/brand/rancho-texas-logo.png",
    rotulo: "Lote de 800 m²",
    de: "R$ 224.000",
    por: "R$ 199.900",
    condicao: "100x de R$ 1.599,20 · 10% nas chaves",
  },
  {
    slug: "riviera",
    nome: "Riviera",
    logo: "/brand/riviera-logo.png",
    rotulo: "Lote de 200 m²",
    de: "R$ 195.000",
    por: "R$ 185.250",
    condicao: "10% de entrada + 100x de R$ 1.667,25",
  },
  {
    slug: "veneza",
    nome: "Veneza",
    logo: "/brand/veneza-logo.png",
    rotulo: "Casa de 75 m²",
    de: "R$ 343.000",
    por: "R$ 310.000",
    condicao: "5% de entrada · negocie com o corretor",
    extra: { rotulo: "Casa de 67 m²", de: "R$ 299.000", por: "R$ 285.000" },
  },
];

export const ofertaDo = (slug: string) => OFERTAS.find((o) => o.slug === slug);

const ouro = "bg-gradient-to-r from-[#F5D27A] via-[#E8B04A] to-[#F5D27A] bg-clip-text text-transparent";

function useContagem() {
  const [agora, setAgora] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setAgora(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const alvo = agora < INICIO ? INICIO : FIM;
  const s = Math.max(0, Math.floor((alvo - agora) / 1000));
  return {
    comecou: agora >= INICIO,
    partes: [
      [Math.floor(s / 86400), "dias"],
      [Math.floor((s % 86400) / 3600), "horas"],
      [Math.floor((s % 3600) / 60), "min"],
      [s % 60, "seg"],
    ] as [number, string][],
  };
}

function Contagem() {
  const { comecou, partes } = useContagem();
  return (
    <div className="flex flex-col items-start lg:items-end gap-2">
      <span className="text-[11px] font-semibold uppercase tracking-[0.2em] text-white/60">
        {comecou ? "Termina em" : "Começa em"}
      </span>
      <div className="flex gap-2">
        {partes.map(([v, r]) => (
          <div key={r} className="w-14 sm:w-16 rounded-md border border-[#E8B04A]/30 bg-white/[0.04] py-2 text-center">
            <div className="text-xl sm:text-2xl font-bold tabular-nums text-white">{String(v).padStart(2, "0")}</div>
            <div className="text-[10px] uppercase tracking-wider text-white/50">{r}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function CartaoOferta({ o }: { o: Oferta }) {
  return (
    <Link
      to={`/condominios/${o.slug}`}
      className="group relative grid grid-rows-[auto_1fr_auto] gap-4 rounded-lg border border-[#E8B04A]/25
                 bg-gradient-to-b from-white/[0.07] to-white/[0.02] p-5 transition-all duration-200
                 hover:-translate-y-1 hover:border-[#E8B04A]/70 hover:shadow-[0_0_40px_-10px_rgba(232,176,74,.55)]"
    >
      <div className="flex items-center justify-between gap-3">
        <img src={o.logo} alt={o.nome} className="h-9 max-w-[60%] object-contain object-left brightness-0 invert" />
        <span className="rounded-full bg-[#E8B04A] px-2.5 py-1 text-[10px] font-extrabold uppercase tracking-wider text-black">
          Black
        </span>
      </div>
      <div>
        <p className="text-xs text-white/60">{o.rotulo}</p>
        <p className="mt-1 text-sm text-white/45 line-through decoration-rust/80">de {o.de}</p>
        <p className={`text-[1.7rem] leading-tight font-extrabold tracking-tight ${ouro}`}>por {o.por}</p>
        <p className="mt-1.5 text-[13px] text-white/80">{o.condicao}</p>
        {o.extra && (
          <div className="mt-3 border-t border-white/10 pt-3">
            <p className="text-xs text-white/60">{o.extra.rotulo}</p>
            <p className="text-sm">
              <span className="text-white/45 line-through decoration-rust/80">{o.extra.de}</span>{" "}
              <span className="font-bold text-[#F5D27A]">por {o.extra.por}</span>
            </p>
          </div>
        )}
      </div>
      <span className="text-[13px] font-semibold text-[#F5D27A] group-hover:text-white transition-colors">
        Ver lotes disponíveis →
      </span>
    </Link>
  );
}

function Logos() {
  const rotulo = "text-[10px] font-semibold uppercase tracking-[0.3em] text-[#E8B04A]";
  return (
    <div className="flex items-end gap-6 sm:gap-8">
      <div className="flex flex-col items-center gap-2.5">
        <span className={rotulo}>Realização</span>
        <img src="/brand/castel-logo-branco.png" alt="Castel Construções e Incorporações" className="h-12 sm:h-14 w-auto" />
      </div>
      <span className="h-16 w-px bg-[#E8B04A]/40" aria-hidden="true" />
      <div className="flex flex-col items-center gap-2.5">
        <span className={rotulo}>Marketing</span>
        <img src="/brand/personal-marketing-branco.png" alt="Personal Marketing" className="h-14 sm:h-16 w-auto" />
      </div>
    </div>
  );
}

/** Banner principal da página inicial. */
export function BlackHero() {
  return (
    <section className="relative overflow-hidden bg-[#07080B] text-white min-w-0">
      <div
        className="pointer-events-none absolute inset-0 opacity-70"
        style={{
          background:
            "radial-gradient(60rem 30rem at 15% -10%, rgba(232,176,74,.22), transparent 60%), radial-gradient(50rem 30rem at 100% 120%, rgba(196,60,60,.18), transparent 60%)",
        }}
      />
      <div className="relative max-w-6xl mx-auto px-6 sm:px-8 py-12 sm:py-16">
        <div className="grid gap-8 lg:grid-cols-[1fr_auto] lg:items-end">
          <div>
            <span className="inline-flex items-center gap-2 rounded-full border border-[#E8B04A]/40 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-[#F5D27A]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#E8B04A] animate-pulse" />
              Só neste fim de semana · 05 e 06/12
            </span>
            <h2 className="mt-5 text-[2.6rem] sm:text-6xl font-black leading-[0.95] tracking-tight">
              <span className={ouro}>BLACK</span> DO
              <br />
              CORRETOR
            </h2>
            <p className="mt-5 max-w-xl text-base sm:text-lg text-white/75">
              Não compre casa, lote ou terreno antes de conhecer essa Black. Dois dias, quatro empreendimentos,
              grandes oportunidades.
            </p>
          </div>
          <div className="flex flex-col items-start lg:items-end gap-7">
            <Logos />
            <Contagem />
          </div>
        </div>

        <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {OFERTAS.map((o) => (
            <CartaoOferta key={o.slug} o={o} />
          ))}
        </div>

        <div className="mt-8 grid gap-4 rounded-lg border border-white/10 bg-white/[0.03] p-5 md:grid-cols-[1fr_1fr_auto] md:items-center">
          <div className="flex gap-3">
            <span className="text-2xl" aria-hidden="true">☕</span>
            <div>
              <p className="font-semibold">Sábado, 05/12 · Brunch especial</p>
              <p className="font-semibold">Domingo, 06/12 · Feijoada</p>
            </div>
          </div>
          <p className="text-sm text-white/70">
            <strong className="text-white">Porto Franco Residencial</strong>, em frente ao Rancho Texas, na saída para
            Governador Dix-sept Rosado.
          </p>
          <a
            href={WHATSAPP}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center justify-center gap-2 rounded-md bg-[#E8B04A] px-5 py-3 text-sm font-bold text-black
                       hover:bg-[#F5D27A] transition-colors whitespace-nowrap"
          >
            Falar com um corretor · (84) 98800-4885
          </a>
        </div>

        <p className="mt-5 text-[11px] leading-relaxed text-white/40">
          Promoção limitada a 200 lotes do Porto Franco e 50 do Rancho Texas. Valores, parcelas e condições sujeitos a
          disponibilidade e confirmação com o corretor.
        </p>
      </div>
    </section>
  );
}

/** Selo "BLACK" sobre a foto do card do empreendimento na página inicial. */
export function BlackSelo({ slug }: { slug: string }) {
  const o = ofertaDo(slug);
  if (!o) return null;
  return (
    <div className="absolute right-3 top-3 z-[5] rounded-md bg-black/85 px-3 py-2 text-right shadow-lg ring-1 ring-[#E8B04A]/60 backdrop-blur">
      <div className="text-[10px] font-extrabold uppercase tracking-[0.2em] text-[#E8B04A]">Black</div>
      <div className="text-sm font-bold text-white">por {o.por}</div>
    </div>
  );
}

/** Faixa no topo da página do empreendimento. */
export function BlackFaixa({ slug }: { slug: string }) {
  const o = ofertaDo(slug);
  if (!o) return null;
  return (
    <div className="relative overflow-hidden bg-[#07080B] text-white min-w-0">
      <div
        className="pointer-events-none absolute inset-0 opacity-60"
        style={{ background: "radial-gradient(40rem 12rem at 10% 0%, rgba(232,176,74,.25), transparent 60%)" }}
      />
      <div className="relative max-w-6xl mx-auto px-6 sm:px-8 py-4 grid gap-3 md:grid-cols-[auto_1fr_auto] md:items-center md:gap-6">
        <span className={`text-xl font-black tracking-tight ${ouro}`}>BLACK DO CORRETOR</span>
        <p className="text-sm text-white/85">
          {o.rotulo}{" "}
          <span className="text-white/45 line-through decoration-rust/80">de {o.de}</span>{" "}
          <strong className="text-[#F5D27A] text-base">por {o.por}</strong>
          <span className="text-white/60"> · {o.condicao}</span>
          {o.extra && (
            <>
              <span className="text-white/60"> · {o.extra.rotulo} </span>
              <strong className="text-[#F5D27A]">por {o.extra.por}</strong>
            </>
          )}
          <span className="block text-[11px] text-white/45 mt-0.5">Só neste sábado e domingo, 05 e 06/12.</span>
        </p>
        <a
          href={WHATSAPP}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center justify-center rounded-md bg-[#E8B04A] px-4 py-2.5 text-sm font-bold text-black hover:bg-[#F5D27A] transition-colors whitespace-nowrap"
        >
          Quero aproveitar
        </a>
      </div>
    </div>
  );
}
