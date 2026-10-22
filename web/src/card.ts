import { getCams, type CamsPoint, type ForecastDay, type Pollutant, type StationCard } from "./api";
import { addDays, dayLabel, fmtDate, fmtPercent, fmtValue, conditionText, historySentence, monthName } from "./format";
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
  if (data.state === "no_model") return "Modello non ancora addestrato: chiudi l'app ed esegui aria train";
  return null;
}

function explained(c: HTMLElement, msg: string): HTMLElement {
  c.append(h("div", { cls: "empty", text: msg }));
  return c;
}

export type TodayTomorrow = {
  today: ForecastDay | undefined;
  tomorrow: ForecastDay | undefined;
  text: string;
  /** ISO dates of today/tomorrow with no forecast row. */
  missing: string[];
};

/** Today's and tomorrow's rows matched by date (from the server's today), never by position. */
export function todayTomorrowView(data: StationCard): TodayTomorrow {
  const dates = [data.today, addDays(data.today, 1)];
  const [today, tomorrow] = dates.map((d) => data.days.find((x) => x.date === d));
  const show = (x: ForecastDay | undefined) => (x ? fmtValue(x.q50) : "—");
  const missing = dates.filter((_, i) => ![today, tomorrow][i]);
  return { today, tomorrow, text: `${show(today)} → ${show(tomorrow)}`, missing };
}

function todayTomorrow(data: StationCard, msg: string | null): HTMLElement {
  const c = card("Oggi → domani");
  if (msg) return explained(c, msg);
  const view = todayTomorrowView(data);
  const { today, tomorrow } = view;
  const lead = tomorrow ?? today;
  if (!lead) return explained(c, "Previsione non disponibile");
  c.style.borderColor = levelColor(lead.level);
  const big = h("div", { cls: "big", text: view.text });
  big.style.color = levelColor(lead.level);
  big.append(h("span", { cls: "unit", text: ` ${data.limit.unit}` }));
  c.append(big);
  if (view.missing.length > 0) {
    const days = view.missing.map(dayLabel).join(" e ");
    c.append(h("div", { cls: "muted", text: `Nessuna previsione per ${days}` }));
  }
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
    h("div", { cls: "muted row" }, `Superamenti nel ${data.today.slice(0, 4)}: `, count, ` su ${ex.allowed} ${unit} consentiti`),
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

const camsCache = new Map<string, CamsPoint[]>();

function trend(data: StationCard, app: state.AppState): HTMLElement {
  const c = card("Andamento", true);
  if (data.observed.length === 0 && data.days.length === 0) {
    return explained(c, "Nessuna misura disponibile");
  }
  const wrap = h("div", { cls: "trend" });
  const legend = h("div", { cls: "muted" });
  const note = h("span", { cls: "cams-note" });
  const box = h("input");
  box.type = "checkbox";
  box.checked = app.cams;
  const toggle = h("label", { cls: "cams-toggle" }, box, " Confronta con Copernicus ", note);
  const base = data.days.length > 0
    ? "Linea grigia: misurato · tratteggio blu: modello con fascia di incertezza"
    : "Linea grigia: misurato";
  const key = `${data.station.station_id}|${data.limit.pollutant}`;

  const draw = (cams?: CamsPoint[]) => {
    // numbers and Italian day labels only
    wrap.innerHTML = trendSvg(data.observed, data.days, data.limit.value, cams);
    legend.textContent = cams && cams.length > 0 ? `${base} · viola: Copernicus CAMS` : base;
  };
  const update = async () => {
    note.textContent = "";
    if (!box.checked) return draw();
    let cams = camsCache.get(key);
    if (!cams) {
      draw();
      note.textContent = "Carico Copernicus…";
      try {
        cams = await getCams(data.station.station_id, data.limit.pollutant as Pollutant);
        camsCache.set(key, cams);
      } catch {
        if (!wrap.isConnected) return;
        box.checked = false;
        state.set({ cams: false });
        note.textContent = "Copernicus non raggiungibile";
        return;
      }
      if (!wrap.isConnected || !box.checked) return;
      note.textContent = cams.length === 0 ? "Nessun dato Copernicus per questa stazione" : "";
    }
    draw(cams);
  };
  box.onchange = () => {
    state.set({ cams: box.checked });
    void update();
  };
  draw();
  c.append(wrap, legend, toggle);
  if (box.checked) void update();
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
  const ym = hist.yearly_means;
  const picks = ym.length > 0 ? [ym[0], ym[Math.floor((ym.length - 1) / 2)], ym[ym.length - 1]] : [];
  const shown = picks.filter((m, i) => picks.findIndex((o) => o.year === m.year) === i);
  if (shown.length > 0) {
    const line = h("div", { cls: "muted", text: `Media di ${month}: ` });
    shown.forEach((m, i) => {
      if (i > 0) line.append(" · ");
      line.append(`${m.year} → `, h("b", { text: fmtValue(m.mean) }));
    });
    c.append(line);
  }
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
    trend(data, app),
    historyCard(data),
    conditionsCard(data, msg),
  );
  parts.push(grid);
  el.replaceChildren(...parts);
}
