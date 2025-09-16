# streamlit_app.py
import os
import re
import time
import traceback
from urllib.parse import urlencode

import requests
import streamlit as st
from xml.etree import ElementTree as ET
from dotenv import load_dotenv

load_dotenv()

DEFAULT_BACKEND = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
DEFAULT_FROM = os.getenv("DEMO_FROM_NUMBER", "+15550001111")
DEFAULT_ENDPOINT = f"{DEFAULT_BACKEND.rstrip('/')}/sms"

st.set_page_config(page_title="Acme Hotel Agent", page_icon="🏨", layout="centered")
st.title("🏨 Acme Hotel Agent")
st.caption("Streamlit frontend for your FastAPI SMS agent")

# ---------------- Settings (sidebar) ----------------
st.sidebar.header("Settings")

backend_url = st.sidebar.text_input(
    "FastAPI endpoint",
    value=st.session_state.get("backend_url", DEFAULT_ENDPOINT),
    help="Your /sms endpoint (POST preferred).",
)
st.session_state["backend_url"] = backend_url

from_number = st.sidebar.text_input(
    "Session / From number",
    value=st.session_state.get("from_number", DEFAULT_FROM),
    help="Acts as the session id. Keep the same value to test memory.",
)
st.session_state["from_number"] = from_number

http_method = st.sidebar.selectbox("HTTP method", ["POST", "GET"], index=0)
timeout_s = st.sidebar.number_input("Timeout (seconds)", min_value=1, max_value=120, value=30, step=1)
verify_ssl = st.sidebar.checkbox("Verify SSL", value=True)

if st.sidebar.button("Clear conversation", use_container_width=True):
    st.session_state.pop("messages", None)
    st.rerun()

# ---------------- State ----------------
if "messages" not in st.session_state:
    st.session_state["messages"] = []  # [{role: 'user'|'assistant', text: str}]

# ---------------- Utils ----------------
def debug_log(title: str, data):
    with st.expander(title, expanded=False):
        if isinstance(data, (dict, list)):
            st.json(data)
        else:
            st.code(str(data))

def extract_message_text_with_debug(twiml: str):
    """
    Try multiple strategies to get <Message> content.
    Returns (message_text, debug_dict)
    """
    dbg = {"input_preview": twiml[:500] if isinstance(twiml, str) else str(type(twiml))}
    if not twiml or not isinstance(twiml, str):
        return "(empty response)", dbg

    # Content may be HTML or plain text if the backend errored. Early exit.
    if not twiml.lstrip().startswith("<"):
        dbg["note"] = "Response not XML (likely plain text or HTML)."
        return twiml.strip(), dbg

    try:
        root = ET.fromstring(twiml)
        dbg["root_tag"] = root.tag

        # 1) No-namespace lookup
        el = root.find(".//Message")
        dbg["no_namespace_found"] = el is not None
        if el is not None and el.text:
            dbg["strategy"] = "no_namespace"
            return el.text, dbg

        # 2) Namespace-aware lookup (detect from root tag)
        m = re.match(r"\{(.+?)\}", root.tag)
        if m:
            ns_uri = m.group(1)
            dbg["ns_uri"] = ns_uri
            el_ns = root.find(".//tw:Message", namespaces={"tw": ns_uri})
            dbg["namespace_found"] = el_ns is not None
            if el_ns is not None and el_ns.text:
                dbg["strategy"] = "namespace"
                return el_ns.text, dbg

        # 3) Regex fallback
        m2 = re.search(r"<Message[^>]*>(.*?)</Message>", twiml, re.DOTALL | re.IGNORECASE)
        dbg["regex_found"] = m2 is not None
        if m2:
            # Unescape any nested XML entities by re-parsing in a wrapper
            try:
                wrapper = ET.fromstring(f"<x>{m2.group(1)}</x>")
                text = (wrapper.text or "").strip()
                dbg["strategy"] = "regex+xml_unescape"
                return text if text else m2.group(1).strip(), dbg
            except Exception:
                dbg["strategy"] = "regex_raw"
                return m2.group(1).strip(), dbg

        dbg["strategy"] = "none"
        return "(no <Message> in TwiML)", dbg

    except Exception as e:
        dbg["parse_exception"] = f"{e}"
        dbg["traceback"] = traceback.format_exc()
        return f"(TwiML parse error: {e})", dbg

def send_sms_like_request(url: str, method: str, body: str, from_number: str, timeout_s: int, verify_ssl: bool):
    """
    Sends a request in Twilio-SMS style: Body + From.
    Returns (response_obj|None, error_str|None, latency_ms)
    """
    t0 = time.time()
    try:
        if method.upper() == "POST":
            resp = requests.post(
                url,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={"Body": body, "From": from_number},
                timeout=timeout_s,
                verify=verify_ssl,
            )
        else:
            # GET with query params (some test backends accept it)
            qs = urlencode({"Body": body, "From": from_number})
            get_url = f"{url}?{qs}"
            resp = requests.get(get_url, timeout=timeout_s, verify=verify_ssl)
        return resp, None, int((time.time() - t0) * 1000)
    except requests.RequestException as e:
        return None, f"{type(e).__name__}: {e}", int((time.time() - t0) * 1000)

def render_chat():
    if not st.session_state["messages"]:
        st.info("No messages yet — try asking about availability.")
    for m in st.session_state["messages"]:
        prefix = "You" if m["role"] == "user" else "Agent"
        st.markdown(f"**{prefix}:** {m['text']}")

# ---------------- Health check ----------------
st.subheader("Health")
col1, col2 = st.columns(2)
with col1:
    if st.button("Ping /health"):
        health_url = backend_url.rsplit("/", 1)[0] + "/health" if backend_url.endswith("/sms") else backend_url.rstrip("/") + "/health"
        r, err, _ = send_sms_like_request(health_url, "GET", "", from_number, timeout_s, verify_ssl)
        if err:
            st.error(f"/health error: {err}")
        elif r is not None:
            st.write("Status:", r.status_code)
            st.code(r.text)
with col2:
    if st.button("Probe base URL"):
        base_url = backend_url
        r, err, _ = send_sms_like_request(base_url, "GET", "", from_number, timeout_s, verify_ssl)
        if err:
            st.error(f"Probe error: {err}")
        elif r is not None:
            st.write("Status:", r.status_code)
            st.code(r.text[:800])

# ---------------- Chat transcript ----------------
st.subheader("Conversation")
render_chat()

# ---------------- Input form ----------------
st.subheader("Send a message")
with st.form(key="chat_form", clear_on_submit=True):
    user_text = st.text_input(
        "Message",
        placeholder="e.g., Check availability: check in 2025-10-05, check out 2025-10-07, 2 guests",
    )
    submitted = st.form_submit_button("Send")
    if submitted and user_text.strip():
        user_text = user_text.strip()
        st.session_state["messages"].append({"role": "user", "text": user_text})

        # ---- Send ----
        resp, err, latency_ms = send_sms_like_request(
            backend_url, http_method, user_text, from_number, timeout_s, verify_ssl
        )

        # ---- BIG DEBUG PANEL ----
        st.subheader("Debug")
        st.write("Endpoint:", backend_url)
        st.write("HTTP method:", http_method)
        st.write("From:", from_number)
        st.write("Timeout:", timeout_s, "s | Verify SSL:", verify_ssl)
        st.write("Latency:", f"{latency_ms} ms")

        if err:
            st.error(err)
            st.stop()

        if resp is None:
            st.error("No response object.")
            st.stop()

        st.write("Status:", resp.status_code)
        try:
            st.write("Headers:", dict(resp.headers))
        except Exception:
            pass
        content_type = resp.headers.get("Content-Type", "(none)")
        st.write("Content-Type:", content_type)
        st.code(resp.text, language="xml")

        # ---- Extract message text with detailed trace ----
        msg_text, parse_debug = extract_message_text_with_debug(resp.text)
        debug_log("TwiML parse trace", parse_debug)

        # If non-200 or body looks wrong, show a red banner
        if resp.status_code != 200:
            st.error(f"Backend returned HTTP {resp.status_code}")

        # If extraction failed, show raw response too (already shown)
        if msg_text.startswith("(TwiML parse error") or msg_text.startswith("(no <Message>"):
            st.warning("Could not extract <Message> from TwiML — showing raw response above.")

        # Append to chat
        st.session_state["messages"].append({"role": "assistant", "text": msg_text})
        st.success("Reply received")
        st.rerun()
