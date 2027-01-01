# Groq configuration

Cado uses the GroqCloud OpenAI-compatible API for chat and agent decisions. Get your own key from [Groq Console](https://console.groq.com/keys). Free-tier usage remains subject to Groq's published limits and your account configuration.

In the standalone app, go to onboarding or Settings → AI & providers, use the native secure prompt to save a Groq key, and check the connection. The backend stores the key privately in the application data directory. Never paste keys into chat or issue reports.

For development, copy `backend/.env.example` to `backend/.env` and edit that ignored file:

```dotenv
GROQ_API_KEY=
GROQ_MODEL=openai/gpt-oss-120b
GROQ_FALLBACK_MODEL=openai/gpt-oss-20b
```

Set the key value locally. The frontend never receives the secret. Cado provides provider health, actual reported usage when available, configurable daily request/token budgets and bounded persisted retries. The estimate shown in Usage & limits uses published list prices; actual account quota and charges may differ. Check [Groq rate limits](https://console.groq.com/docs/rate-limits) if requests are delayed. No OpenAI account is required.
