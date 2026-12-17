## A new provider starts with a model that answers (2026-12-17)

**Web UI** · Adding a key for OpenAI, DeepSeek, Groq and twelve other providers now starts you on a model the provider serves today. Several of the old ones had been shut down.

OpenAI's is `gpt-6.1-terra`, Google's `gemini-3.8-flash`, DeepSeek's `deepseek-flash` and Groq's `openai/gpt-oss-120b`. The model you already use is yours and stays. If its provider has stopped serving it, or has named the day it will, Model details says so, and the provider's page names the models to replace.

A picture sent to DeepSeek's V4.1 Flash, which sees images, is no longer held back because of the model's name.

<details>
<summary>For developers</summary>

A preset's default must be in Kazma's price list, still served and able to call tools, or be declared with a reason (`tests/test_default_models_are_served.py`). `python scripts/model_prices.py check` lists the defaults that stop within 90 days. A Google provider that signs in with Google Cloud credentials in one region keeps a model that region serves.

</details>
