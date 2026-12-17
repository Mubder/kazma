## Pictures, transcription and Cloudflare use models their makers serve (2026-12-17)

**Web UI** · Pictures made with your OpenAI key work again. OpenAI shut DALL-E 3 down in May, and every picture asked of OpenAI since then failed. Kazma now asks for GPT-Image-2.6 Flare at medium quality, about $0.04 a picture. A picture is square, wide (1536x1024) or tall (1024x1536), and the answer says which size was made. When OpenAI refuses a prompt for safety, the answer says so, so you can change the prompt instead of asking again.

Stability AI closed its image service on 10 December 2026. Kazma no longer picks Stability for a picture, and asking for it by name says the service has closed instead of failing.

Voice messages transcribed by OpenAI now use `gpt-transcribe`, which costs less than Whisper ($0.0045 a minute instead of $0.006). If you chose `whisper-1` on Settings → Voice, Kazma keeps it until OpenAI stops it on 26 February 2027 and switches to `gpt-transcribe` from that day.

OpenAI stops all of its text-to-speech models on 6 January 2027. Its only replacement is a live voice-conversation service, which Kazma does not use. Until that day nothing changes for an OpenAI voice: your chosen voice (alloy, nova and the others) sounds as it does now. From that day Kazma sends no text to OpenAI to be read aloud: replies are not spoken, the web chat says voice output is unavailable, and the server log says OpenAI has stopped its speech model. Choose another speech provider on Settings → Voice. Edge TTS, the default, needs no key. OpenAI's voice names do not exist there, so you pick a new voice.

A new Cloudflare Workers AI provider now starts on Gemma 4 26B. It calls tools, sees images, and holds 256,000 tokens of a chat. The old default held 24,000, too few for a long chat.

<details>
<summary>For developers</summary>

OpenAI's image, speech, transcription and embedding models are in `model_prices.json`, with each one's last day. The gate in `tests/test_default_models_are_served.py` now also fails when a product file offers a shut-down model that draws, speaks or transcribes. It also fails when a model Kazma sends to OpenAI outside chat is no longer served: on 6 January 2027 for `tts-1` unless OpenAI speech is changed first. The Stability backend, `STABILITY_API_KEY` and Telegram's unused copies of the OpenAI and Groq transcription calls are gone. `generate_image` takes edges up to 1536 pixels.

</details>
