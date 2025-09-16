# AI Hotel Agent (SMS + Voice) — FastAPI + Twilio + (Gemini-ready)

This is a production-grade scaffold for a hotel reservation agent that works over **SMS** and **voice calls**.  
It’s **Gemini ADK-ready**, but runs **fully in MOCK mode** out-of-the-box so you can test end-to-end without any external services.

## Features
- SMS via Twilio webhooks (`/sms`)
- Voice via Twilio `<Gather input="speech">` (`/voice`, `/voice/gather`)
- Multi-turn context via session store (in-memory by default, Redis optional)
- Tooling layer with **availability**, **booking create/modify/cancel**, **FAQ**, **payments** (fake pay link)
- Toggle **MODE**:
  - `mock` (default): deterministic stubbed behavior
  - `gemini`: outline to plug Google Gemini ADK / function-calling

## Quick start

### 1) Python env & deps
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2) Configure env
Copy and edit:
```bash
cp .env.example .env
```
Key vars:
- `MODE=mock` (works without keys). Switch to `gemini` of `groq` but in this project i use groq 
- `PORT=8000`
- `USE_REDIS=false` (set `true` + `REDIS_URL` to enable Redis sessions)

### 3) Run
```bash
uvicorn app.main:app --reload --port ${PORT:-8000}
```

### 4) Expose via ngrok (so Twilio can reach your local)
```bash
ngrok http 8000
```
Paste the public URL into your Twilio number webhooks:
- **Messaging** webhook: `https://<your-ngrok-url>/sms`
- **Voice** webhook: `https://<your-ngrok-url>/voice`

### 5) Try SMS locally (no Twilio)
Use the included REST client examples:
- `twilio/example_twiml_calls.http` → import into VS Code *REST Client* extension or just cURL the endpoints.

---

## Endpoints
- `POST /sms` — Twilio SMS
- `POST /voice` — Answers call, prompts the caller
- `POST /voice/gather` — Receives speech transcription and continues the dialog
- `GET /healthz` — Liveness probe

## Tools & flows
- **check_availability** → dates/guests → returns room options
- **make_reservation** → guest info → returns confirmation
- **modify_reservation** / **cancel_reservation** → by confirmation code
- **get_hotel_faq** → static hotel info
- **take_payment** → returns a mocked payment URL (never collect card data over SMS/voice)

## Switching to Google Gemini ADK
Set `MODE=gemini` and wire your ADK agent in `agent/agent.py` (see `GeminiAgent` class).  
You’ll need:
- `GEMINI_API_KEY=...`
- Optional: integrate Google’s ADK tool-calling with our `ToolRegistry`.

> Tip: keep SMS/Voice prompts concise. Confirm key details before bookings. Never accept card numbers over the line; send a link.

## Tests
```bash
pytest -q
```

## Docker
```bash
docker build -t ai-hotel-agent .
docker run -p 8000:8000 --env-file .env ai-hotel-agent
```

---

**Security**: In production, validate Twilio webhook signatures, rotate keys, and log carefully (no PII).  
**License**: MIT
