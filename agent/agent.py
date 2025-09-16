# agent/agent.py

import os
import re
import json
import logging
from datetime import date
from typing import Dict, Any, List, Optional
from dotenv import load_dotenv

from utils.session import get_session_store
from tools.booking import (
    check_availability,
    make_reservation,
    modify_reservation,
    cancel_reservation,
)
from tools.faq import get_hotel_faq
from tools.payments import create_payment_intent

# Gemini SDK (optional; safe to keep even if you use mock/groq)
from google import genai
from google.genai import types

# Groq SDK
from groq import Groq

load_dotenv()

# -------------------------------
# Logging (DEBUG friendly)
# -------------------------------
logger = logging.getLogger("agent")
if not logger.handlers:
    # If the host app doesn't configure logging, set a sane default here.
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

def dbg(event: str, **kwargs):
    """Structured debug helper for consistent logs."""
    payload = {"event": event}
    payload.update(kwargs)
    logger.debug(payload)

# -------------------------------
# Config via env (no hardcoding)
# -------------------------------
HOTEL_ID = os.getenv("HOTEL_ID", "ACME-HOTEL-001")
CURRENCY = os.getenv("CURRENCY", "USD")

# Rate fallbacks ONLY used when we cannot read prices from availability tool
RATE_STANDARD = float(os.getenv("RATE_STANDARD", "120"))
RATE_DELUXE = float(os.getenv("RATE_DELUXE", "160"))
RATE_SUITE = float(os.getenv("RATE_SUITE", "250"))

# -------------------------------
# Base class
# -------------------------------
class BaseAgent:
    def __init__(self, mode: str = "mock"):
        self.mode = mode

    async def chat(self, user_text: str, session_id: str) -> str:
        raise NotImplementedError


# -------------------------------
# Mock Agent (rule-based)
# -------------------------------
class MockAgent(BaseAgent):
    async def chat(self, user_text: str, session_id: str) -> str:
        session = await get_session_store()
        state = await session.get(session_id)
        text = user_text.strip().lower()

        if "availability" in text or "available" in text or "room" in text:
            guests = state.get("guests") or self._extract_int(text) or 2
            check_in = state.get("check_in") or self._extract_date_like(text) or "2025-09-20"
            check_out = state.get("check_out") or "2025-09-22"
            res = check_availability(HOTEL_ID, check_in, check_out, guests)
            state.update(
                {
                    "guests": guests,
                    "check_in": check_in,
                    "check_out": check_out,
                    "last_intent": "availability",
                    "last_args_availability": {
                        "hotel_id": HOTEL_ID,
                        "check_in": check_in,
                        "check_out": check_out,
                        "guests": guests,
                    },
                    "last_availability_result": res,
                }
            )
            await session.set(session_id, state)
            if res.get("available"):
                rooms = ", ".join(
                    [f"{r['type']} ({r['price']} {r['currency']})" for r in res.get("rooms", [])]
                )
                return (
                    f"Rooms available {check_in}→{check_out} for {guests} guest(s): {rooms}. "
                    "Say 'Book Deluxe for John Doe' to proceed."
                )
            return "Sorry, no rooms available for those dates."

        if text.startswith("book"):
            m = re.search(r"book\s+([a-z]+)\s+for\s+(.+)$", text)
            room_type = (m.group(1).capitalize() if m else "Deluxe")
            guest_name = (m.group(2).title() if m else "Guest")
            check_in = state.get("check_in", "2025-09-20")
            check_out = state.get("check_out", "2025-09-22")
            guests = state.get("guests", 2)
            phone = "unknown"
            res = make_reservation(
                HOTEL_ID, check_in, check_out, guests, room_type, guest_name, phone
            )
            code = res["confirmation_code"]
            state.update({"last_intent": "book", "confirmation_code": code})
            await session.set(session_id, state)

            # Try to price from last availability; else use fallbacks
            price = _price_from_last_availability(state, room_type) or _rate_fallback(room_type)
            nights = _nights(check_in, check_out)
            amount = float(price * nights)

            pay = create_payment_intent(amount=amount, currency=CURRENCY, memo=f"Booking {code}")
            return (
                f"Booked {room_type} for {guest_name}, {check_in}→{check_out} for {guests} guest(s). "
                f"Confirmation: {code}. Please complete payment here: {pay['pay_url']}"
            )

        if text.startswith("modify"):
            m = re.search(r"modify\s+(\w+)\s+to\s+([a-z]+)", text)
            if not m:
                return "Please say: modify <CONFIRMATION> to <room type>"
            code, room_type = m.group(1), m.group(2).capitalize()
            res = modify_reservation(code, new_room_type=room_type)
            if not res.get("ok"):
                return f"Could not modify: {res.get('reason', 'unknown')}"
            return f"Updated reservation {code} to {room_type}."

        if text.startswith("cancel"):
            m = re.search(r"cancel\s+(\w+)", text)
            if not m:
                return "Please say: cancel <CONFIRMATION>"
            code = m.group(1)
            res = cancel_reservation(code)
            if not res.get("ok"):
                return f"Could not cancel: {res.get('reason', 'unknown')}"
            return f"Reservation {code} cancelled."

        if "faq" in text or "parking" in text or "check-in" in text or "check in" in text:
            faq = get_hotel_faq(HOTEL_ID)
            return (
                f"{faq['name']}: check-in {faq['check_in']}, check-out {faq['check_out']}. "
                f"Amenities: {', '.join(faq['amenities'])}. Parking: {faq['parking']}."
            )

        return (
            "I can check availability, book, modify, cancel, and answer FAQs. "
            "For example: 'Check availability for two guests on Friday' or 'Book Deluxe for Jane Doe'."
        )

    def _extract_int(self, text: str):
        m = re.search(r"(\d+)", text)
        return int(m.group(1)) if m else None

    def _extract_date_like(self, text: str):
        m = re.search(r"(20\d{2}-\d{2}-\d{2})", text)
        return m.group(1) if m else None


# -------------------------------
# Gemini Agent (minimal)
# -------------------------------
def _tool_declarations() -> List[types.FunctionDeclaration]:
    return [
        types.FunctionDeclaration(
            name="check_availability",
            description="Check room availability",
            parameters={
                "type": "object",
                "properties": {
                    "hotel_id": {"type": "string"},
                    "check_in": {"type": "string"},
                    "check_out": {"type": "string"},
                    "guests": {"type": "integer"},
                },
                "required": ["hotel_id", "check_in", "check_out", "guests"],
            },
        )
    ]


class GeminiAgent(BaseAgent):
    def __init__(self):
        super().__init__("gemini")
        api_key = os.getenv("GEMINI_API_KEY", "")
        self.model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        self.client = genai.Client(api_key=api_key)
        self.tools = [types.Tool(function_declarations=_tool_declarations())]

    async def chat(self, user_text: str, session_id: str) -> str:
        session = await get_session_store()
        state = await session.get(session_id)
        history: List[types.Content] = state.get("history", [])

        config = types.GenerateContentConfig(tools=self.tools, temperature=0.2)
        contents = list(history) + [types.Content(role="user", parts=[types.Part.from_text(user_text)])]

        response = self.client.models.generate_content(
            model=self.model,
            contents=contents,
            config=config,
        )

        text = getattr(response, "text", None)
        state["history"] = contents[-8:]
        await session.set(session_id, state)
        return text or "Okay."


# -------------------------------
# Groq Agent (tools → second pass) with debug + sanitization
# -------------------------------
class GroqAgent(BaseAgent):
    """
    Groq-backed agent that:
      1) Emits a JSON tool-call ONLY when it has all args (first pass).
      2) Executes Python tool and sends result back (as tagged user line).
      3) Second pass crafts a natural sentence (no JSON leaks).
      4) Payment link on booking; amount comes from availability prices when possible.
      5) Smart FAQ detector; forced booking from history if needed.
      6) Rich DEBUG logs throughout.
    """

    def __init__(self):
        super().__init__("groq")
        api_key = os.getenv("GROQ_API_KEY", "")
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is not set")

        self.client = Groq(api_key=api_key)
        self.model = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
        self.currency = os.getenv("CURRENCY", "USD")

        self.system_prompt = (
            "You are a hotel reservations agent for Acme Hotel.\n"
            "Goals: be concise, clarify missing details, NEVER ask for card numbers in chat.\n\n"
            "TOOLS available (call only when you have all required arguments):\n"
            " - check_availability(hotel_id, check_in, check_out, guests)\n"
            " - make_reservation(hotel_id, check_in, check_out, guests, room_type, guest_name, phone)\n"
            " - modify_reservation(confirmation_code, new_check_in?, new_check_out?, new_room_type?)\n"
            " - cancel_reservation(confirmation_code)\n"
            " - get_hotel_faq(hotel_id)\n"
            " - take_payment(amount, currency, memo)\n\n"
            "STRICT FORMAT RULES:\n"
            " - If you need to ASK THE USER for missing info, reply in natural language ONLY (no JSON, no tool calls).\n"
            f" - If you need to CALL A TOOL, reply ONLY with a single JSON object and NOTHING ELSE. Example:\n"
            f'   {{\"action\":\"check_availability\",\"args\":{{\"hotel_id\":\"{HOTEL_ID}\",\"check_in\":\"YYYY-MM-DD\",\"check_out\":\"YYYY-MM-DD\",\"guests\":2}}}}\n'
            "   Do NOT include explanations, backticks, markdown, or extra text with the JSON.\n"
            " - After a tool runs, the system will send you a tagged user message:\n"
            "   [tool_result name=TOOLNAME] {JSON}\n"
            "   Then reply with a concise, friendly summary for the guest (no raw JSON). "
            "   If the tool_result includes a 'pay_url', include one clear sentence with that payment link.\n"
            " - IMPORTANT: Never repeat or echo the JSON tool call back to the user. "
            "After a tool result is provided, ALWAYS respond in natural language.\n\n"
            "FAQ RULE:\n"
            " - If the user asks for general hotel info (e.g., check-in time, check-out time, amenities, parking, Wi-Fi, breakfast, pets, smoking),\n"
            "   do NOT ask for dates/guests. Call get_hotel_faq immediately and answer from that.\n\n"
            f"DEFAULTS:\n - If hotel_id is missing in a tool call, assume hotel_id=\"{HOTEL_ID}\".\n"
            " - If you only have a check-in date, ask for a check-out date and guests.\n"
            " - When making a reservation and phone is missing, set phone to 'unknown'.\n"
        )

    # ---------- Internal helpers ----------
    def _first_pass(self, messages: List[Dict[str, str]]) -> str:
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0.0,  # encourage JSON when tools are needed
        )
        return resp.choices[0].message.content

    def _second_pass(self, messages: List[Dict[str, str]]) -> str:
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0.2,
        )
        return resp.choices[0].message.content

    def _extract_json_object(self, text: str) -> Optional[Dict[str, Any]]:
        """Return the last valid JSON object found in the text by scanning for balanced {...}."""
        last_obj: Optional[Dict[str, Any]] = None
        stack: List[str] = []
        start_idx: Optional[int] = None
        for i, ch in enumerate(text):
            if ch == "{":
                if not stack:
                    start_idx = i
                stack.append("{")
            elif ch == "}":
                if stack:
                    stack.pop()
                    if not stack and start_idx is not None:
                        chunk = text[start_idx : i + 1]
                        try:
                            parsed = json.loads(chunk)
                            if isinstance(parsed, dict):
                                last_obj = parsed
                        except Exception:
                            pass
                        start_idx = None
        return last_obj

    def _strip_tool_json(self, text: str) -> str:
        """Remove any JSON block from a mixed response."""
        if not isinstance(text, str):
            return "Okay."
        idx = text.find('{"action"')
        if idx == -1:
            idx = text.find("{")
        if idx != -1:
            text = text[:idx].rstrip()
        return text if text else "Okay."

    def _ensure_defaults(self, action: str, args: Dict[str, Any]) -> Dict[str, Any]:
        args = dict(args or {})
        if action in {"check_availability", "make_reservation", "get_hotel_faq"}:
            args.setdefault("hotel_id", HOTEL_ID)
        if action == "make_reservation":
            args.setdefault("phone", "unknown")
        return args

    def _is_faq(self, text: str) -> bool:
        """Treat as FAQ only for general policy questions (no dates/booking intent)."""
        t = text.lower()

        has_iso_date = bool(re.search(r"20\d{2}-\d{2}-\d{2}", t))
        mentions_avail = "availability" in t or "available" in t
        mentions_booking = any(w in t for w in ["book", "reserve", "reservation", "modify", "cancel"])
        mentions_checkout = "check out" in t or "check-out" in t
        mentions_guests = bool(re.search(r"\d+\s*guest", t)) or bool(re.search(r"\b\d+\b", t))

        if has_iso_date or mentions_avail or mentions_booking or mentions_checkout or mentions_guests:
            return False

        faq_keywords = [
            "check-in", "check in", "check-out", "checkout",
            "parking", "wifi", "wi-fi", "internet",
            "breakfast", "amenities", "pool", "gym", "spa",
            "pet", "pets", "smoking", "late checkout", "early check-in",
        ]
        return any(k in t for k in faq_keywords)

    def _extract_booking_args(self, text: str, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Extract check_in, check_out (YYYY-MM-DD) and guests from user text,
        filling blanks from session state if available.
        """
        lower = text.lower()

        cin = None
        cout = None
        m_in = re.search(r"check\s*in[^0-9]*(20\d{2}-\d{2}-\d{2})", lower)
        m_out = re.search(r"check\s*out[^0-9]*(20\d{2}-\d{2}-\d{2})", lower)
        if m_in:  cin = m_in.group(1)
        if m_out: cout = m_out.group(1)

        if not cin or not cout:
            all_dates = re.findall(r"(20\d{2}-\d{2}-\d{2})", lower)
            if len(all_dates) >= 2:
                cin = cin or all_dates[0]
                cout = cout or all_dates[1]
            elif len(all_dates) == 1:
                cin = cin or all_dates[0]

        guests = None
        m_g = re.search(r"(\d+)\s*guest", lower)
        if m_g:
            guests = int(m_g.group(1))
        if guests is None:
            m_any = re.search(r"\b(\d+)\b", lower)
            if m_any:
                try:
                    guests = int(m_any.group(1))
                except Exception:
                    pass

        if not cin and "check_in" in state:   cin = state["check_in"]
        if not cout and "check_out" in state: cout = state["check_out"]
        if guests is None and "guests" in state: guests = state["guests"]

        if cin and cout and isinstance(guests, int) and guests > 0:
            return {"hotel_id": HOTEL_ID, "check_in": cin, "check_out": cout, "guests": guests}
        return None

    def _maybe_force_reservation(self, user_text: str, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        If user says 'Book <room> for <name>' and we can find dates+guests
        in state, last availability args, or in a recent user message,
        synthesize a make_reservation call.
        """
        m = re.search(r"\bbook\s+([a-z]+)\s+for\s+(.+)$", user_text.strip(), flags=re.IGNORECASE)
        if not m:
            return None

        room_type = m.group(1).capitalize()
        guest_name = m.group(2).strip()

        # 1) Try state
        check_in = state.get("check_in")
        check_out = state.get("check_out")
        guests = state.get("guests")

        # 2) Try last availability args
        if not (check_in and check_out and guests):
            last_args = state.get("last_args_availability") or {}
            check_in = check_in or last_args.get("check_in")
            check_out = check_out or last_args.get("check_out")
            guests = guests or last_args.get("guests")

        # 3) Try scanning history for the most recent user message
        if not (check_in and check_out and guests):
            try:
                hist = state.get("history", [])
                for msg in reversed(hist[:-1]):  # skip very last (could be current)
                    if msg.get("role") == "user":
                        args = self._extract_booking_args(msg.get("content", ""), state) or {}
                        check_in = check_in or args.get("check_in")
                        check_out = check_out or args.get("check_out")
                        guests = guests or args.get("guests")
                        if check_in and check_out and guests:
                            break
            except Exception:
                pass

        if not (check_in and check_out and guests):
            return None

        return {
            "action": "make_reservation",
            "args": {
                "hotel_id": HOTEL_ID,
                "check_in": check_in,
                "check_out": check_out,
                "guests": int(guests),
                "room_type": room_type,
                "guest_name": guest_name,
                # phone defaulted later if missing
            },
        }

    # ---------- Tool runner / pricing helpers ----------
    def _run_tool(self, action: str, args: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if action == "check_availability":
                return check_availability(**args)

            if action == "make_reservation":
                result = make_reservation(**args)

                # Price from latest availability if we have it; else from fallbacks
                # (We don’t hardcode business logic: availability is the source of truth)
                state_price = None  # set by caller via state, but we derive again in chat()
                # chat() attaches pricing using last availability; here we just return core result
                result.setdefault("ok", True)
                return result

            if action == "modify_reservation":
                return modify_reservation(**args)

            if action == "cancel_reservation":
                return cancel_reservation(**args)

            if action == "get_hotel_faq":
                return get_hotel_faq(**args)

            if action == "take_payment":
                return create_payment_intent(**args)

            return {"error": f"Unknown action '{action}'"}
        except TypeError as te:
            return {"error": f"Invalid args for '{action}': {te}"}
        except Exception as e:
            return {"error": f"Tool '{action}' failed: {e}"}

    # ---------- Main entry ----------
    async def chat(self, user_text: str, session_id: str) -> str:
        dbg("chat.begin", session_id=session_id, user_text=user_text)
        store = await get_session_store()
        state = await store.get(session_id) or {}
        history: List[Dict[str, str]] = state.get("history", [])

        messages: List[Dict[str, str]] = (
            [{"role": "system", "content": self.system_prompt}]
            + history
            + [{"role": "user", "content": user_text}]
        )
        dbg("chat.messages_built", count=len(messages))

        # FAQ fast-path
        faq_hit = self._is_faq(user_text)
        dbg("is_faq", hit=faq_hit, reason=("dates/guests/booking terms" if not faq_hit else "policy question"), text=user_text)
        if faq_hit:
            tool_result = get_hotel_faq(hotel_id=HOTEL_ID)
            dbg("faq.fast_path", tool_result=tool_result)

            messages.append({"role": "assistant", "content": json.dumps({
                "action": "get_hotel_faq",
                "args": {"hotel_id": HOTEL_ID}
            })})
            messages.append({
                "role": "user",
                "content": f"[tool_result name=get_hotel_faq] {json.dumps(tool_result)}"
            })

            try:
                reply = self._second_pass(messages)
            except Exception:
                ci = tool_result.get("check_in", "3 PM")
                co = tool_result.get("check_out", "11 AM")
                reply = f"Check-in is {ci}; check-out is {co}."

            dbg("second_pass_reply", reply=reply)
            reply = self._strip_tool_json(reply)
            dbg("strip_tool_json", original=reply, cleaned=reply)

            # Save history and return
            new_history = (history + [
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": reply},
            ])[-8:]
            state["history"] = new_history
            await store.set(session_id, state)
            dbg("chat.end", reply=reply)
            return reply

        # First pass
        try:
            first = self._first_pass(messages)
        except Exception as e:
            msg = f"[Groq error: {e}]"
            dbg("first_pass.error", error=str(e))
            return msg

        dbg("first_pass_reply", reply=first)

        # Parse tool call from first pass
        parsed: Optional[Dict[str, Any]] = None
        try:
            tmp = json.loads(first)
            if isinstance(tmp, dict):
                parsed = tmp
        except Exception:
            parsed = None

        if parsed is None:
            parsed = self._extract_json_object(first)
            dbg("extract_json_object", found=bool(parsed), object=parsed)

        dbg("first_pass.parsed", parsed=parsed)

        # Forced booking if user said "Book ..."
        forced = None
        if parsed is None:
            forced = self._maybe_force_reservation(user_text, state)
        dbg("force_tool_call", forced=forced)

        # If we have an action, run the tool
        if (parsed and "action" in parsed) or forced:
            call = parsed or forced
            action = str(call["action"])
            args = self._ensure_defaults(action, call.get("args", {}) or {})

            dbg("tool.run", action=action, args=args)
            result = self._run_tool(action, args)
            dbg("tool.result", action=action, result=result)

            # Store availability context for pricing / memory
            if action == "check_availability":
                state["check_in"] = args.get("check_in")
                state["check_out"] = args.get("check_out")
                state["guests"] = args.get("guests")
                state["last_args_availability"] = {
                    "hotel_id": args.get("hotel_id"),
                    "check_in": args.get("check_in"),
                    "check_out": args.get("check_out"),
                    "guests": args.get("guests"),
                }
                state["last_availability_result"] = result
                await store.set(session_id, state)

            # If booking succeeded, generate payment intent here using latest prices if we have them
            if action == "make_reservation" and isinstance(result, dict) and result.get("confirmation_code"):
                # Try to find price from last availability
                room = args.get("room_type", "Deluxe")
                price = _price_from_last_availability(state, room) or _rate_fallback(room)
                nights = _nights(args.get("check_in", ""), args.get("check_out", ""))
                amount = float(price * nights)

                memo = f"Booking {result.get('confirmation_code')}"
                pay = create_payment_intent(amount=amount, currency=self.currency, memo=memo)
                result.update({
                    "amount": amount,
                    "currency": self.currency,
                    "nights": nights,
                    "rate": price,
                    "pay_url": pay.get("pay_url"),
                })
                dbg("payment.created", amount=amount, currency=self.currency, memo=memo, pay_url=result.get("pay_url"))

            # Feed tool call + result to second pass
            messages.append({"role": "assistant", "content": json.dumps({"action": action, "args": args})})
            messages.append({
                "role": "user",
                "content": f"[tool_result name={action}] {json.dumps(result)}"
            })

            try:
                reply = self._second_pass(messages)
            except Exception as e:
                reply = f"Sorry, I ran into an issue processing that: {e}"

            dbg("second_pass_reply", reply=reply)

            # Final sanitation & deterministic fallbacks when JSON still leaks
            cleaned = self._strip_tool_json(reply)
            if cleaned != reply or cleaned == "Okay.":
                if action == "check_availability":
                    if isinstance(result, dict) and result.get("available"):
                        rooms = result.get("rooms", [])
                        rooms_txt = ", ".join(
                            f"{r.get('type')} ({r.get('price')} {r.get('currency')})" for r in rooms
                        )
                        cleaned = (
                            f"We have availability for your dates. {rooms_txt}. "
                            "Which type of room would you like to book?"
                        )
                    else:
                        cleaned = "Sorry, no rooms are available for those dates."
                elif action == "make_reservation":
                    code = result.get("confirmation_code", "")
                    pay_url = result.get("pay_url")
                    cleaned = (
                        f"Your {args.get('room_type','room')} has been booked from {args.get('check_in')} to "
                        f"{args.get('check_out')} for {args.get('guests')} guest(s) under the name "
                        f"{args.get('guest_name')}. Confirmation: {code}."
                    )
                    if pay_url:
                        cleaned += f" Please complete payment here: {pay_url}"

            reply = cleaned

        else:
            # No tool call and no forced args → return natural reply, stripped of JSON if any
            reply = self._strip_tool_json(first)

        # Save short history
        new_history = (
            history
            + [{"role": "user", "content": user_text},
               {"role": "assistant", "content": reply}]
        )[-8:]
        state["history"] = new_history
        await store.set(session_id, state)

        dbg("chat.end", reply=reply)
        return reply


# -------------------------------
# Helper functions (pricing, nights)
# -------------------------------
def _nights(check_in: str, check_out: str) -> int:
    try:
        d1 = date.fromisoformat(check_in)
        d2 = date.fromisoformat(check_out)
        n = (d2 - d1).days
        return n if n > 0 else 1
    except Exception:
        return 1

def _rate_fallback(room_type: str) -> float:
    rt = (room_type or "").lower()
    if rt == "standard":
        return RATE_STANDARD
    if rt == "suite":
        return RATE_SUITE
    return RATE_DELUXE  # default

def _price_from_last_availability(state: Dict[str, Any], room_type: str) -> Optional[float]:
    """
    Tries to read the per-night price for a room type from the LAST availability result.
    Returns None if not found.
    """
    avail = state.get("last_availability_result") or {}
    rooms = avail.get("rooms", [])
    for r in rooms:
        if str(r.get("type", "")).strip().lower() == str(room_type).strip().lower():
            try:
                return float(r.get("price"))
            except Exception:
                return None
    return None


# -------------------------------
# Agent selector
# -------------------------------
def get_agent():
    mode = os.getenv("MODE", "mock").lower()
    dbg("get_agent", mode=mode)
    if mode == "gemini":
        return GeminiAgent()
    if mode == "groq":
        return GroqAgent()
    return MockAgent(mode="mock")
