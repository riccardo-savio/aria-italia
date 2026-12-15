<div align="center">

# Aria Italia

**Che aria respireremo domani?**<br>
Previsioni a 5 giorni di PM10, PM2.5, NO₂ e O₃ per le stazioni di qualità dell'aria di tutta Italia, sul tuo computer.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![scikit-learn](https://img.shields.io/badge/scikit--learn-HGB-F7931E?logo=scikitlearn&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-FFF000?logo=duckdb&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-Vite-3178C6?logo=typescript&logoColor=white)

<img src="docs/img/app.png" alt="Aria Italia: a sinistra la mappa con le previsioni, a destra la scheda della stazione scelta" width="100%">

</div>

> 🇬🇧 *Local web app that forecasts daily PM10, PM2.5, NO₂ and O₃ for Italian air-quality stations, up to four days ahead, with uncertainty and the probability of exceeding legal limits. Built on open data from EEA and Open-Meteo.*

## Cosa ti dice

Scegli una città e un inquinante. La scheda risponde a quattro domande:

| | |
|---|---|
| **Domani si supera il limite?** | Valore previsto, probabilità di superamento e superamenti già contati quest'anno |
| **Quando migliora?** | Il primo giorno previsto sotto il limite |
| **È normale per la stagione?** | Confronto con lo stesso periodo degli anni passati, dal 2013 |
| **Cosa deve succedere?** | Le condizioni meteo che in passato hanno accompagnato il miglioramento, e se sono in arrivo |

<div align="center">
<img src="docs/img/giorni.gif" alt="La mappa scorre da ieri ai prossimi quattro giorni" width="60%">
<br><sub>PM10 a metà dicembre 2026: la Pianura Padana sopra il limite, poi il miglioramento. In grigio le zone senza dati recenti.</sub>
</div>

## Come funziona

```mermaid
flowchart LR
    EEA["EEA<br>misure dal 2013"] --> DB[("DuckDB<br>7,2 milioni di<br>valori giornalieri")]
    OM["Open-Meteo<br>meteo storico e previsto"] --> DB
    DB --> ML["60 modelli<br>gradient boosting<br>quantili 10 · 50 · 90"]
    ML --> API["FastAPI"]
    API --> UI["Mappa e schede<br>TypeScript + Leaflet"]
```

- **Un modello per ogni caso.** 4 inquinanti × 5 giorni × 3 quantili: ogni previsione ha la sua fascia di incertezza, da cui si ricava la probabilità di superare il limite.
- **Niente sguardi al futuro.** Il modello vede solo le misure disponibili al momento della previsione, la stagionalità degli anni precedenti, il calendario e il meteo.
- **Tutto in locale.** Nessun account e nessuna chiave API. L'app si apre subito con i dati salvati e scarica in background solo quelli mancanti.

## Quanto ci prende

Errore medio assoluto (µg/m³) sulla previsione per **domani**, backtest sul 2026:

| Inquinante | Domani = ultima misura | Random forest della tesi | **Aria Italia** | Errore rispetto all'ultima misura |
|---|:---:|:---:|:---:|:---:|
| PM10 | 8,3 | 7,1 | **6,4** | −23% |
| PM2.5 | 5,0 | 4,3 | **3,9** | −22% |
| NO₂ | 11,1 | 8,8 | **7,8** | −30% |
| O₃ | 12,8 | 11,4 | **10,3** | −20% |

<sub>PM10 e PM2.5: media giornaliera. NO₂: massimo orario. O₃: massimo della media su 8 ore. Il backtest usa il meteo osservato al posto di quello previsto, quindi con previsioni meteo reali l'errore sarà un po' più alto. Le fasce all'80% oggi contengono il valore reale nel 68-76% dei casi: sono ancora un po' strette.</sub>

## Provalo

Servono [uv](https://docs.astral.sh/uv/) e Node.js.

```bash
git clone https://github.com/riccardo-savio/aria-italia.git
cd aria-italia
uv sync
npm --prefix web install && npm --prefix web run build
uv run aria run
```

Il primo avvio scarica tutto lo storico: metti in conto 1-1,5 ore e circa 2,2 GB di disco. Dalle volte successive si aggiornano solo i giorni nuovi.

<details>
<summary><b>Comandi e dettagli utili</b></summary>

<br>

| Comando | Cosa fa |
|---|---|
| `uv run aria run` | Avvia l'app (`--port 8770` per cambiare porta, default 8765) |
| `uv run aria update` | Aggiorna i dati senza aprire l'app |
| `uv run aria train` | Riaddestra i modelli |
| `uv run aria backtest --year 2026` | Valuta i modelli su un anno e scrive `var/reports/backtest-2026.md` |

- `update`, `train` e `backtest` richiedono che l'app sia chiusa, perché usano lo stesso database.
- La quota gratuita di Open-Meteo permette di scaricare circa un anno di storico meteo per avvio. Il messaggio "Quota meteo giornaliera esaurita, riprendo al prossimo avvio" è normale.
- Il primo modello si addestra da solo appena c'è abbastanza meteo, di norma al primo avvio. Quando arriva altro storico conviene rilanciare `aria train`.
- Test: `uv run pytest` e `npm --prefix web test`.

</details>

## Da tesi a app

Il progetto nasce nel 2024 come tesi di laurea triennale su tre stazioni di Milano. Nel 2026 l'ho riscritto da zero: da tre stazioni a tutta Italia, dall'analisi dei dati storici alle previsioni dei giorni futuri, dai grafici statici a un'app. Il codice originale è in [`legacy/`](legacy/).

## Dati

[European Environment Agency](https://www.eea.europa.eu/) per le misure, [Open-Meteo](https://open-meteo.com/) per il meteo e le previsioni Copernicus CAMS mostrate come confronto, [openpolis](https://github.com/openpolis/geojson-italy) per i confini, Esri per la mappa di base.

I dati recenti dell'EEA non sono ancora validati e le previsioni sono stime: per decisioni sulla salute fai riferimento alla tua ARPA.
