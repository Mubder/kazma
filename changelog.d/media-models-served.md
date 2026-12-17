## Image and voice models that still answer (2026-12-17)

**Web UI** · Pictures made with your OpenAI key work again. OpenAI shut DALL-E 3 down in May, and every picture asked of OpenAI since then failed. Kazma now asks for GPT-Image-2.6 Flare at medium quality, about $0.04 a picture. A picture is square, wide (1536x1024) or tall (1024x1536), and the answer says which size was made. When OpenAI refuses a prompt for safety, the answer says so, so you can change the prompt instead of asking again.

Stability AI closed its image service on 10 December 2026. Kazma no longer picks Stability for a picture, and asking for it by name says the service has closed instead of failing. The image service an install sets in `KAZMA_IMAGE_PROVIDER` is now used whenever a picture is asked for without naming one; it was read only in rare cases before.

Voice messages transcribed by OpenAI now use `gpt-transcribe`, which costs less than Whisper ($0.0045 a minute instead of $0.006). If you chose `whisper-1` on Settings → Voice, Kazma keeps it until OpenAI stops it on 26 February 2027 and switches to `gpt-transcribe` from that day.

OpenAI stops all of its text-to-speech models on 6 January 2027. Its only replacement is a live voice-conversation service, which Kazma does not use. Until that day nothing changes for an OpenAI voice: your chosen voice (alloy, nova and the others) sounds as it does now. From that day OpenAI is no longer offered for speech. If you chose it, replies are read by the next speech provider your install has, Edge TTS where it is installed, in that provider's voice for the reply's language: OpenAI's voice names do not exist there. Settings → Voice says so under the speech provider, and the web chat says it once, in English or Arabic. You can choose another provider and voice at any time.

A new Cloudflare Workers AI provider now starts on Gemma 4 26B. It calls tools, sees images, and holds 256,000 tokens of a chat. The old default held 24,000, too few for a long chat. Six Cloudflare models whose pages say they were deprecated on 20 November 2026, among them Kimi K2.6 and GLM-5.3 Flash, show as stopped in Model details.

Settings offered a memory model, `sentence-transformers/paraphrase-multilingual-mistral`, that does not exist, so nothing could be searched by meaning with it. The list now offers `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` in its place. If you saved the old one, it stays as you saved it, and Settings says it does not exist and makes no search vectors.

<details>
<summary>For developers</summary>

OpenAI's image, speech, transcription and embedding models are in `model_prices.json`, with each one's last day. The gate in `tests/test_default_models_are_served.py` now also fails when a product file offers a shut-down model that draws, speaks or transcribes. It also fails when a model Kazma sends to OpenAI outside chat is no longer served and still offered. It reads quoted strings in scripts and `value` attributes, and no longer reads comments in YAML files. The Stability backend, `STABILITY_API_KEY` and Telegram's unused copies of the OpenAI and Groq transcription calls are gone. `generate_image` takes edges up to 1536 pixels.

</details>
