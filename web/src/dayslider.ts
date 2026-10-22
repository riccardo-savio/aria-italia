export const FIRST_DAY = -1;
export const LAST_DAY = 4;
const STEP_MS = 1000;

export const dayToIndex = (day: number): number => day - FIRST_DAY;
export const indexToDay = (index: number): number => index + FIRST_DAY;

/** The day after `day` when starting playback: 4 wraps to yesterday. */
export function nextPlayDay(day: number): number {
  return day >= LAST_DAY ? FIRST_DAY : day + 1;
}

/** Days visited by a playback started at `start` (excluding `start`, ending at day 4). */
export function playSequence(start: number): number[] {
  const seq: number[] = [];
  for (let d = nextPlayDay(start); ; d++) {
    seq.push(d);
    if (d >= LAST_DAY) return seq;
  }
}

/** Result of the range input moving to `rawIndex` while the slider shows `day`. */
export function sliderStep(day: number, rawIndex: number): { day: number; changed: boolean } {
  const next = indexToDay(Math.min(Math.max(Math.round(rawIndex), 0), dayToIndex(LAST_DAY)));
  return { day: next, changed: next !== day };
}

export type DaySliderOptions = {
  labels: string[];
  value: number;
  onInput: (day: number) => void;
  /** Called on release / tick click / each playback step; playback waits for the returned promise. */
  onChange: (day: number) => void | Promise<void>;
};

export type DaySlider = {
  setLabels: (labels: string[]) => void;
  setValue: (day: number) => void;
  stop: () => void;
};

export function initDaySlider(container: HTMLElement, opts: DaySliderOptions): DaySlider {
  let labels = opts.labels;
  let day = opts.value;
  let playToken = 0; // bumped to cancel a running playback
  let playing = false;

  const root = document.createElement("div");
  root.className = "dayslider";
  const play = document.createElement("button");
  play.type = "button";
  play.className = "dsplay";
  const body = document.createElement("div");
  body.className = "dsbody";
  const range = document.createElement("input");
  range.type = "range";
  range.min = "0";
  range.max = String(dayToIndex(LAST_DAY));
  range.step = "1";
  range.setAttribute("aria-label", "Giorno");
  const ticks = document.createElement("div");
  ticks.className = "dsticks";
  const tickEls = labels.map((_, i) => {
    const t = document.createElement("button");
    t.type = "button";
    t.style.left = `calc(8px + (100% - 16px) * ${i / dayToIndex(LAST_DAY)})`; // under the thumb centre
    t.onclick = () => {
      stop();
      commit(indexToDay(i));
    };
    ticks.appendChild(t);
    return t;
  });
  body.append(range, ticks);
  root.append(play, body);
  container.appendChild(root);

  function paint(): void {
    range.value = String(dayToIndex(day));
    range.setAttribute("aria-valuetext", labels[dayToIndex(day)] ?? "");
    tickEls.forEach((t, i) => {
      t.textContent = labels[i] ?? "";
      t.classList.toggle("on", indexToDay(i) === day);
    });
    paintPlay();
  }

  // Play button only: stopping must never rewrite the range value (it holds the user's new position).
  function paintPlay(): void {
    play.textContent = playing ? "⏸" : "▶";
    play.setAttribute("aria-label", playing ? "Pausa" : "Riproduci giorni");
  }

  function commit(next: number): void | Promise<void> {
    const changed = next !== day;
    day = next;
    paint();
    if (changed) opts.onInput(day);
    return opts.onChange(day);
  }

  function stop(): void {
    playToken++;
    playing = false;
    paintPlay();
  }

  async function startPlay(): Promise<void> {
    const token = ++playToken;
    playing = true;
    paint();
    for (const d of playSequence(day)) {
      day = d;
      paint();
      opts.onInput(d);
      if (d === LAST_DAY) {
        void Promise.resolve(opts.onChange(d)).catch(() => {});
        break; // done: no extra second with the pause icon
      }
      const render = Promise.resolve(opts.onChange(d)).catch(() => {});
      await Promise.all([render, new Promise((r) => setTimeout(r, STEP_MS))]);
      if (token !== playToken) return;
    }
    if (token === playToken) stop();
  }

  play.onclick = () => (playing ? stop() : void startPlay());
  // any manual use of the slider ends playback
  range.addEventListener("pointerdown", stop);
  range.addEventListener("keydown", stop);
  range.addEventListener("input", () => {
    const step = sliderStep(day, Number(range.value)); // read before stop() touches anything
    stop();
    if (!step.changed) return;
    day = step.day;
    paint();
    opts.onInput(day);
  });
  range.addEventListener("change", () => {
    day = sliderStep(day, Number(range.value)).day;
    paint();
    void opts.onChange(day);
  });

  paint();
  return {
    setLabels(next) {
      labels = next;
      paint();
    },
    setValue(next) {
      day = next;
      paint();
    },
    stop,
  };
}
