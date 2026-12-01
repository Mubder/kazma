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

4. Paste the key, the project ID from the project picker, and the location. The location defaults to global.

## What Kazma does with the key

Kazma sends the key in Google's own header for you. You do not add a header yourself. The header Google expects is `x-goog-api-key`.

An AI Studio key from aistudio.google.com is billed as prepaid. It belongs in the Google Gemini preset.

## After you save

Kazma sends one short message. When it works, the check says the model answered. When it does not, the check says the next step: a new key, the API turned on for your project, location `global`, a Cloud Console key instead of an AI Studio key, a wait for quota, or that Google could not be reached. The key is never shown in that sentence.

A member of a space can keep their own Agent Platform key under Settings, then My account, then Use my own key. That key is theirs. Kazma does not fall back to the owner's environment for it.
