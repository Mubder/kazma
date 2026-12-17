---
id: model-prices
title: Model prices
sidebar_label: Model prices
description: How the model prices Kazma ships are read from the makers' pages and refreshed once a month
---

# Model prices

Kazma ships a price for the models it knows, so a new install can say what a
call cost. They live in one file,
`kazma-core/kazma_core/model_prices.json`, and reach users with the next
release or `kazma update`. Once a month someone reads the makers' pages again
and opens a pull request.

Your own price (Settings → Providers & Connectors → Models → Model details)
and the price a provider's own list states both win over this file. A model
the file does not name has **no** price: it is shown as unknown, never priced
as another model.

## The file

One model per line, sorted, in US dollars per million tokens:

| Field | What it says |
|---|---|
| `preset`, `model` | the provider preset (`kazma-core/kazma_core/providers.py`) and the exact id its API takes |
| `input_per_1m`, `output_per_1m`, `cached_input_per_1m` | the standard price; `null` is not known (cached input then bills at a tenth of the input price) |
| `vision`, `tools` | `true`, `false`, or `null` for not known |
| `read_on`, `source` | the day the price was read, and the page |
| `then` | the next price its maker announced, and its first day (`from`): from that day, in UTC, it is the price |
| `valid_until` | the last day of a price whose next one is not known. The price stays in use and Model details says it ended |
| `retired` | `true` once the maker has shut the model down. The line stays, so an old call keeps its price |
| `deprecated_on` | the day the maker stops serving the model, or stopped |
| `note` | what a reader must know of the price |

A file that breaks any rule is refused whole when Kazma starts: every list
price is then unknown, and the log says why.

The models Kazma uses outside chat are in the file too: OpenAI's image,
speech, transcription and embedding models. Their `note` says what their
tokens are (image or audio tokens), or the price per image, minute or
character when the maker does not price them per token; such a price is
`null` in the price fields.

## Once a month

1. **Read the pages.** For each preset, open the maker's or provider's own
   pricing page and write what it says into a reading (below). Take the
   standard tier, up to the first context limit; put higher tiers and
   discounts in `notes`. Where the page names the last day of a price, or the
   next one, write `valid_until` and `then`. Never copy a price from a list
   somebody else keeps.

2. **Ask where to look twice, and which default is about to stop:**

   ```bash
   python scripts/model_prices.py check
   ```

   It compares the makers' prices with OpenRouter's public list, with no key.
   A difference is a hint to read the maker's page again: OpenRouter's number
   can include another host's price or a markup.

   It also lists each preset's default model that stops being served within 90
   days, and says when OpenRouter no longer lists its own. Take the provider's
   next general model at a like price, one its page says can call tools, and
   change `default_model` in `kazma-core/kazma_core/providers.py`. A new user
   who adds a key starts with it. An install that already chose a model keeps
   it: Model details and the provider's page say it stopped.

3. **Merge the reading:**

   ```bash
   python scripts/model_prices.py import reading.json
   ```

   Several files can be given at once. Nothing is written while one row is
   refused, and every reason is printed. A row is refused for: a price not in
   US dollars, or outside 0 to 1000; a cached price above the input price; an
   output price below the input price with no note saying why, or more than 20
   times it; no source page, or one that is not https on the maker's or
   provider's own site; a reading older than the line it would replace; and a
   price more than five times higher or lower than ours. Read the page again
   for that last one, and if it holds, add
   `--allow-big-change openai:gpt-5`.

   The import never removes a model. One that a full reading did not name is
   listed: open the page, and if the maker has shut the model down, add
   `"retired": true` to its line by hand, with the day in `deprecated_on`.

4. **Open the pull request.** On a branch from `main`:

   ```bash
   git show origin/main:kazma-core/kazma_core/model_prices.json > old.json
   python scripts/model_prices.py diff old.json kazma-core/kazma_core/model_prices.json
   ```

   Paste what `diff` prints into the description: a reviewer reads it beside
   the changed lines and opens the pages of a few of them. Add a
   [changelog entry](https://github.com/KazmaAI/kazma/blob/main/CONTRIBUTING.md),
   and run:

   ```bash
   python scripts/wt_pytest.py tests/test_model_price_file.py tests/test_catalog_prices_are_sane.py tests/test_default_models_are_served.py
   ```

   The last one fails while a default model is shut down, missing from the
   file without a reason, or not known to call tools; while a product file
   offers a model its maker shut down, one that draws, speaks or transcribes
   among them; and from the last day of the image, speech or transcription
   model Kazma sends to OpenAI.

## A reading

```json
{
  "read_on": "2026-12-17",
  "models": [
    {"preset": "google", "model": "gemini-3.6-flash", "also": [],
     "input_per_1m": 0.75, "output_per_1m": 3.75, "cached_input_per_1m": 0.075,
     "currency": "USD", "vision": true, "tools": null,
     "status": "current", "deprecated_on": null,
     "source": "https://aistudio.google.com/docs/pricing",
     "valid_until": "2026-12-31",
     "then": {"from": "2027-01-01", "input_per_1m": 1.5, "output_per_1m": 7.5,
              "cached_input_per_1m": 0.15},
     "notes": "Cache storage is charged per hour on top."}
  ],
  "not_read": [{"preset": "azure", "why": "several prices per model"}]
}
```

- `also` lists other ids served at the same price. Each gets a line, except a
  dated id the plain name already answers for.
- `status` is `current`, `preview`, `legacy`, `deprecated` or `retired`.
- `source` may name several pages separated by ` ; `. The price's comes first.
- A provider in `not_read` was not read in full, so none of its models is
  called missing.
- `openrouter` and `agrees` may hold what OpenRouter listed, and whether it was
  the same. `agrees: false` is printed, and changes nothing.

Google has two presets with prices of their own: `google` is AI Studio, and
`vertex_key` is Agent Platform. A Google provider signed in with Application
Default Credentials calls Agent Platform, so it is priced by the `vertex_key`
lines.

A preset added to Kazma needs its sites in `SITES` in
`scripts/model_prices.py`.
