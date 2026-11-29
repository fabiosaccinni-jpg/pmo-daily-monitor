# PMO Daily Monitor

Monitor automatico indicativo per i futures energetici (Brent BZ, WTI CL, gas naturale NG) e agricoli (mais ZC, grano ZW, soia ZS).

- Il report non contiene posizioni o dati del conto Plus500.
- I prezzi front-month Yahoo Finance possono differire dagli storici roll-adjusted e dai CFD Plus500.
- **Non esegue ordini e non costituisce un segnale di trading verificato senza confronto Plus500.**
- La candela Daily deve essere completa e il feed verificato prima di interpretare i segnali.

Il workflow GitHub Actions aggiornerà `docs/pmo_daily.json` e `docs/index.html` se riesce a recuperare i dati.
