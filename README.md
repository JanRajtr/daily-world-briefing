# Denní přehled trhů a zdravého života

Plně automatizovaný český přehled. GitHub Actions počítá transparentní skóre stability trhu z veřejných ekonomických ukazatelů, sbírá důvěryhodné veřejné ekonomické zdroje a přidává místní počasí, jídelníček a tip pro zdravé stárnutí. Groq slouží především k věrnému překladu a zkrácení dodaného zdrojového obsahu, nikoli k vymýšlení faktů.

Jeden společný generátor nyní vytváří dva profily definované v `config/profiles.json`: `cs-buddhist` v češtině s ověřeným buddhistickým učením a `id-islamic` v Bahasa Indonesia s ověřeným islámským učením. Česká verze zůstává na `/index.html`, indonéská je na `/id/index.html` a obě stránky na sebe odkazují. Jazyk ani tradice nemají vlastní kopii generátoru; všem třem krokům se předává pouze `--profile`.

Islámská položka smí projít pouze s přímým odkazem na Korán (oficiální překlad Kementerian Agama RI nebo Quran.com) či ověřitelný hadís v Sunnah.com. Prompt vyžaduje súru a verš nebo sbírku a číslo hadísu. Neověřená položka se vynechá a žádný náhradní náboženský text není uložen v repozitáři.

Praktická ranní část může dále obsahovat český svátek a státní svátek, kurzovní lístek ČNB, kvalitu ovzduší a významný pyl, UV či jiné mimořádné počasí, události relevantní pro portfolio, zdrojové vysvětlení neobvyklých tržních pohybů, českou kulturní nebo historickou stopu dne a při ověřeném termínu do sedmi dnů také náhled výsledků ASML nebo Novartis. Každá síťová část se při nedostupnosti jednoduše vynechá.

Před zprávami může být dnešní nejnižší nalezená cena business-class zpáteční letenky Praha–Jakarta pro léto 2027. SerpApi porovná v Google Flights deset týdenních termínů odletu od 1. června do 1. srpna, vždy s návratem přesně po 30 dnech (takže oba lety spadají do června až srpna) a s nejvýše jedním přestupem. Report ukáže pouze skutečný výsledek API v CZK, aerolinku, termíny a odkaz; při chybě nebo chybějícím klíči sekci vynechá. Jde o nejnižší cenu mezi transparentně uvedenými vzorkovanými termíny, nikoli garanci pro každý jednotlivý den léta.

Citát, buddhistické učení, recepty a tip pro zdravé stárnutí se každý den vyhledávají na webu pomocí Groq Compound. Každá zobrazená položka musí mít autora či vydavatele, kontext a přímý odkaz na zdroj. Nedohledaná nebo neplatná část se přeskočí; repozitář neobsahuje žádnou obsahovou rotaci ani náhradní hodnoty.

Je-li při daném spuštění nalezen ověřitelný historický citát a skutečná myšlenka buddhistického učitele či badatele, vydání jimi začíná. Bez výsledku se tato část nezobrazí.

Rešerše citátu a buddhistického učení běží odděleně od ostatního denního obsahu na `groq/compound-mini`, který provede nejvýše jeden webový nástrojový krok; rozsáhlejší doplňky zůstávají na `groq/compound`.

> **Aktualizace 2026-12:** Groq ukončil modely Compound (`groq/compound`, `groq/compound-mini`) 21. 9. 2026 bez náhrady a Mistral na `/v1/chat/completions` nástroj `web_search` nepodporuje. Webová rešerše proto běží vrstveně: (1) primárně nativní vyhledávání Mistral přes Conversations API (`POST /v1/conversations` s nástrojem `web_search`, placené plány — ověřeno funkčním klíčem), model hledá sám ve svém kontextu; (2) při selhání záložní cesta přes SerpApi (`SERPAPI_API_KEY`), kdy skript sám provede vyhledávání a model smí skládat obsah POUZE z předaných výsledků — citované URL se kontrolují proti skutečně předaným odkazům, takže vymyšlené zdroje se zahodí; (3) při selhání obou se sekce vynechá a důvod se zapíše do `report.json`. Shrnutí zpráv nadále běží primárně na Groq `llama-3.3-70b-versatile` a při selhání automaticky přepne na Mistral (`MISTRAL_NEWS_MODEL`, výchozí `mistral-medium-latest`). Popsané chování Groq limitů platí pro Groq cestu. Oba požadavky používají jen `web_search`, aby načítání celých webů nepřeplnilo interní kontext. Krátká reflexe má limit 1 000 výstupních tokenů a obsáhlejší doplňky 3 200, takže požadavky zbytečně nerezervují výchozí maximum modelu. Po úspěšné reflexi klient před doplňky čeká nejméně 65 sekund, nebo déle podle serverové hlavičky `x-ratelimit-reset-tokens`; skutečný limit, zbývající tokeny a reset ukládá do metadat. Přechodné minutové chyby se až dvakrát zopakují. U denního limitu TPD se provede jediný odložený pokus po pěti minutách pouze tehdy, když server odhaduje dostupnou kapacitu do pěti minut; delší TPD reset ani druhé selhání se neopakuje, protože i neúspěšná Compound orchestrace může spotřebu dále zvýšit. Typ limitu a serverem uvedený reset se uloží do metadat a chybějící obsah se nevymýšlí. Chyby požadavku jako HTTP 413 se také neopakují. Po minutovém HTTP 429 klient vyčká nejméně 65 sekund jako konzervativní minimum; delší serverový `Retry-After`, text chyby nebo hlavička `x-ratelimit-reset-tokens` má přednost. Ani tato prodleva nemůže garantovat volnou kapacitu, pokud stejný organizační limit mezitím spotřebovává jiný proces. U ostatních přechodných chyb klient použije exponenciální prodlevu. Stav, model, počet pokusů, tokenový limit a bezpečný důvod případného vynechání se ukládají do `site/report.json`; chyby Groq jsou současně viditelné v logu GitHub Actions.

## What it produces

- `https://YOUR-USER.github.io/YOUR-REPO/index.html` — the current report, replaced on every run
- `https://YOUR-USER.github.io/YOUR-REPO/id/index.html` — stejný přehled v Bahasa Indonesia s islámskou duchovní částí
- `.../report.json` — metadata for the current report, including `market.stability_score`
- a composite 0–100 market-stability score, calculated as 100 minus the weighted risk score based on VIX, S&P 500 drawdown and realized volatility, high-yield spreads, financial conditions, the 10Y–2Y curve, unemployment momentum, CPI inflation and a Brent oil shock; higher values mean more stable conditions
- an event-driven ASML or Novartis earnings preview when an official investor-relations source confirms a date within seven days, with sourced consensus, guidance, key metrics, quarterly history, options-implied move and analytical scenarios when available
- page breaks before major sections for cleaner pagination in Kobo and other EPUB-style readers

The HTML uses a single semantic `<article>`, real headings and lists, no JavaScript, no external fonts and no images. This gives Instapaper a clean article to parse and keeps the Kobo version light. The market section publishes only the overall stability number, without individual indicator values or a position watchlist.

## Earnings preview

`scripts/earnings_preview.py` covers the existing ASML and Novartis research universe. Once per profile and run, Mistral Conversations API receives a bounded web-research request with a 3,000-output-token limit. The section is omitted when `MISTRAL_API_KEY` is unavailable, the request fails, or no event passes validation; none of these cases blocks the rest of the briefing.

A preview is published only when all of these checks pass:

- the ticker belongs to the configured company universe and the earnings date is within the inclusive seven-day window starting on the report date;
- the date has a direct HTTPS source on the company's official investor-relations domain (`asml.com` or `novartis.com`);
- consensus Revenue or EPS includes its forecast period and a direct source, and at least one additional sourced section is present;
- every rendered guidance, metric, history, options and scenario item has a direct source;
- scenario text contains no explicit buy/sell/wait recommendation or price-target language. Scenarios are labelled as analysis, not forecasts or investment recommendations.

Validated values are stored in `earnings_previews` in `report.json`; request status, model, attempt count and omission reason are stored in `earnings`. Offline merges can supply `--earnings-fixture <file>` with an `earnings_previews` array. Company aliases, official domains, the window and output-token limit are constants at the top of `scripts/earnings_preview.py`.

## Exact deployment steps

1. Create a new **public** GitHub repository. On GitHub Free, Pages is available for public repositories.
2. Upload the *contents* of this bundle to the repository root (so `.github/workflows/daily-briefing.yml` is at that exact path) and commit to the default branch.
3. Open **Settings → Pages**. Under **Build and deployment → Source**, choose **GitHub Actions**.
4. Open **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `GROQ_API_KEY` — klíč Groq používaný pro zdrojově podložené české shrnutí ekonomických zpráv a webovou rešerši s překladem citátů, učení, receptů a zdravotního tipu.
   - `SERPAPI_API_KEY` — klíč SerpApi pro aktuální porovnání business-class letenek v Google Flights a pro webové vyhledávání denního obsahu (citát, učení, recepty, tip pro zdravé stárnutí, trhy, kulturní poznámka); vyhledávání proběhne předem a model smí citovat jen skutečně nalezené URL. Bez něj se letenková sekce i webová rešerše bezpečně vynechají.
   - `FRED_API_KEY` — klíč k oficiálnímu FRED API (<https://api.stlouisfed.org>) pro stažení rizikových ukazatelů; zdarma po registraci na <https://fredaccount.stlouisfed.org/apikey>. Bez klíče skript použije záložní veřejný CSV endpoint (`fred.stlouisfed.org/graph/fredgraph.csv`), který FRED nově chrání proti botům a občas vrací HTTP 403 — pak může sestavení odmítnout publikovat pro nedostatek dat.
   - `MISTRAL_API_KEY` — klíč k Mistral API (<https://console.mistral.ai>; placená služba, sledujte spotřebu v console). Model `mistral-medium-latest` provádí nativní webové vyhledávání přes Conversations API a skládá denní webový obsah; při selhání se použije záložní SerpApi cesta. Také záložní poskytovatel pro shrnutí zpráv, když selže Groq. Bez klíče použije webová rešerše SerpApi + Groq (`GROQ_WEB_MODEL`, výchozí `llama-3.3-70b-versatile`).
   - `INSTAPAPER_USERNAME` — the Instapaper email address or username.
   - `INSTAPAPER_PASSWORD` — the account password. If the account has no password, save an empty value if GitHub permits it; otherwise use any placeholder value, which the Simple API documentation says is accepted for passwordless accounts.
   - Optional second account: `INSTAPAPER_USERNAME_SECONDARY` and `INSTAPAPER_PASSWORD_SECONDARY`. Tento účet dostává výhradně indonéský report `/id/index.html`; primární účet nadále dostává pouze český `/index.html`. Když sekundární účet není nastaven, indonéská verze se publikuje na Pages, ale do Instapaperu se neposílá.
   - `INSTAPAPER_ACCESS_TOKEN` — osobní přístupový token pro Instapaper API v2, který používá pouze úklidový sweep (viz níže); doručování samotné běží dál přes Simple API. Vygenerujte ho na <https://www.instapaper.com/developers/applications> (vyberte nebo vytvořte aplikaci → „Generate access token“; token se zobrazí jen jednou). Bez něj se sweep krok přeskočí.
   - Volitelně `INSTAPAPER_ACCESS_TOKEN_SECONDARY` — totéž pro sekundární účet; když je nastaven, sweep uklidí i indonéské edice v něm.
5. Open **Actions → Daily World Briefing → Run workflow**. Leave the date blank and `Send the published URL to Instapaper` off for the first test.
6. When the run is green, open the deployment URL shown in the `deploy` job and verify the article.
7. Run it once more with `Send the published URL to Instapaper` enabled. Confirm that the article appears in Instapaper and then sync the Instapaper integration on Kobo. To preview the cleanup before it ever deletes anything, also enable `Preview the Instapaper sweep (dry-run)` on a manual run — the step log lists exactly which old editions would be deleted and which are kept (liked, too recent, custom folder).

The scheduled run is every day at **06:15 UTC** (07:15 in Prague winter time, 08:15 in summer time). Edit the cron line in `.github/workflows/daily-briefing.yml` if you prefer another time. GitHub schedules are UTC and may start a little late during periods of high load.

## How the workflow behaves

1. Determines today's date in `Europe/Prague` (or validates the manual date).
2. Downloads observations from the official FRED API (`api.stlouisfed.org`) using the `FRED_API_KEY` secret; without the key it falls back to the public graph CSV endpoint, whose bot protection may answer HTTP 403.
3. Retries transient downloads. A partial report is allowed only while at least 50% of the configured weight remains; the article shows a generic incomplete-data warning without listing individual indicators.
4. Replaces `index.html` and its tiny JSON metadata record with the current report.
5. Commits the generated `site/` files back to the repository using GitHub's built-in token.
6. Deploys only `site/` through the official GitHub Pages actions.
7. Waits until the dated page is reachable, then calls `https://www.instapaper.com/api/add` over HTTPS using HTTP Basic Auth. HTTP 201 is required.
8. Sweeps the Instapaper accounts through API v2 (`scripts/instapaper_sweep.py`, bearer token): permanently deletes editions saved more than 48 hours ago, but only bookmarks whose URL starts with this project's Pages site **and** whose title starts with this project's edition titles — never liked (starred) ones, never ones filed into a custom folder. Every other bookmark, including everything you added yourself, is left untouched. The step aborts without deleting anything if more than 100 candidates appear, and runs with `continue-on-error` so a sweep problem never fails an otherwise successful run. Manual runs can preview it with the `sweep_dry_run` input (lists what would be deleted, deletes nothing).

Scheduled runs send the Czech root report to the primary Instapaper account and, when configured, the separate Bahasa Indonesia report to the secondary account. Manual runs do the same only when the workflow input is enabled. Instapaper receives a run-specific query parameter so a manual rerun fetches the newly generated page instead of reusing a cached copy.

## Methodology

Each indicator is converted internally to a risk score from 0 to 100 by linear interpolation between five fixed thresholds. The composite risk score is the weighted average across available indicators, and the published market-stability score is `100 − composite risk score`:

| Indicator | Weight | Direction interpreted as risk |
|---|---:|---|
| VIX | 18% | higher |
| US high-yield option-adjusted spread | 18% | wider |
| S&P 500 trailing-252-session drawdown | 14% | deeper |
| S&P 500 30-session realized volatility | 10% | higher |
| Chicago Fed National Financial Conditions Index | 10% | tighter / higher |
| US 10Y–2Y yield curve | 8% | more inverted |
| US unemployment, three-observation change | 8% | rising |
| US CPI, year over year | 8% | higher |
| Brent oil, absolute 20-observation move | 6% | larger shock |

Thresholds are intentionally explicit in `scripts/generate_report.py`; edit them there to match your own framework. Only the resulting stability number is published; individual indicator values, risk drivers and position details are omitted from the report.

This is monitoring, not a forecast, trading system or investment recommendation. FRED republishes several series from third parties; the underlying series and source labels remain explicit in `scripts/generate_report.py`. Daily series can contain holidays and delayed observations, while weekly/monthly indicators naturally carry older as-of dates.

## Local test

The generator needs only Python 3.11+ and the standard library.

```bash
python tests/make_fixture.py
python scripts/generate_report.py --date 2025-02-03 --output work/test-site --fixture work/fixture.json
python -m http.server 8000 --directory work/test-site
```

Then open `http://localhost:8000/index.html`.

For a live-data test, omit `--fixture`. Set the `FRED_API_KEY` environment variable (or create a gitignored `.fred-api-key` file in the repository root) to use the official FRED API; without a key the script falls back to the public graph CSV endpoint at `fred.stlouisfed.org`, which bot protection may block.

## Troubleshooting

- **Pages deployment fails:** confirm Settings → Pages → Source is set to GitHub Actions and that Actions are allowed for the repository.
- **Commit/push is rejected:** in Settings → Actions → General, ensure workflow permissions allow read/write. The workflow also requests `contents: write` explicitly. Organization policy can override this.
- **Instapaper returns 403:** recreate both secrets and make sure the username is the Instapaper username, not necessarily an email address.
- **Instapaper returns 400:** the URL may be missing or the API rate limit may have been reached. Inspect the job log; credentials are never printed.
- **FRED returns 403 / too few indicators available:** the keyless graph CSV endpoint is behind bot protection. Create a free key at <https://fredaccount.stlouisfed.org/apikey> and save it as the `FRED_API_KEY` secret so the workflow uses the official API.
- **Mistral returns 401/403:** the `MISTRAL_API_KEY` secret is missing, invalid or revoked; create a new key at <https://console.mistral.ai> and update the secret. Web-researched sections are omitted until a working key is set (the legacy Groq Compound path no longer exists).
- **Sweep step returns HTTP 401/403:** the `INSTAPAPER_ACCESS_TOKEN` secret is missing, invalid or revoked. Generate a new token at <https://www.instapaper.com/developers/applications> and update the secret.
- **Report generation refuses to publish:** more than half of the risk-model weight was unavailable. Re-run later rather than publishing an overly incomplete score.
- **Schedule did not run:** scheduled workflows run only from the default branch and GitHub may disable schedules after 60 days without repository activity in a public repository. A manual run reactivates the workflow.

## Data and platform documentation

- FRED series pages and downloads: <https://fred.stlouisfed.org/>
- FRED API (official, key required): <https://fred.stlouisfed.org/docs/api/fred/>
- GitHub Pages custom workflows: <https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages>
- Instapaper Simple API (delivery): <https://www.instapaper.com/api/simple>
- Instapaper API v2 (sweep): <https://www.instapaper.com/developers>
- Mistral API (web research + news fallback): <https://docs.mistral.ai>
- SerpApi Google Flights API: <https://serpapi.com/google-flights-api>

No secrets are embedded in the generated site, repository or Pages artifact.
