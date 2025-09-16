import os
from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from twilio.twiml.messaging_response import MessagingResponse
from twilio.twiml.voice_response import VoiceResponse, Gather
from dotenv import load_dotenv

from agent.agent import get_agent

load_dotenv()
app = FastAPI(title="AI Hotel Agent")
agent = get_agent()

@app.get("/healthz")
def healthz():
    return {"ok": True, "mode": agent.mode}

@app.post("/sms")
async def sms_webhook(request: Request):
    form = await request.form()
    user_text = form.get("Body", "") or ""
    from_ = form.get("From", "sms:anon")
    sid = f"sms:{from_}"
    reply = await agent.chat(user_text, session_id=sid)
    twiml = MessagingResponse()
    twiml.message(reply)
    return Response(str(twiml), media_type="application/xml")

@app.post("/voice")
async def voice_answer():
    vr = VoiceResponse()
    g = Gather(input="speech", action="/voice/gather", method="POST", timeout=6)
    g.say("Welcome to Acme Hotels. How can I help you today?")
    vr.append(g)
    return Response(str(vr), media_type="application/xml")

@app.post("/voice/gather")
async def voice_gather(request: Request):
    form = await request.form()
    speech = form.get("SpeechResult", "") or ""
    from_ = form.get("From", "voice:anon")
    sid = f"voice:{from_}"
    answer = await agent.chat(speech, session_id=sid)
    vr = VoiceResponse()
    vr.say(answer)
    vr.redirect("/voice")
    return Response(str(vr), media_type="application/xml")

# Simple local dev echo endpoints (not required by Twilio)
@app.post("/dev/say")
async def dev_say(request: Request):
    data = await request.json()
    text = data.get("text","")
    sid = data.get("sid","dev:anon")
    reply = await agent.chat(text, session_id=sid)
    return {"reply": reply}
