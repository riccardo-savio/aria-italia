# Aria Italia

App locale che prevede PM10, PM2.5, NO2 e O3 per tutte le stazioni di qualità dell'aria italiane, da oggi a quattro giorni. Si avvia sul proprio computer, mostra subito i dati già salvati e aggiorna i dati in background.

## Setup

```
uv sync
npm --prefix web install && npm --prefix web run build
uv run aria run
```

Altri comandi: `uv run aria update`, `uv run aria train`, `uv run aria backtest --year 2025`.

## Primo avvio

Il primo avvio scarica lo storico: può richiedere tempo, e il meteo storico si completa in più giorni per i limiti gratuiti di Open-Meteo. Quando c'è abbastanza storico meteo (almeno 180 giorni per l'80% delle celle) il primo modello viene addestrato automaticamente.
