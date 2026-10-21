import { type ForecastDay, type StationCard } from "./api";
import { dayLabel, fmtDate, fmtPercent, fmtValue, conditionText, historySentence, monthName } from "./format";
import { trendSvg } from "./chart";
import { levelColor } from "./levels";
import * as state from "./state";

type Props = { cls?: string; text?: string };

function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Props = {},
  ...children: (Node | string)[]
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  if (props.cls) el.className = props.cls;
  if (props.text !== undefined) el.textContent = props.text;
  el.append(...children);
  return el;
}

function card(label: string, wide = false): HTMLElement {
  return h("div", { cls: wide ? "card wide" : "card" }, h("div", { cls: "label", text: label }));
}

export function stateMessage(data: StationCard): string | null {
  if (data.state === "stale") {
    const last = [...data.observed].reverse().find((o) => o.date)?.date ?? null;
    return last ? `Nessun dato recente dal ${fmtDate(last)}` : "Nessun dato recente";
  }
  if (data.state === "no_model") return "Modello non ancora addestrato: esegui aria train";
  return null;
}

function explained(c: HTMLElement, msg: string): HTMLElement {
  c.append(h("div", { cls: "empty", text: msg }));
  return c;
}

function todayTomorrow(data: StationCard, msg: string | null): HTMLElement {
  const c = card("Oggi → domani");
  if (msg) return explained(c, msg);
  const [today, tomorrow] = data.days as (ForecastDay | undefined)[];
  const lead = tomorrow ?? today;
  if (!today || !lead) return explained(c, "Previsione non disponibile");
  c.style.borderColor = levelColor(lead.level);
  const text = tomorrow ? `${fmtValue(today.q50)} → ${fmtValue(tomorrow.q50)}` : fmtValue(today.q50);
  const big = h("div", { cls: "big", text });
  big.style.color = levelColor(lead.level);
  big.append(h("span", { cls: "unit", text: ` ${data.limit.unit}` }));
  c.append(big);
  if (tomorrow && tomorrow.p_exceed !== null) {
    const pill = h("span", { cls: "pill", text: `${fmtPercent(tomorrow.p_exceed)} di superare il limite domani` });
    pill.style.color = levelColor(tomorrow.level);
    pill.style.background = `${levelColor(tomorrow.level)}22`;
    c.append(h("div", { cls: "row" }, pill));
  }
  const ex = data.exceedances;
  const unit = ex.unit === "hours" ? "ore" : "giorni";
  const count = h("b", { text: String(ex.count) });
  if (ex.count > ex.allowed) count.style.color = levelColor("over");
  c.append(
    h("div", { cls: "muted row" }, `Superamenti nel ${new Date().getFullYear()}: `, count, ` su ${ex.allowed} ${unit} consentiti`),
  );
  return c;
}

function whenImproves(data: StationCard, msg: string | null): HTMLElement {
  const c = card("Quando migliora");
  const w = data.when_improves;
  if (msg || !w) return explained(c, msg ?? "Previsione non disponibile");
  if (w.status === "already_ok") {
    const big = h("div", { cls: "big", text: "Già sotto il limite" });
    big.style.color = levelColor("ok");
    c.append(big);
  } else if (w.status === "not_in_horizon") {
    const big = h("div", { cls: "big", text: "Non nei prossimi 4 giorni" });
    big.style.color = levelColor("over");
    c.append(big);
  } else {
    const big = h("div", { cls: "big", text: w.date ? dayLabel(w.date) : "" });
    big.style.color = levelColor("ok");
    c.append(big);
    const prob = w.probability !== null ? ` · probabilità ${fmtPercent(w.probability)}` : "";
    c.append(h("div", { text: `primo giorno sotto il limite${prob}` }));
  }
  return c;
}

function trend(data: StationCard): HTMLElement {
  const c = card("Andamento", true);
  const wrap = h("div", { cls: "trend" });
  if (data.observed.length === 0 && data.days.length === 0) {
    return explained(c, "Nessuna misura disponibile");
  }
  wrap.innerHTML = trendSvg(data.observed, data.days, data.limit.value); // numbers and Italian day labels only
  c.append(wrap);
  const caption = data.days.length > 0
    ? "Linea grigia: misurato · tratteggio blu: modello con fascia di incertezza"
    : "Linea grigia: misurato";
  c.append(h("div", { cls: "muted", text: caption }));
  return c;
}

function historyCard(data: StationCard): HTMLElement {
  const c = card("Rispetto allo storico");
  const hist = data.history;
  if (!hist) return explained(c, "Storico insufficiente per il confronto");
  const month = monthName(hist.date);
  c.append(h("div", { text: historySentence(hist, month) }));
  const scale = Math.max(data.limit.value * 1.6, hist.value * 1.1, hist.p75 * 1.1);
  const pos = (v: number) => Math.max(2, Math.min(98, (v / scale) * 100));
  const bar = h("div", { cls: "bar" });
  const band = h("div", { cls: "band" });
  band.style.left = `${pos(hist.p25)}%`;
  band.style.width = `${pos(hist.p75) - pos(hist.p25)}%`;
  const dot = h("div", { cls: "dot" });
  dot.style.left = `${pos(hist.value)}%`;
  const level = hist.value > data.limit.value ? "over" : hist.value > data.limit.value * 0.8 ? "near" : "ok";
  dot.style.background = levelColor(level);
  const normal = h("div", { cls: "t", text: `normale per ${month}` });
  normal.style.left = `${(pos(hist.p25) + pos(hist.p75)) / 2}%`;
  normal.style.top = "15px";
  const now = h("div", { cls: "t", text: `${dayLabel(hist.date)}: ${fmtValue(hist.value)}` });
  now.style.left = `${pos(hist.value)}%`;
  now.style.top = "-17px";
  bar.append(band, dot, normal, now);
  c.append(bar);
  const means = hist.yearly_means.map((m) => `${m.year} → ${fmtValue(m.mean)}`).join(" · ");
  c.append(h("div", { cls: "muted", text: `Media di ${month}: ${means}` }));
  return c;
}

function conditionsCard(data: StationCard, msg: string | null): HTMLElement {
  const c = card("Cosa deve succedere per migliorare");
  if (msg) return explained(c, msg);
  const cond = data.conditions;
  if (cond.status === "already_ok") return explained(c, "Già sotto il limite");
  if (cond.status === "insufficient_data" || cond.items.length === 0) {
    return explained(c, "Pochi casi simili nello storico");
  }
  c.append(h("div", { cls: "muted", text: "Nei giorni simili del passato il valore è sceso sotto il limite quando:" }));
  const ul = h("ul", { cls: "cond" });
  for (const it of cond.items) {
    const li = h("li", { text: conditionText(it, data.limit.pollutant) });
    li.classList.add(it.forecast_date ? "yes" : "no");
    ul.append(li);
  }
  c.append(ul);
  return c;
}

export function renderCard(el: HTMLElement, data: StationCard, app: state.AppState): void {
  const st = data.station;
  const msg = stateMessage(data);
  const title = h("div", { cls: "title" }, h("h2", { text: st.name }));
  const where = [st.comune, st.provincia ? `(${st.provincia})` : null].filter(Boolean).join(" ");
  title.append(h("span", { text: `${where ? where + " · " : ""}${app.pollutant} · ${data.limit.label}` }));
  const parts: HTMLElement[] = [title];

  if (st.siblings.length > 0) {
    const sel = h("select", { cls: "station-select" });
    sel.setAttribute("aria-label", "Altra stazione dello stesso comune");
    for (const s of [{ station_id: st.station_id, name: st.name }, ...st.siblings]) {
      const o = h("option", { text: s.name });
      o.value = s.station_id;
      o.selected = s.station_id === st.station_id;
      sel.append(o);
    }
    sel.onchange = () => state.set({ stationId: sel.value });
    parts.push(h("div", { cls: "selector" }, "Stazione: ", sel));
  }

  const grid = h("div", { cls: "grid" });
  grid.append(
    todayTomorrow(data, msg),
    whenImproves(data, msg),
    trend(data),
    historyCard(data),
    conditionsCard(data, msg),
  );
  parts.push(grid);
  el.replaceChildren(...parts);
}
