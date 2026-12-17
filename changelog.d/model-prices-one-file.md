## Model prices you can trust, each with its date (2026-12-17)

**Web UI** · Model details says the day each of Kazma's own prices was read from the maker's page, and a price whose maker announced a change becomes the new one on its day.

Kazma's list prices now live in one file that is read again every month and comes with each release. Your own price and your provider's list still win, and a model Kazma has no price for is shown as unknown, never priced as a similar one.

<details>
<summary>For developers</summary>

The prices typed into two modules moved to `kazma-core/kazma_core/model_prices.json`, one model per line with its source page. `scripts/model_prices.py` merges a new reading and refuses a price that cannot be right, compares ours with OpenRouter's public list, and says in words what changed. A host's variant of a model, such as a `-turbo` one, no longer takes the plain model's price.

</details>
