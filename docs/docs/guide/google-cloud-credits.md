---
id: google-cloud-credits
title: Use your Google Cloud credits (Agent Platform)
sidebar_label: Google Cloud credits
description: Connect your own Google Cloud credits to Kazma with an Agent Platform API key, in one sitting
---
> This page is published at [kazma.ai/docs/google-cloud-credits/](https://kazma.ai/docs/google-cloud-credits/) ([Arabic](https://kazma.ai/ar/docs/google-cloud-credits/)).

# Use your Google Cloud credits (Agent Platform)

Google Cloud credits pay for Agent Platform. Agent Platform API is Google's new name for Vertex AI. You connect your own key in Settings. Kazma does not use an AI Studio key for this.

The same steps are on the provider form (Settings, then Providers, then the Agent Platform preset).

## The steps

1. Open console.cloud.google.com and pick the project whose billing account holds the credits.

   Open [console.cloud.google.com](https://console.cloud.google.com/) and use the project picker. The project ID is shown there.

2. Open APIs & Services, then Library, and enable Agent Platform API. That is Google's new name for Vertex AI.

   [APIs & Services, Library](https://console.cloud.google.com/apis/library/aiplatform.googleapis.com)

3. Open APIs & Services, then Credentials. Choose Create credentials, then API key. Under API restrictions, choose Agent Platform API.

   [APIs & Services, Credentials](https://console.cloud.google.com/apis/credentials)

4. Paste the key, the project ID from the project picker, and the location. The location defaults to global. The 3.x models answer only at global: in one region, such as us-central1, Kazma lists only the 2.5 models.

   A region such as `europe-west1` works; a multi-region such as `us` or `eu` does not.

## What Kazma does with the key

Kazma sends the key in Google's own header for you. You do not add a header yourself. The header Google expects is `x-goog-api-key`.

An AI Studio key from aistudio.google.com is billed as prepaid. It belongs in the Google Gemini preset.

## After you save

Kazma sends one short message. When it works, the check says the model answered. When it does not, the check says the next step: a new key, the API turned on for your project, location `global`, a Cloud Console key instead of an AI Studio key, a wait for quota, or that Google could not be reached. The key is never shown in that sentence.

A new provider starts with three models chosen: `google/gemini-3.1-flash-lite`, `google/gemini-3.8-flash` and `google/gemini-2.5-flash-lite`. `gemini-2.0-flash` is not listed: Google answers 404 for it at global and in us-central1.

The check tries the model the provider will be called with: the one in use, even when its location does not serve it, else the first chosen model its location serves. A model in use that the location does not serve stays in the model lists, marked "not served at this provider's location". When Google answers that a model is not there (HTTP 404), the check names that model. In one region it tries the same model once at global, and says whether it answered there. It changes neither the location nor the model.

The key is kept with the project and the location it was saved for. If you change the project or the location, enter the key again.

A member of a space cannot bring their own Agent Platform key yet. A key belongs to a Cloud project, and only the key would be kept, so a member's key would be sent to this install's project. A member's work uses the key saved on the provider in Settings. The owner's `VERTEX_API_KEY` and `VERTEX_PROJECT_ID` fill a blank key or project only for the owner's own work, and are never saved in Settings. A provider is always called at the location saved on it: global, unless you chose a region. `VERTEX_LOCATION` is read only by the benchmark scripts.
