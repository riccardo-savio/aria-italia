import { search, type Pollutant, type SearchHit } from "./api";

export type Searcher = { type(q: string): void; cancel(): void };

/** Next highlighted index: from -1, down goes to 0 and up to the last item; wraps around. */
export function nextIndex(active: number, step: 1 | -1, n: number): number {
  if (n === 0) return -1;
  if (active < 0) return step === 1 ? 0 : n - 1;
  return (active + step + n) % n;
}

/** Debounced, race-safe search driver; an empty query clears results without a request. */
export function createSearcher(
  fetcher: (q: string) => Promise<SearchHit[]>,
  onResults: (hits: SearchHit[]) => void,
  delay = 200,
): Searcher {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let seq = 0;
  return {
    cancel() {
      clearTimeout(timer);
      seq++;
    },
    type(q: string) {
      clearTimeout(timer);
      const mine = ++seq;
      const query = q.trim();
      if (!query) {
        onResults([]);
        return;
      }
      timer = setTimeout(async () => {
        try {
          const hits = await fetcher(query);
          if (mine === seq) onResults(hits);
        } catch {
          if (mine === seq) onResults([]);
        }
      }, delay);
    },
  };
}

/** Attach the dropdown to the search input. Keyboard: up/down/Enter/Escape; click outside closes. */
export function initSearch(
  input: HTMLInputElement,
  onPick: (hit: SearchHit) => void,
  pollutant: () => Pollutant,
): void {
  const box = document.createElement("ul");
  box.className = "suggestions";
  box.setAttribute("role", "listbox");
  box.hidden = true;
  input.parentElement!.appendChild(box);
  let hits: SearchHit[] = [];
  let active = -1;

  let pendingEnter = false;
  const close = () => {
    box.hidden = true;
    active = -1;
  };
  const highlight = () =>
    [...box.children].forEach((li, i) => li.classList.toggle("on", i === active));
  const pick = (hit: SearchHit) => {
    searcher.cancel();
    pendingEnter = false;
    hits = [];
    active = -1;
    input.value = hit.label;
    close();
    onPick(hit);
  };
  const show = (found: SearchHit[]) => {
    if (pendingEnter && found.length > 0) return pick(found[0]);
    pendingEnter = false;
    hits = found;
    active = -1;
    box.replaceChildren();
    if (input.value.trim() === "") return close();
    if (found.length === 0) {
      const li = document.createElement("li");
      li.className = "none";
      li.textContent = "Nessun risultato";
      box.append(li);
    }
    found.forEach((hit) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      li.textContent = hit.label;
      const tag = document.createElement("span");
      tag.textContent = hit.kind === "provincia" ? "provincia" : "comune";
      li.append(tag);
      li.onmousedown = (e) => {
        e.preventDefault();
        pick(hit);
      };
      box.append(li);
    });
    box.hidden = false;
  };

  const searcher = createSearcher((q) => search(q, pollutant()), show);
  input.addEventListener("input", () => {
    hits = [];
    pendingEnter = false;
    close(); // results on screen belong to the previous query
    searcher.type(input.value);
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      searcher.cancel();
      pendingEnter = false;
      hits = [];
      active = -1;
      close();
      return;
    }
    if (box.hidden || hits.length === 0) {
      // Enter while results are stale: pick the first result once it arrives
      if (e.key === "Enter" && input.value.trim() !== "") {
        e.preventDefault();
        pendingEnter = true;
      }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step: 1 | -1 = e.key === "ArrowDown" ? 1 : -1;
      active = nextIndex(active, step, hits.length);
      highlight();
    } else if (e.key === "Enter") {
      e.preventDefault();
      pick(hits[active >= 0 ? active : 0]);
    }
  });
  document.addEventListener("mousedown", (e) => {
    if (input.parentElement!.contains(e.target as Node)) return;
    hits = [];
    active = -1;
    close();
  });
}
