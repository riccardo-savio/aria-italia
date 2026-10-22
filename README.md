# Aria Italia

App locale che prevede PM10, PM2.5, NO2 e O3 per tutte le stazioni di qualità dell'aria italiane, da oggi a quattro giorni. Si avvia sul proprio computer, mostra subito i dati già salvati e aggiorna i dati in background.

## Setup

```
uv sync
npm --prefix web install && npm --prefix web run build
uv run aria run
```

Altri comandi: `uv run aria update`, `uv run aria train`, `uv run aria backtest --year 2025`.

`aria update`, `aria train` e `aria backtest` non partono mentre l'app (`aria run`) è aperta, perché il database è in uso: chiudi prima l'app.

## Prima esecuzione

- Il primo `uv run aria update` su un `var/` vuoto richiede circa 1-1,5 ore (stima: la prima prova è stata interrotta più volte per correggere bug). Scarica anagrafica stazioni, storico EEA E1a 2013-2025 ed E2a 2026 per PM10, PM2.5, NO2 e O3, e il meteo. `var/` occupa circa 2,2 GB.
- Risultato: 1321 stazioni (1016 attive) e circa 7,2 milioni di valori giornalieri dal 2013 a ieri.
- Storico meteo: la quota gratuita di Open-Meteo (circa 10 000 chiamate al giorno) fa aggiungere circa un anno di storico a ogni avvio, partendo dal più recente. Il messaggio "Quota meteo giornaliera esaurita, riprendo al prossimo avvio" è normale.
- Il primo modello si addestra da solo quando almeno l'80% delle celle ha almeno 180 giorni di meteo (di norma già al primo avvio). Dopo che è arrivato altro storico meteo, riaddestra a mano con `uv run aria train`.
- Porta: di default 8765; se è occupata usa `uv run aria run --port 8770`.
- `uv run aria backtest --year 2026` scrive `var/reports/backtest-2026.md`.
- Sicurezza: un vecchio app token Socrata è rimasto nella cronologia git pubblica (file `.pyc` in `legacy/`, ora rimossi): revocalo dal profilo Socrata.
- Nota: il backtest usa il meteo osservato del giorno previsto, quindi è un limite superiore rispetto alle previsioni reali.
