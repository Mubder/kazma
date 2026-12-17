## Current prices for hundreds of models, each with its date (2026-12-17)

**Web UI** · Kazma knows the price of more than 480 models at 25 providers, and Model details says the day each price was read from the provider's own page.

A call that showed its cost as unknown because Kazma had no price for the model now shows what it cost, and a daily dollar limit counts it. Your own price and your provider's list still win, and a model Kazma has no price for is shown as unknown, never priced as a similar one. When a maker announces a new price with its day, such as Gemini 3.6 and 3.8 Flash on 1 January 2027, Kazma charges the new price from that day without an update. The prices are read again every month and come with each release.

A Google provider that signs in with Google Cloud credentials is now priced by Agent Platform's list, not by AI Studio's.

<details>
<summary>For developers</summary>

The prices typed into two modules moved to `kazma-core/kazma_core/model_prices.json`, one model per line with its source page. `scripts/model_prices.py` merges a new reading and refuses a price that cannot be right, compares ours with OpenRouter's public list, and says in words what changed. A host's variant of a model, such as a `-turbo` one, no longer takes the plain model's price.

</details>
