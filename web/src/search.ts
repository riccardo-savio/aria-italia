import { search, type SearchHit } from "./api";

export type Searcher = { type(q: string): void };

/** Debounced, race-safe search driver; an empty query clears results without a request. */
export function createSearcher(
  fetcher: (q: string) => Promise<SearchHit[]>,
  onResults: (hits: SearchHit[]) => void,
  delay = 200,
): Searcher {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let seq = 0;
  return {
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
export function initSearch(input: HTMLInputElement, onPick: (hit: SearchHit) => void): void {
  const box = document.createElement("ul");
  box.className = "suggestions";
  box.setAttribute("role", "listbox");
  box.hidden = true;
  input.parentElement!.appendChild(box);
  let hits: SearchHit[] = [];
  let active = -1;

  const close = () => {
    box.hidden = true;
    active = -1;
  };
  const highlight = () =>
    [...box.children].forEach((li, i) => li.classList.toggle("on", i === active));
  const pick = (hit: SearchHit) => {
    input.value = hit.label;
    close();
    onPick(hit);
  };
  const show = (found: SearchHit[]) => {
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

  const searcher = createSearcher(search, show);
  input.addEventListener("input", () => searcher.type(input.value));
  input.addEventListener("keydown", (e) => {
    if (box.hidden || hits.length === 0) {
      if (e.key === "Escape") close();
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      active = (active + step + hits.length) % hits.length;
      highlight();
    } else if (e.key === "Enter") {
      e.preventDefault();
      pick(hits[active >= 0 ? active : 0]);
    } else if (e.key === "Escape") {
      close();
    }
  });
  document.addEventListener("mousedown", (e) => {
    if (!input.parentElement!.contains(e.target as Node)) close();
  });
}
