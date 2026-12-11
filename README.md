# Continente Pokémon alerts

Check Continente for new Pokémon Cartas TCG products and confirmed restocks, then send
phone push notifications through ntfy.

```mermaid
flowchart TD
    A[GitHub scheduled check] --> B[Read Continente search pages]
    B --> C[Match Pokemon + Cartas + TCG in product names]
    C --> D[Compare saved product IDs and stock]
    D --> E{New listing or restock?}
    E -->|New listing| G[Save pending alert]
    E -->|Possible restock| F[Confirm stock on product page]
    F -->|Confirmed| G
    G --> H[Send ntfy phone notification]
    H --> I[Save delivered status on state branch]
```

The schedule requests a check every five minutes. GitHub may delay or skip
scheduled runs, so the interval is not guaranteed. Standard GitHub-hosted
runners are free for public repositories; this workflow skips private repos.

Set the repository Actions secret `NTFY_TOPIC` to the destination topic.
Keep notification settings out of source files. The `monitor-state` branch
stores public product history and the durable alert queue between runs.

Matching requires the separate words “Pokémon”, “Cartas” and “TCG” in the title,
ignoring case, accents and punctuation. Figures, LEGO, plush toys, puzzles and
video games without that wording are excluded. For example, “Pokémon - Cartas
TCG Mega Evolution Perfect Order Blister” matches. New
listings include their stock status. Restocks require a known unavailable
product to become available and confirmation from its product page. The
original Delta Reign booster is also checked directly every run. Store and
delivery-address availability can differ from the anonymous storefront.

The previous broader product history and pending alerts are automatically
filtered to this scope. Existing TCG history is preserved, so narrowing the
filter does not treat all existing card products as newly listed.

Run the checks locally with Python 3.12:

```sh
python -m unittest discover -s tests -v
```

See [README.txt](README.txt) for setup, state persistence and operating details.

## Other shops (Centroxogo, El Corte Inglés, Wook, Auchan, Toys"R"Us)

Each run also checks these shops and sends their alerts to the same ntfy topic:

- **Centroxogo:** the Pokémon category page (`/brinquedos-personagem/pokemon.html`), every run. Its robots.txt disallows search pages, so search is not used. Sold-out items show "Esgotado".
- **El Corte Inglés:** three focused searches ("cartas pokemon", "trading card game pokemon", "pokemon tcg") on `/search-nwx/`, 5 seconds apart, at most every 10 minutes. A full 14-page "pokemon" scan got the watcher temporarily blocked. Only items sold by El Corte Inglés itself count. Sold-out items drop out of the results, so an in-stock item that disappears from a full scan is recorded as out of stock, and its return is a restock. Pre-orders count as available.
- **Wook:** search results for "pokemon tcg" (`/pesquisa?keyword=`), every run. Items say "DISPONÍVEL" or "ESGOTADO OU NÃO DISPONÍVEL"; books are skipped. The search is one page, so an item dropping off it is not treated as sold out.
- **Auchan:** the collectible cards category (`/cartas-e-cromos-colecionaveis/`), every run. Its robots.txt disallows search pages, so search is not used.
- **Toys"R"Us:** the Pokémon category (`/Pokemon/c/Pokemon`, about 5 pages), at most every 10 minutes. Its robots.txt disallows search pages. Toys"R"Us Portugal refuses visitors outside its region (HTTP 451) and GitHub's runners are in the US, so pages are fetched through the small European fetcher in `relay/` (a Vercel function pinned to Paris, which only fetches www.toysrus.pt pages for holders of `RELAY_TOKEN`). It needs the `TOYSRUS_RELAY_URL` and `RELAY_TOKEN` repository secrets.
- **Matching:** "Pokémon" plus a card word (TCG, cartas, saqueta, booster, blister, deck, tin, Elite Trainer, Trading Card). Continente keeps its own rule.
- **First scan** of a shop is a silent baseline, so existing items do not alert.
- **Failures:** a failing shop never stops the run or Continente's alerts. It backs off (twice the wait after each failure, up to 6 hours) and resumes normally once the shop answers again. After 6 failures in a row you get one "needs attention" notice.
- Turn shops off with `"shops": []` (or a subset such as `["cx"]`) in the config.

## In-stock alerts only

Alerts are only sent for products you can buy right now:

- **New listing in stock:** "new Pokemon TCG product in stock".
- **New listing out of stock:** recorded silently. The first time it becomes available you get "now in stock".
- **Restock:** a product that was in stock before, sold out and came back: "back in stock".

## Pokémon Center UK queue alert

Each run also reads the public "Live right now" line on [Galar Alerts](https://galaralerts.com/pokemon-drops-today-uk), a free fan-run alert service whose robots.txt allows all crawlers. When it changes from "No queue is live right now", you get one urgent ntfy alert, "Pokemon Center UK queue is LIVE!", that opens https://www.pokemoncenter.com/en-gb. You get one alert per queue; a failed alert is retried on the next run.

- The watcher never contacts Pokémon Center, which blocks bots.
- Galar Alerts refreshes its page every few minutes, so expect the alert within about 5 to 10 minutes of a queue opening.
- Turn it off with `"pc_queue": false` in the config.
