#!/usr/bin/env python3
"""
OpenManus Chat Web UI — a premium, phone-friendly chat page for OpenManus.

Run inside the Codespace:   python webui.py
Then open the forwarded port 7860 URL and chat. No terminal needed after this.

Design: Cyan Navy #092742 (50%) / Ghost White #FEFFFA (40%) / Neon Pear #D2FF3A (20%).
Stdlib-only server (no extra packages). The Manus agent is created once and
reused; one task runs at a time, exactly like the terminal version.
"""
import asyncio
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "7860"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ICONS_DIR = os.path.join(BASE_DIR, "icons")

# ---------------------------------------------------------------- agent bridge
_loop = asyncio.new_event_loop()
threading.Thread(target=_loop.run_forever, daemon=True).start()
_agent = None
_agent_lock = asyncio.Lock()
_run_lock = threading.Lock()


IDENTITY_PROMPT = (
    "Your name is OpenManus. You are OpenManus, a personal AI agent running "
    "in the user's own GitHub Codespace. Whenever you introduce yourself or "
    "are asked who you are, say your name (OpenManus) first, then briefly "
    "say what you can do: browse the web like a human, write and run code, "
    "work with files, research topics, and use any connected tools. Keep "
    "introductions short and friendly.\n\n"
    "Language rule — always reply in the same language the user writes in: "
    "if the user writes in Bengali script, reply in Bengali. If the user "
    "writes Banglish (Bengali written with English/Latin letters), reply in "
    "Bengali using Bengali script. If the user writes in English, reply in "
    "English.\n\n"
)


async def _ensure_agent():
    global _agent
    if _agent is None:
        from app.agent.manus import Manus

        _agent = await Manus.create()
        try:
            _agent.system_prompt = IDENTITY_PROMPT + (_agent.system_prompt or "")
        except Exception:
            pass
    return _agent


def _final_answer(agent, fallback: str, start: int = 0) -> str:
    """Build the clean reply from THIS run's messages.

    Reality of this codebase: Message.from_tool_calls stores tool_calls as
    plain dicts, and the lite model often writes no prose thought at all —
    so fall back through: terminate message -> last assistant thought ->
    cleaned last tool observation -> trace with step headers stripped.
    """
    import ast

    try:
        messages = list(agent.memory.messages)[start:]
    except Exception:
        messages = []

    def role_of(msg):
        r = getattr(msg, "role", "")
        return str(getattr(r, "value", r) or "")

    def content_of(msg):
        return (getattr(msg, "content", None) or "").strip()

    def calls_of(msg):
        out = []
        for call in getattr(msg, "tool_calls", None) or []:
            if isinstance(call, dict):
                fn = call.get("function") or {}
                out.append((fn.get("name", ""), fn.get("arguments") or ""))
            else:
                fn = getattr(call, "function", None)
                if fn is not None:
                    out.append((getattr(fn, "name", ""), getattr(fn, "arguments", "") or ""))
        return out

    def clean_observation(text: str) -> str:
        t = (text or "").strip()
        # drop a leading "Observed output of cmd `x` executed:" header line
        lines = t.splitlines()
        if lines and lines[0].startswith("Observed output of cmd"):
            lines = lines[1:]
            t = "\n".join(lines).strip()
        # find a dict-looking chunk and pull the observation out of it
        candidates = [t]
        i, j = t.find("{"), t.rfind("}")
        if 0 <= i < j:
            candidates.append(t[i : j + 1])
        for candidate in candidates:
            try:
                data = ast.literal_eval(candidate)
            except Exception:
                data = None
            if isinstance(data, dict):
                for key in ("observation", "result", "output", "content"):
                    if data.get(key):
                        return str(data[key]).strip()
        return t

    # 1) terminate call: its message arg, else the thought on the same message
    for msg in reversed(messages):
        for name, args in calls_of(msg):
            if name == "terminate":
                try:
                    parsed = json.loads(args or "{}")
                except Exception:
                    parsed = {}
                text = (parsed.get("message") or "").strip()
                if text:
                    return text
                if content_of(msg):
                    return content_of(msg)
    # 2) last assistant thought of this run
    for msg in reversed(messages):
        if role_of(msg) == "assistant" and content_of(msg):
            return content_of(msg)
    # 3) last meaningful tool observation (skip the terminate boilerplate)
    for msg in reversed(messages):
        if role_of(msg) == "tool":
            text = clean_observation(content_of(msg))
            if text and "interaction has been completed" not in text:
                return text
    # 4) trace: strip step scaffolding, then clean what remains
    lines = []
    for ln in fallback.splitlines():
        s = ln.strip()
        if s.startswith("Step ") and ": " in s:
            s = s.split(": ", 1)[1]
        if s.startswith("Observed output of cmd"):
            continue
        if "interaction has been completed" in s:
            continue
        if s:
            lines.append(s)
    cleaned = clean_observation("\n".join(lines).strip())
    return cleaned or fallback


_BANGLISH_WORDS = {
    "tumi", "tui", "ami", "amra", "ajke", "ajker", "kalke", "ekhon",
    "bolo", "bolte", "paro", "koro", "korbo", "korte", "hobe", "hoise",
    "keno", "kivabe", "kothay", "kemon", "ache", "nai", "ekta", "amar",
    "tomar", "amake", "tomake", "chai", "dao", "kharap", "valo", "bhalo",
    "kisu", "kisu", "kaj", "korta", "lagbe", "mane", "jano", "bolo",
}


def _wants_bengali(message: str) -> bool:
    if any("\u0980" <= ch <= "\u09ff" for ch in message or ""):
        return True
    import re

    words = set(re.findall(r"[a-z]+", (message or "").lower()))
    return bool(words & _BANGLISH_WORDS)


def _has_bengali(text: str) -> bool:
    return any("\u0980" <= ch <= "\u09ff" for ch in text or "")


def _looks_raw(text: str) -> bool:
    return any(
        marker in (text or "")
        for marker in (
            "Observed output of cmd",
            "interaction has been completed",
            "Step 1:",
            "Step 2:",
            "Step 3:",
        )
    )


async def _polish(agent, question: str, raw: str) -> str:
    """Final safety net: if the extracted answer is a raw tool trace or is
    in the wrong language, rewrite it once with the agent's own LLM.
    Any failure returns the original text — this can only help."""
    bengali = _wants_bengali(question)
    if not _looks_raw(raw) and not (bengali and not _has_bengali(raw)):
        return raw
    lang = (
        "Bengali (Bangla script)"
        if bengali
        else "the same language as the user's message"
    )
    prompt = (
        f"The user asked: {question}\n\n"
        f"An agent did the task and produced this raw result:\n{raw[:2000]}\n\n"
        f"Write the final answer for the user in {lang}. Keep it short, "
        "natural and in plain language. Use only facts from the raw result. "
        "Output ONLY the final answer text — no steps, no tool talk."
    )
    try:
        out = await agent.llm.ask(
            [{"role": "user", "content": prompt}], stream=False
        )
        out = (out or "").strip()
        if out:
            print("[webui] polish applied", flush=True)
            return out
    except Exception as exc:
        print(f"[webui] polish failed: {exc!r}", flush=True)
    return raw


# ---------------------------------------------------------------- voice input
def _transcribe_gemini(audio: bytes, mime: str) -> str:
    """Transcribe with his Gemini key via the native API (vision slot)."""
    import base64
    import urllib.request

    text = _read_config_text()
    key = _get_in_section(text, "llm.vision", "api_key")
    model = _get_in_section(text, "llm.vision", "model") or VISION_MODEL
    if not key:
        return ""
    body = json.dumps({"contents": [{"parts": [
        {"text": "Transcribe this speech exactly as spoken. The speaker may "
                 "speak Bengali, Banglish or English. Output ONLY the "
                 "transcription text, nothing else."},
        {"inlineData": {"mimeType": mime,
                        "data": base64.b64encode(audio).decode()}},
    ]}]}).encode()
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + model + ":generateContent",
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode())
    parts = data["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts).strip()


def _transcribe_groq(audio: bytes, mime: str) -> str:
    """Transcribe with Groq Whisper when a Groq key is saved (fast + free)."""
    import urllib.request
    import uuid

    key = _get_key("groq")
    if not key:
        return ""
    boundary = "----om" + uuid.uuid4().hex
    ext = "webm" if "webm" in mime else ("ogg" if "ogg" in mime else "m4a")
    body = b""
    for field, value in (("model", "whisper-large-v3-turbo"),
                         ("response_format", "json")):
        body += ("--" + boundary + "\r\n").encode()
        body += ('Content-Disposition: form-data; name="' + field
                 + '"\r\n\r\n' + value + "\r\n").encode()
    body += ("--" + boundary + "\r\n").encode()
    body += ('Content-Disposition: form-data; name="file"; filename="voice.'
             + ext + '"\r\nContent-Type: ' + mime + "\r\n\r\n").encode()
    body += audio + b"\r\n"
    body += ("--" + boundary + "--\r\n").encode()
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        data=body,
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return (json.loads(resp.read().decode()).get("text") or "").strip()


def _transcribe(audio: bytes, mime: str) -> str:
    mime = (mime or "audio/webm").split(";")[0].strip()
    if len(audio) < 800:  # too short to be speech
        return ""
    for fn in (_transcribe_groq, _transcribe_gemini):
        try:
            out = fn(audio, mime)
            if out:
                return out
        except Exception as exc:
            print(f"[webui] transcribe via {fn.__name__} failed: {exc!r}",
                  flush=True)
    return ""


async def _run_task(message: str) -> str:
    async with _agent_lock:
        agent = await _ensure_agent()
        try:
            start = len(agent.memory.messages)
        except Exception:
            start = 0
        wrapped = (
            message
            + "\n\n(Reply rules — follow these exactly: "
            "1) Write your final summary in the same language as my message: "
            "Bengali script -> Bengali; Banglish (Bengali written in Latin "
            "letters) -> Bengali in Bengali script; English -> English. "
            "2) Your name is OpenManus — if you introduce yourself, use your "
            "name. "
            "3) My timezone is Asia/Dhaka (UTC+6) — use it for dates and "
            "times. "
            "4) End with a short, clean summary in plain language — that "
            "summary is what I will see. "
            "5) Be fast: if my message is a simple question, answer it "
            "directly in one step without calling tools; always use the "
            "fewest steps possible — do not make me wait.)"
        )
        result = await agent.run(wrapped)
        try:
            total = len(agent.memory.messages)
            roles = [
                str(getattr(getattr(m, "role", ""), "value", getattr(m, "role", "")))
                for m in list(agent.memory.messages)[start:]
            ]
            print(f"[webui] run done: memory {start}->{total}, new roles={roles}", flush=True)
        except Exception as exc:
            print(f"[webui] memory inspect failed: {exc!r}", flush=True)
    if result is None:
        return "Task finished. (The agent ended without a written summary.)"
    text = str(result).strip()
    if not text:
        return "Task finished. (The agent ended without a written summary.)"
    answer = _final_answer(agent, text, start)
    return await _polish(agent, message, answer)


async def _reset_agent():
    global _agent
    async with _agent_lock:
        old, _agent = _agent, None
    if old is not None:
        try:
            await old.cleanup()
        except Exception:
            pass


def run_task(message: str, timeout: float = 1200.0) -> str:
    fut = asyncio.run_coroutine_threadsafe(_run_task(message), _loop)
    return fut.result(timeout=timeout)


def reset_agent() -> None:
    fut = asyncio.run_coroutine_threadsafe(_reset_agent(), _loop)
    fut.result(timeout=60)


def agent_ready() -> bool:
    return _agent is not None


# ---------------------------------------------------------------- web page
PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>OpenManus — Agent Chat</title>
<meta name="theme-color" content="#092742">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" type="image/png" href="/icons/icon-192.png">
<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="OpenManus">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;700&family=Inter:wght@500;600;700;800&family=Hind+Siliguri:wght@500;600;700&display=swap" rel="stylesheet">
<style>
  :root{
    --navy:#092742; --navy-deep:#051A2E; --navy-card:#0D3358;
    --white:#FEFFFA; --pear:#D2FF3A;
    --ink-on-pear:#0A2438;
    --glass:rgba(254,255,250,.07); --glass-line:rgba(254,255,250,.14);
  }
  *{margin:0;padding:0;box-sizing:border-box;-webkit-tap-highlight-color:transparent}
  html,body{height:100%}
  body{
    font-family:'Inter','Hind Siliguri',system-ui,sans-serif;
    background:var(--navy-deep); color:var(--white);
    overflow:hidden;
  }
  /* ambient background */
  .bg{position:fixed;inset:0;z-index:0;background:
    radial-gradient(120% 90% at 85% -10%, #11406E 0%, transparent 55%),
    radial-gradient(100% 80% at -10% 110%, #0B3050 0%, transparent 55%),
    linear-gradient(160deg, var(--navy) 0%, var(--navy-deep) 70%);}
  .glow{position:fixed;width:55vmax;height:55vmax;border-radius:50%;z-index:0;pointer-events:none;
    background:radial-gradient(circle, rgba(210,255,58,.16) 0%, transparent 62%);
    top:-22vmax;right:-16vmax;animation:drift 16s ease-in-out infinite alternate}
  .glow.g2{background:radial-gradient(circle, rgba(64,156,255,.13) 0%, transparent 62%);
    top:auto;right:auto;bottom:-26vmax;left:-18vmax;animation-duration:20s}
  @keyframes drift{from{transform:translate(0,0) scale(1)}to{transform:translate(-4vmax,3vmax) scale(1.08)}}
  @media (prefers-reduced-motion: reduce){.glow{animation:none}.msg{animation:none}}

  .app{position:relative;z-index:1;display:flex;flex-direction:column;height:100dvh;max-width:860px;margin:0 auto}

  /* header */
  header{display:flex;align-items:center;gap:12px;padding:14px 18px 12px;
    background:linear-gradient(180deg, rgba(5,26,46,.85), rgba(5,26,46,.55));
    backdrop-filter:blur(14px);border-bottom:1px solid var(--glass-line)}
  .logo{width:42px;height:42px;border-radius:13px;background:var(--white);display:grid;place-items:center;overflow:hidden;
    box-shadow:0 0 22px rgba(210,255,58,.45);flex:0 0 auto}
  .logo img{width:100%;height:100%;object-fit:cover;display:block}
  .brand{font-family:'Space Grotesk',sans-serif;font-weight:700;font-size:20px;letter-spacing:.14em;line-height:1}
  .brand small{display:block;font-family:'Inter',sans-serif;font-weight:600;font-size:10.5px;letter-spacing:.32em;color:rgba(254,255,250,.62);margin-top:5px}
  .spacer{flex:1}
  .pill{display:flex;align-items:center;gap:7px;font-size:11px;font-weight:700;letter-spacing:.12em;
    padding:7px 12px;border:1px solid var(--glass-line);border-radius:999px;background:var(--glass)}
  .dot{width:8px;height:8px;border-radius:50%;background:#FFB02E;box-shadow:0 0 10px #FFB02E}
  .dot.ready{background:var(--pear);box-shadow:0 0 10px var(--pear)}
  .dot.busy{background:#FF5D5D;box-shadow:0 0 10px #FF5D5D}
  .iconbtn{width:38px;height:38px;border-radius:12px;border:1px solid var(--glass-line);background:var(--glass);
    display:grid;place-items:center;cursor:pointer}
  .iconbtn svg{width:19px;height:19px;stroke:var(--white)}
  .iconbtn:active{transform:scale(.94)}

  /* chat */
  #chat{flex:1;overflow-y:auto;padding:20px 16px 10px;scroll-behavior:smooth}
  .hero{margin:8vh auto 0;max-width:520px;text-align:center;padding:0 8px}
  .hero h1{font-family:'Space Grotesk',sans-serif;font-weight:700;font-size:clamp(30px,7.4vw,46px);line-height:1.06;letter-spacing:-.01em}
  .hero h1 em{font-style:normal;color:var(--pear);text-shadow:0 0 26px rgba(210,255,58,.5)}
  .hero p{margin-top:12px;font-size:14.5px;font-weight:500;color:rgba(254,255,250,.72);line-height:1.55}
  .chips{display:flex;flex-wrap:wrap;gap:9px;justify-content:center;margin-top:22px}
  .chip{font-family:'Inter',sans-serif;font-size:12.5px;font-weight:700;color:var(--white);
    background:var(--glass);border:1px solid var(--glass-line);border-radius:999px;padding:9px 14px;cursor:pointer;transition:.18s}
  .chip:active{transform:scale(.96);border-color:var(--pear);color:var(--pear)}

  .msg{max-width:86%;padding:12px 15px;border-radius:20px;margin:10px 0;font-size:15px;line-height:1.6;
    font-weight:500;white-space:pre-wrap;word-break:break-word;animation:in .28s cubic-bezier(.2,.9,.3,1.2)}
  @keyframes in{from{opacity:0;transform:translateY(10px) scale(.98)}to{opacity:1;transform:none}}
  .msg.user{margin-left:auto;background:var(--pear);color:var(--ink-on-pear);font-weight:700;
    border-bottom-right-radius:7px;box-shadow:0 6px 24px rgba(210,255,58,.25)}
  .msg.agent{margin-right:auto;background:var(--glass);border:1px solid var(--glass-line);
    border-bottom-left-radius:7px;backdrop-filter:blur(8px)}
  .msg.error{border-color:rgba(255,93,93,.6);color:#FFD9D9}
  .msg .meta{display:block;margin-top:8px;font-size:10.5px;font-weight:700;letter-spacing:.14em;opacity:.55}
  .typing{display:inline-flex;gap:5px;align-items:center;padding:4px 2px}
  .typing i{width:7px;height:7px;border-radius:50%;background:var(--pear);animation:blink 1.1s infinite}
  .typing i:nth-child(2){animation-delay:.18s}.typing i:nth-child(3){animation-delay:.36s}
  @keyframes blink{0%,80%,100%{opacity:.25;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}
  .worklabel{font-size:11px;font-weight:700;letter-spacing:.16em;color:rgba(254,255,250,.65);margin-left:9px}

  /* composer */
  .composer{padding:10px 14px calc(12px + env(safe-area-inset-bottom));
    background:linear-gradient(0deg, rgba(5,26,46,.9), rgba(5,26,46,.45));backdrop-filter:blur(14px);border-top:1px solid var(--glass-line)}
  .box{display:flex;align-items:flex-end;gap:10px;background:rgba(254,255,250,.06);
    border:1px solid var(--glass-line);border-radius:24px;padding:8px 8px 8px 16px}
  .box:focus-within{border-color:rgba(210,255,58,.65);box-shadow:0 0 0 3px rgba(210,255,58,.12)}
  textarea{flex:1;background:none;border:none;outline:none;resize:none;color:var(--white);
    font-family:'Inter','Hind Siliguri',sans-serif;font-size:15.5px;font-weight:600;line-height:1.45;max-height:120px;padding:7px 0}
  textarea::placeholder{color:rgba(254,255,250,.42);font-weight:500}
  #send{width:46px;height:46px;border-radius:50%;border:none;background:var(--pear);cursor:pointer;flex:0 0 auto;
    display:grid;place-items:center;box-shadow:0 0 20px rgba(210,255,58,.45);transition:.15s}
  #send svg{width:21px;height:21px;stroke:var(--ink-on-pear)}
  #send:active{transform:scale(.92)}
  #send:disabled{opacity:.45;box-shadow:none}
  .hint{text-align:center;margin-top:9px;font-size:10.5px;font-weight:600;letter-spacing:.18em;color:rgba(254,255,250,.4)}
  /* tabs + connector hub */
  /* mic + chat history */
  #mic{flex:0 0 auto;width:46px;height:46px;border-radius:50%;border:1px solid rgba(254,255,250,.25);
    background:rgba(254,255,250,.06);color:var(--white);display:flex;align-items:center;justify-content:center;cursor:pointer}
  #mic svg{width:21px;height:21px;stroke:currentColor}
  #mic.live{background:#FF5470;border-color:#FF5470;color:#fff;animation:pulse 1.1s infinite}
  @keyframes pulse{0%{box-shadow:0 0 0 0 rgba(255,84,112,.5)}100%{box-shadow:0 0 0 13px rgba(255,84,112,0)}}
  #histPanel{margin:0 18px 10px;background:rgba(9,39,66,.94);border:1px solid rgba(254,255,250,.16);
    border-radius:16px;padding:12px;max-height:46vh;overflow-y:auto}
  #histPanel[hidden]{display:none}
  .histhead{display:flex;justify-content:space-between;align-items:center;font:800 12px 'Space Grotesk',sans-serif;
    letter-spacing:.16em;color:var(--pear);margin-bottom:8px}
  .hbtn{background:rgba(210,255,58,.14);color:var(--pear);border:1px solid rgba(210,255,58,.4);border-radius:999px;
    padding:5px 10px;font:700 10.5px 'Space Grotesk',sans-serif;letter-spacing:.08em;cursor:pointer;margin-left:6px}
  .histrow{display:flex;align-items:center;gap:8px;padding:9px 8px;border-radius:12px;cursor:pointer}
  .histrow.cur{background:rgba(210,255,58,.1)}
  .histmain{flex:1;min-width:0}
  .histmain b{display:block;color:var(--white);font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .histmain small{color:rgba(254,255,250,.45);font-size:11px;font-weight:600}
  .histdel{background:none;border:none;color:rgba(254,255,250,.45);font-size:14px;cursor:pointer;padding:4px 6px}
  .histempty{color:rgba(254,255,250,.5);font-weight:600;font-size:13px;margin:6px 2px}
  .tabs{display:flex;gap:8px;padding:2px 18px 10px}
  .tabbtn{flex:1;padding:9px 0;border-radius:999px;border:1px solid rgba(254,255,250,.18);
    background:rgba(254,255,250,.05);color:rgba(254,255,250,.65);font:700 12px 'Space Grotesk',sans-serif;
    letter-spacing:.14em;cursor:pointer}
  .tabbtn.on{background:var(--pear);color:var(--navy);border-color:var(--pear);box-shadow:0 4px 18px rgba(210,255,58,.35)}
  #hub{flex:1;overflow-y:auto;padding:6px 18px 30px}
  #hub[hidden]{display:none}
  .hubhead h2{font:800 24px 'Space Grotesk',sans-serif;color:var(--white);margin:6px 0 4px}
  .hubhead h2 em{font-style:normal;color:var(--pear)}
  .hubhead p{color:rgba(254,255,250,.55);font-size:13px;font-weight:500;margin:0 0 16px;line-height:1.5}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
  .card{background:rgba(254,255,250,.05);border:1px solid rgba(254,255,250,.12);border-radius:18px;padding:14px}
  .tile{width:40px;height:40px;border-radius:12px;background:linear-gradient(135deg,rgba(210,255,58,.25),rgba(210,255,58,.06));
    border:1px solid rgba(210,255,58,.35);color:var(--pear);display:flex;align-items:center;justify-content:center;
    font:800 14px 'Space Grotesk',sans-serif;margin-bottom:10px}
  .card h3{margin:0 0 3px;font:700 15px 'Space Grotesk',sans-serif;color:var(--white)}
  .card p{margin:0 0 12px;font-size:12px;line-height:1.45;color:rgba(254,255,250,.55);font-weight:500;min-height:34px}
  .st{font:700 9.5px 'Space Grotesk',sans-serif;letter-spacing:.12em;padding:4px 8px;border-radius:999px;
    background:rgba(254,255,250,.08);color:rgba(254,255,250,.55)}
  .st.on{background:rgba(210,255,58,.18);color:var(--pear)}
  .cbtn{margin-top:10px;width:100%;padding:9px 0;border-radius:12px;border:none;cursor:pointer;
    font:800 12.5px 'Space Grotesk',sans-serif;letter-spacing:.06em;background:var(--pear);color:var(--navy)}
  .cbtn.off{background:rgba(254,255,250,.1);color:rgba(254,255,250,.8);border:1px solid rgba(254,255,250,.2)}
  .cbtn:disabled{opacity:.4}
  .kform{margin-top:10px;display:none}
  .kform.open{display:block}
  .kform input,.cform input,.cform select,.cform textarea{width:100%;box-sizing:border-box;margin:0 0 8px;
    background:rgba(9,39,66,.6);border:1px solid rgba(254,255,250,.2);border-radius:10px;color:var(--white);
    padding:9px 10px;font:600 12.5px 'Inter',sans-serif}
  .custombox{margin-top:18px;background:rgba(254,255,250,.04);border:1px dashed rgba(210,255,58,.35);
    border-radius:18px;padding:16px}
  .custombox h3{margin:0 0 4px;font:800 16px 'Space Grotesk',sans-serif;color:var(--white)}
  .custombox p{margin:0 0 12px;font-size:12px;color:rgba(254,255,250,.55);font-weight:500;line-height:1.5}
  .toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(20px);opacity:0;pointer-events:none;
    background:var(--pear);color:var(--navy);font:800 13px 'Space Grotesk',sans-serif;padding:11px 18px;border-radius:999px;
    transition:.3s;z-index:50;box-shadow:0 10px 30px rgba(0,0,0,.4)}
  .toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
</style>
</head>
<body>
<div class="bg"></div><div class="glow"></div><div class="glow g2"></div>
<div class="app">
  <header>
    <div class="logo"><img src="/icons/icon-192.png" alt="OpenManus"></div>
    <div class="brand">OPENMANUS<small>AI AGENT · CODESPACES</small></div>
    <div class="spacer"></div>
    <div class="pill"><span class="dot" id="dot"></span><span id="status">STARTING</span></div>
    <button class="iconbtn" id="histbtn" title="Chat history" aria-label="Chat history">
      <svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h10"/></svg>
    </button>
    <button class="iconbtn" id="newchat" title="New chat" aria-label="New chat">
      <svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>
    </button>
  </header>

  <div id="histPanel" hidden>
    <div class="histhead"><span>CHATS</span><span>
      <button class="hbtn" id="histNew">+ NEW CHAT</button>
      <button class="hbtn" id="histClose">CLOSE</button></span>
    </div>
    <div id="histList"></div>
  </div>

  <div class="tabs">
    <button class="tabbtn on" id="tabChat">CHAT</button>
    <button class="tabbtn" id="tabHub">CONNECTORS</button>
    <button class="tabbtn" id="tabModel">MODEL</button>
  </div>

  <main id="chat">
    <div class="hero" id="hero">
      <h1>What should<br>we <em>get done?</em></h1>
      <p>Type a task below. OpenManus will plan it, run the steps itself — browser, code, files — and report back here.</p>
      <div class="chips">
        <button class="chip">What is today's date?</button>
        <button class="chip">Open example.com and read its heading</button>
        <button class="chip">Write 3 premium Bengali captions for a panjabi shop</button>
      </div>
    </div>
  </main>

  <section id="hub" hidden>
    <div class="hubhead">
      <h2>Connector <em>Hub</em></h2>
      <p>Turn a tool on and the agent restarts itself with it — a few seconds, then go back to Chat and just ask. Keys you enter stay inside this Codespace only.</p>
    </div>
    <div class="grid" id="grid"></div>
    <div class="custombox">
      <h3>+ Add custom connector</h3>
      <p>Any MCP server works. Stdio: a command like <b>uvx</b> or <b>npx</b> plus its package args. SSE: the server's URL. Keys go in Env, one per line, like API_KEY=abc123.</p>
      <div class="cform">
        <input id="cuName" placeholder="Name (e.g. Weather)">
        <select id="cuType"><option value="stdio">Stdio (command)</option><option value="sse">SSE (URL)</option></select>
        <input id="cuCommand" placeholder="Command — uvx / npx">
        <input id="cuArgs" placeholder="Args — e.g. -y some-mcp-package">
        <input id="cuUrl" placeholder="URL (SSE only)">
        <textarea id="cuEnv" rows="2" placeholder="Env keys, one per line: KEY=value"></textarea>
        <button class="cbtn" id="cuAdd">ADD &amp; CONNECT</button>
      </div>
    </div>
  </section>

  <section id="model" hidden>
    <div class="hubhead">
      <h2>AI <em>Model</em></h2>
      <p>Pick the brain yourself — no need to ask anyone. Every model has its own free quota, so when one runs out, switch to another and keep working. The agent restarts itself after a switch, back in a few seconds.</p>
    </div>
    <div class="grid" id="mgrid"></div>
    <div class="custombox">
      <h3>+ Use a custom model</h3>
      <p>Any other model from these providers works too — pick the provider, type the model name exactly, and add its key only if you have not saved it yet.</p>
      <div class="cform">
        <select id="cmProvider">
          <option value="gemini">Google Gemini</option>
          <option value="groq">Groq</option>
          <option value="openrouter">OpenRouter</option>
        </select>
        <input id="cmName" placeholder="Model name — e.g. openai/gpt-oss-120b">
        <input id="cmKey" type="password" placeholder="API key (only if not saved yet)">
        <button class="cbtn" id="cmUse">USE THIS MODEL</button>
      </div>
    </div>
  </section>

  <div class="composer">
    <div class="box">
      <button id="mic" aria-label="Voice input">
        <svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>
      </button>
      <textarea id="input" rows="1" placeholder="Give OpenManus a task..."></textarea>
      <button id="send" aria-label="Send">
        <svg viewBox="0 0 24 24" fill="none" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20V5M5.5 11.5L12 5l6.5 6.5"/></svg>
      </button>
    </div>
    <div class="hint" id="modelHint">FREE TIER · KEEP THIS TAB PRIVATE</div>
  </div>
</div>

<script>
const chat = document.getElementById('chat');
const hero = document.getElementById('hero');
const input = document.getElementById('input');
const sendBtn = document.getElementById('send');
const dot = document.getElementById('dot');
const statusEl = document.getElementById('status');
let busy = false, timer = null, startedAt = 0;

function setStatus(mode, text){ dot.className = 'dot' + (mode ? ' ' + mode : ''); statusEl.textContent = text; }
function scrollDown(){ chat.scrollTop = chat.scrollHeight; }
function addMsg(text, who, meta){
  if (hero) hero.style.display = 'none';
  const d = document.createElement('div');
  d.className = 'msg ' + who;
  d.textContent = text;
  if (meta){ const m = document.createElement('span'); m.className = 'meta'; m.textContent = meta; d.appendChild(m); }
  chat.appendChild(d); scrollDown();
  return d;
}
let chats = [];
let curId = null;
function persist(){ try{ localStorage.setItem('om_chats', JSON.stringify(chats.slice(0, 30))); localStorage.setItem('om_cur', curId || ''); }catch(e){} }
function curChat(){ return chats.find(c => c.id === curId); }
function collectMsgs(){ return [...chat.querySelectorAll('.msg')].map(m => ({t: m.childNodes[0].textContent, w: m.classList.contains('user') ? 'user' : 'agent'})); }
function save(){
  const c = curChat(); if (!c) return;
  c.messages = collectMsgs().slice(-80);
  c.updated = Date.now();
  if (!c.title){ const first = c.messages.find(m => m.w === 'user'); if (first) c.title = first.t.slice(0, 42); }
  persist();
}
function startChat(){
  curId = 'c' + Date.now();
  chats.unshift({id: curId, title: '', updated: Date.now(), messages: []});
  chat.querySelectorAll('.msg').forEach(m => m.remove());
  if (hero) hero.style.display = '';
  persist();
}
function openChat(id){
  const c = chats.find(x => x.id === id); if (!c) return;
  curId = id;
  chat.querySelectorAll('.msg').forEach(m => m.remove());
  if (hero) hero.style.display = c.messages.length ? 'none' : '';
  c.messages.forEach(it => addMsg(it.t, it.w));
  persist();
}
function load(){
  try{ chats = JSON.parse(localStorage.getItem('om_chats') || '[]'); }catch(e){ chats = []; }
  if (!chats.length){
    try{ const old = JSON.parse(localStorage.getItem('om_chat') || '[]');
      if (old.length) chats = [{id: 'c' + Date.now(), title: '', updated: Date.now(), messages: old}]; }catch(e){}
  }
  const saved = localStorage.getItem('om_cur');
  if (chats.length && chats.some(c => c.id === saved)) openChat(saved);
  else if (chats.length) openChat(chats[0].id);
  else startChat();
  if (curChat() && curChat().messages.length) setStatus('ready', 'READY');
}
async function pollStatus(){
  try{
    const r = await fetch('/status'); const s = await r.json();
    if (!busy) setStatus(s.agent_ready ? 'ready' : '', s.agent_ready ? 'READY' : 'STANDBY');
  }catch(e){ if (!busy) setStatus('', 'OFFLINE'); }
}
setInterval(pollStatus, 8000); pollStatus(); load();

document.querySelectorAll('.chip').forEach(c => c.addEventListener('click', () => { input.value = c.textContent; autoGrow(); input.focus(); }));
function autoGrow(){ input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 120) + 'px'; }
input.addEventListener('input', autoGrow);
input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey){ e.preventDefault(); send(); } });
sendBtn.addEventListener('click', send);
const histPanel = document.getElementById('histPanel');
const histList = document.getElementById('histList');
function hideHist(){ histPanel.hidden = true; }
function renderHist(){
  histList.innerHTML = '';
  if (!chats.length){ histList.innerHTML = '<p class="histempty">No chats yet.</p>'; return; }
  chats.forEach(c => {
    const row = document.createElement('div'); row.className = 'histrow' + (c.id === curId ? ' cur' : '');
    const main = document.createElement('div'); main.className = 'histmain';
    const b = document.createElement('b'); b.textContent = c.title || 'New chat';
    const sm = document.createElement('small');
    sm.textContent = new Date(c.updated).toLocaleString([], {day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit'});
    main.appendChild(b); main.appendChild(sm);
    main.addEventListener('click', async () => {
      if (c.id !== curId){ save(); try{ await fetch('/reset', {method: 'POST'}); }catch(e){} openChat(c.id); }
      hideHist();
    });
    const del = document.createElement('button'); del.className = 'histdel'; del.textContent = '✕';
    del.addEventListener('click', async (e) => {
      e.stopPropagation();
      chats = chats.filter(x => x.id !== c.id);
      if (c.id === curId){
        try{ await fetch('/reset', {method: 'POST'}); }catch(e){}
        if (chats.length) openChat(chats[0].id); else startChat();
      }
      persist(); renderHist();
    });
    row.appendChild(main); row.appendChild(del);
    histList.appendChild(row);
  });
}
async function freshChat(){
  if (busy) return;
  save();
  try{ await fetch('/reset', {method: 'POST'}); }catch(e){}
  startChat(); hideHist(); input.focus();
}
document.getElementById('newchat').addEventListener('click', freshChat);
document.getElementById('histNew').addEventListener('click', freshChat);
document.getElementById('histbtn').addEventListener('click', () => { save(); renderHist(); histPanel.hidden = false; });
document.getElementById('histClose').addEventListener('click', hideHist);

// ---- voice input: live speech recognition where it works (Chrome);
// otherwise record the audio and let the server transcribe it (app-safe)
const micBtn = document.getElementById('mic');
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec = null, listening = false, useRecorder = !SR;
let mediaRec = null, chunks = [], micStream = null;

function micOff(){ listening = false; micBtn.classList.remove('live'); }
function micOn(){ listening = true; micBtn.classList.add('live'); setStatus('busy', 'LISTENING — TAP MIC TO STOP'); }
function stopStream(){ if (micStream){ micStream.getTracks().forEach(t => t.stop()); micStream = null; } }

if (SR){
  rec = new SR();
  rec.lang = 'bn-BD';
  rec.interimResults = true;
  rec.continuous = false;
  rec.onresult = (e) => {
    let txt = '';
    for (const r of e.results) txt += r[0].transcript;
    input.value = txt; autoGrow();
  };
  rec.onend = () => micOff();
  rec.onerror = (e) => {
    micOff();
    if (e.error !== 'aborted' && e.error !== 'no-speech'){
      useRecorder = true;  // live recognition is blocked here — record instead
      startRecording();
    }
  };
}

async function startRecording(){
  try{
    micStream = await navigator.mediaDevices.getUserMedia({audio: true});
  }catch(e){
    setStatus('', 'MIC PERMISSION NEEDED — ALLOW IT AND TRY AGAIN');
    return;
  }
  chunks = [];
  try{ mediaRec = new MediaRecorder(micStream); }
  catch(e){ stopStream(); setStatus('', 'VOICE NOT SUPPORTED HERE — USE KEYBOARD MIC'); return; }
  mediaRec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
  mediaRec.onstop = async () => {
    stopStream(); micOff();
    const blob = new Blob(chunks, {type: mediaRec.mimeType || 'audio/webm'});
    if (blob.size < 800){ setStatus('ready', 'READY'); return; }
    setStatus('busy', 'WRITING WHAT YOU SAID…');
    try{
      const r = await fetch('/transcribe', {method: 'POST', headers: {'Content-Type': blob.type}, body: blob});
      const d = await r.json();
      if (d.text){
        input.value = (input.value ? input.value.replace(/\s+$/, '') + ' ' : '') + d.text;
        autoGrow(); setStatus('ready', 'READY');
      } else setStatus('', 'COULD NOT HEAR THAT — TRY AGAIN OR USE KEYBOARD MIC');
    }catch(e){ setStatus('', 'VOICE FAILED — USE KEYBOARD MIC'); }
  };
  mediaRec.start(); micOn();
}

micBtn.addEventListener('click', () => {
  if (listening){
    if (mediaRec && mediaRec.state === 'recording'){ try{ mediaRec.stop(); }catch(e){} }
    else if (rec){ try{ rec.stop(); }catch(e){} }
    micOff(); return;
  }
  if (useRecorder){ startRecording(); return; }
  try{ rec.start(); micOn(); }catch(e){ useRecorder = true; startRecording(); }
});

async function send(){
  const text = input.value.trim();
  if (!text || busy) return;
  busy = true; sendBtn.disabled = true;
  addMsg(text, 'user'); save();
  input.value = ''; autoGrow();
  setStatus('busy', 'WORKING');
  const bubble = addMsg('', 'agent');
  bubble.innerHTML = '<span class="typing"><i></i><i></i><i></i></span><span class="worklabel">WORKING · 0s</span>';
  startedAt = Date.now();
  timer = setInterval(() => {
    const s = Math.floor((Date.now() - startedAt) / 1000);
    const lbl = bubble.querySelector('.worklabel');
    if (lbl) lbl.textContent = 'WORKING · ' + s + 's';
    scrollDown();
  }, 500);
  try{
    const r = await fetch('/chat', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({message: text})});
    const data = await r.json();
    const secs = Math.max(1, Math.round((Date.now() - startedAt) / 1000));
    if (data.reply){ bubble.textContent = data.reply; const m = document.createElement('span'); m.className='meta'; m.textContent = 'DONE IN ' + secs + 's'; bubble.appendChild(m); }
    else { bubble.textContent = data.error || 'Something went wrong. Try again.'; bubble.classList.add('error'); }
  }catch(e){
    bubble.textContent = 'Connection problem — is the Codespace still running? Wake it and try again.';
    bubble.classList.add('error');
  }
  clearInterval(timer);
  busy = false; sendBtn.disabled = false;
  setStatus('ready', 'READY'); save(); scrollDown();
}

// ---- views + connector hub ----
const hubEl = document.getElementById('hub');
const composerEl = document.querySelector('.composer');
const tabChat = document.getElementById('tabChat');
const tabHub = document.getElementById('tabHub');
const grid = document.getElementById('grid');
const toastEl = document.createElement('div'); toastEl.className = 'toast'; document.body.appendChild(toastEl);
function toast(msg){ toastEl.textContent = msg; toastEl.classList.add('show'); setTimeout(() => toastEl.classList.remove('show'), 3400); }
const modelEl = document.getElementById('model');
const tabModel = document.getElementById('tabModel');
function showView(v){
  const hub = v === 'hub', model = v === 'model';
  hubEl.hidden = !hub;
  modelEl.hidden = !model;
  chat.style.display = (hub || model) ? 'none' : '';
  composerEl.style.display = (hub || model) ? 'none' : '';
  tabChat.classList.toggle('on', !hub && !model);
  tabHub.classList.toggle('on', hub);
  tabModel.classList.toggle('on', model);
  if (hub) loadHub();
  if (model) loadModels();
}
tabChat.addEventListener('click', () => showView('chat'));
tabHub.addEventListener('click', () => showView('hub'));
tabModel.addEventListener('click', () => showView('model'));

async function selectModel(body){
  const r = await fetch('/api/models/select', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
  const d = await r.json();
  if (!r.ok){ toast(d.error || 'Could not switch the model.'); return; }
  toast('Model switched — the agent is restarting. Back in a few seconds…');
  setTimeout(() => location.reload(), 5000);
}

function modelCard(m){
  const card = document.createElement('div'); card.className = 'card';
  card.innerHTML = '<div class="tile">AI</div><h3>' + m.name + '</h3><p>' + (m.blurb || '') + '</p>' +
    '<span class="st' + (m.active ? ' on' : '') + '">' + (m.active ? 'ACTIVE NOW' : m.provider.toUpperCase()) + '</span>';
  if (m.active) return card;
  const form = document.createElement('div'); form.className = 'kform';
  const inp = document.createElement('input');
  inp.type = 'password'; inp.placeholder = m.provider + ' API key — stays in this Codespace only';
  form.appendChild(inp); card.appendChild(form);
  const btn = document.createElement('button'); btn.className = 'cbtn';
  btn.textContent = (m.needs_key && !m.has_key) ? 'SAVE KEY & USE' : 'USE THIS MODEL';
  btn.addEventListener('click', () => {
    if (m.needs_key && !m.has_key && !form.classList.contains('open')){
      form.classList.add('open'); inp.focus(); return;
    }
    selectModel({id: m.id, key: inp.value.trim()});
  });
  card.appendChild(btn);
  if (m.needs_key && m.has_key){
    const upd = document.createElement('button'); upd.className = 'cbtn off'; upd.textContent = 'UPDATE KEY';
    upd.addEventListener('click', () => { form.classList.add('open'); btn.textContent = 'SAVE KEY & USE'; inp.focus(); });
    card.appendChild(upd);
  }
  return card;
}

async function loadModels(){
  const g = document.getElementById('mgrid'); g.innerHTML = '';
  try{
    const r = await fetch('/api/models'); const d = await r.json();
    document.getElementById('modelHint').textContent = (d.current || '').toUpperCase() + ' · FREE TIER · KEEP THIS TAB PRIVATE';
    d.profiles.forEach(m => g.appendChild(modelCard(m)));
    const known = d.profiles.some(m => m.active);
    if (d.current && !known){
      g.appendChild(modelCard({name: d.current, provider: 'Custom', blurb: 'Your custom model', active: true, needs_key: false, has_key: true}));
    }
  }catch(e){
    g.innerHTML = '<p style="color:rgba(254,255,250,.6);font-weight:600">Could not load models — is the server running?</p>';
  }
}

document.getElementById('cmUse').addEventListener('click', () => {
  const model = document.getElementById('cmName').value.trim();
  if (!model){ toast('Type a model name first.'); return; }
  selectModel({id: 'custom', key: document.getElementById('cmKey').value.trim(),
    custom: {provider: document.getElementById('cmProvider').value, model: model}});
});

fetch('/api/models').then(r => r.json()).then(d => {
  if (d.current) document.getElementById('modelHint').textContent = d.current.toUpperCase() + ' · FREE TIER · KEEP THIS TAB PRIVATE';
}).catch(() => {});

async function apiToggle(id, enabled, fields){
  const r = await fetch('/api/connectors/toggle', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: id, enabled: enabled, fields: fields || {}})});
  const d = await r.json();
  if (!r.ok){ toast(d.error || 'Could not change that connector.'); return; }
  toast('Saved — the agent is restarting. Back in a few seconds…');
  setTimeout(() => location.reload(), 5000);
}

function cardEl(item, isCustom){
  const card = document.createElement('div'); card.className = 'card';
  const st = item.tier === 'soon' ? '<span class="st">COMING NEXT</span>'
    : '<span class="st' + (item.enabled ? ' on' : '') + '">' + (item.enabled ? 'CONNECTED' : 'NOT CONNECTED') + '</span>';
  card.innerHTML = '<div class="tile">' + item.mono + '</div><h3>' + item.name + '</h3><p>' + (item.blurb || '') + '</p>' + st;
  if (item.tier === 'soon'){
    const n = document.createElement('p'); n.textContent = item.note || ''; n.style.minHeight = '0'; n.style.marginTop = '8px';
    card.appendChild(n); return card;
  }
  const form = document.createElement('div'); form.className = 'kform';
  if (!item.enabled && item.fields){
    item.fields.forEach(f => {
      const inp = document.createElement('input');
      inp.type = 'password'; inp.placeholder = f.label; inp.dataset.env = f.env;
      form.appendChild(inp);
    });
    card.appendChild(form);
  }
  const btn = document.createElement('button'); btn.className = 'cbtn' + (item.enabled ? ' off' : '');
  btn.textContent = item.enabled ? 'DISCONNECT' : 'CONNECT';
  btn.addEventListener('click', () => {
    if (item.enabled){ apiToggle(item.id, false); return; }
    if (item.fields && !form.classList.contains('open')){ form.classList.add('open'); btn.textContent = 'CONNECT NOW'; btn.scrollIntoView({block:'nearest'}); return; }
    const fields = {};
    form.querySelectorAll('input').forEach(i => fields[i.dataset.env] = i.value);
    apiToggle(item.id, true, fields);
  });
  card.appendChild(btn);
  if (isCustom){
    const del = document.createElement('button'); del.className = 'cbtn off'; del.textContent = 'DELETE';
    del.addEventListener('click', async () => {
      await fetch('/api/connectors/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: item.id})});
      toast('Deleted — the agent is restarting…'); setTimeout(() => location.reload(), 5000);
    });
    card.appendChild(del);
  }
  return card;
}

async function loadHub(){
  grid.innerHTML = '';
  try{
    const r = await fetch('/api/connectors'); const d = await r.json();
    d.templates.forEach(t => grid.appendChild(cardEl(t, false)));
    d.custom.forEach(c => grid.appendChild(cardEl({id: c.id, name: c.name, mono: 'CU', blurb: 'Your custom connector', tier: 'custom', enabled: c.enabled}, true)));
  }catch(e){
    grid.innerHTML = '<p style="color:rgba(254,255,250,.6);font-weight:600">Could not load connectors — is the server running?</p>';
  }
}

document.getElementById('cuAdd').addEventListener('click', async () => {
  const body = {
    name: document.getElementById('cuName').value,
    type: document.getElementById('cuType').value,
    command: document.getElementById('cuCommand').value,
    args: document.getElementById('cuArgs').value,
    url: document.getElementById('cuUrl').value,
    env: document.getElementById('cuEnv').value
  };
  const r = await fetch('/api/connectors/custom', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
  const d = await r.json();
  if (!r.ok){ toast(d.error || 'Could not add that connector.'); return; }
  toast('Added — the agent is restarting…'); setTimeout(() => location.reload(), 5000);
});
</script>
</body>
</html>
"""

# ---------------------------------------------------------------- connector hub
CONFIG_PATH = os.path.join(BASE_DIR, "config", "config.toml")
CUSTOM_PATH = os.path.join(BASE_DIR, "connectors-custom.json")

TEMPLATES = [
    {"id": "fetch", "name": "Web Fetch", "mono": "FE", "tier": "oneclick",
     "blurb": "Read any webpage as clean text", "command": "uvx",
     "args": ["mcp-server-fetch"]},
    {"id": "time", "name": "World Time", "mono": "TI", "tier": "oneclick",
     "blurb": "Current time & timezone conversion anywhere", "command": "uvx",
     "args": ["mcp-server-time"]},
    {"id": "memory", "name": "Memory", "mono": "ME", "tier": "oneclick",
     "blurb": "A long-term memory the agent can save & recall",
     "command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"],
     "static_env": {"MEMORY_FILE_PATH": os.path.join(BASE_DIR, "agent-memory.json")}},
    {"id": "filesystem", "name": "Files", "mono": "FI", "tier": "oneclick",
     "blurb": "Read & write files inside this workspace", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-filesystem", BASE_DIR]},
    {"id": "thinking", "name": "Deep Thinking", "mono": "TH", "tier": "oneclick",
     "blurb": "Step-by-step reasoning for hard problems", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"]},
    {"id": "brave", "name": "Brave Search", "mono": "BR", "tier": "key",
     "blurb": "Real web search results", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-brave-search"],
     "fields": [{"env": "BRAVE_API_KEY", "label": "Brave Search API key"}]},
    {"id": "github", "name": "GitHub", "mono": "GH", "tier": "key",
     "blurb": "Repos, issues & code in your GitHub account", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-github"],
     "fields": [{"env": "GITHUB_PERSONAL_ACCESS_TOKEN", "label": "GitHub token"}]},
    {"id": "notion", "name": "Notion", "mono": "NO", "tier": "key",
     "blurb": "Search & edit your Notion pages", "command": "npx",
     "args": ["-y", "@notionhq/notion-mcp-server"],
     "fields": [{"env": "__NOTION_TOKEN__", "label": "Notion integration token"}]},
    {"id": "slack", "name": "Slack", "mono": "SL", "tier": "key",
     "blurb": "Read & post in your Slack workspace", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-slack"],
     "fields": [{"env": "SLACK_BOT_TOKEN", "label": "Slack bot token"},
                {"env": "SLACK_TEAM_ID", "label": "Slack team ID"}]},
    {"id": "gmaps", "name": "Google Maps", "mono": "MP", "tier": "key",
     "blurb": "Places, addresses & distances", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-google-maps"],
     "fields": [{"env": "GOOGLE_MAPS_API_KEY", "label": "Google Maps API key"}]},
    {"id": "gmail", "name": "Gmail", "mono": "GM", "tier": "soon",
     "blurb": "Read & send email",
     "note": "Needs a one-time Google sign-in setup — coming next"},
    {"id": "gcal", "name": "Google Calendar", "mono": "GC", "tier": "soon",
     "blurb": "See & create calendar events",
     "note": "Needs a one-time Google sign-in setup — coming next"},
    {"id": "gdrive", "name": "Google Drive", "mono": "GD", "tier": "soon",
     "blurb": "Files & documents in your Drive",
     "note": "Needs a one-time Google sign-in setup — coming next"},
]
TPL_BY_ID = {t["id"]: t for t in TEMPLATES}


def _read_config_text():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _hub_enabled_ids():
    return set(re.findall(r"# --- hub:([A-Za-z0-9_-]+) ---", _read_config_text()))


def _toml_str(s):
    return json.dumps(str(s))


def _set_server(server_id, cfg):
    text = _read_config_text()
    text = re.sub(
        r"# --- hub:" + re.escape(server_id) + r" ---\n.*?# --- /hub:"
        + re.escape(server_id) + r" ---\n?",
        "", text, flags=re.S)
    if cfg is not None:
        if text and not text.endswith("\n"):
            text += "\n"
        lines = [f"# --- hub:{server_id} ---", f"[mcp.servers.{server_id}]",
                 f'type = "{cfg["type"]}"']
        if cfg.get("url"):
            lines.append(f"url = {_toml_str(cfg['url'])}")
        if cfg.get("command"):
            lines.append(f"command = {_toml_str(cfg['command'])}")
        if cfg.get("args"):
            lines.append("args = [" + ", ".join(_toml_str(a) for a in cfg["args"]) + "]")
        lines.append(f"# --- /hub:{server_id} ---")
        text += "\n".join(lines) + "\n"
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        fh.write(text)


def _build_cfg(tpl, fields):
    env = dict(tpl.get("static_env") or {})
    for f in tpl.get("fields", []):
        v = (fields.get(f["env"]) or "").strip()
        if not v:
            return None
        if f["env"] == "__NOTION_TOKEN__":
            env["OPENAPI_MCP_HEADERS"] = json.dumps(
                {"Authorization": "Bearer " + v, "Notion-Version": "2022-06-28"})
        else:
            env[f["env"]] = v
    args = list(tpl.get("args") or [])
    if env:
        env_args = [f"{k}={v}" for k, v in env.items()]
        return {"type": "stdio", "command": "env",
                "args": env_args + [tpl["command"]] + args}
    return {"type": "stdio", "command": tpl["command"], "args": args}


def _load_customs():
    try:
        with open(CUSTOM_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _save_customs(data):
    with open(CUSTOM_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)


def _schedule_restart():
    def _go():
        try:
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])
        except Exception:
            os._exit(0)
    threading.Timer(0.8, _go).start()


def _connectors_payload():
    enabled = _hub_enabled_ids()
    templates = []
    for t in TEMPLATES:
        item = {k: t[k] for k in ("id", "name", "mono", "blurb", "tier")}
        if t.get("note"):
            item["note"] = t["note"]
        if t.get("fields"):
            item["fields"] = t["fields"]
        item["enabled"] = t["id"] in enabled
        templates.append(item)
    customs = [{"id": cid, "name": d.get("name", cid), "enabled": cid in enabled}
               for cid, d in _load_customs().items()]
    return {"templates": templates, "custom": customs}


# ---------------------------------------------------------------- model picker
# Provider profiles: the owner switches the agent's brain himself from the
# MODEL tab. Ordered his way: good + free + less busy first. Three free
# providers (no card anywhere): Google Gemini (his setup key), Groq and
# OpenRouter (keys he pastes into the cards; they live ONLY in
# provider-keys.json inside this Codespace and in config.toml).
KEYS_PATH = os.path.join(BASE_DIR, "provider-keys.json")
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"
VISION_MODEL = "gemini-3.5-flash-lite"  # vision always stays on Gemini

PROFILES = [
    {"id": "gemini-lite", "provider": "Google Gemini", "key": "gemini",
     "name": "Gemini 3.5 Flash-Lite", "model": "gemini-3.5-flash-lite",
     "base_url": GEMINI_BASE,
     "blurb": "Fastest replies · its own free quota · best for everyday work"},
    {"id": "gemini-flash", "provider": "Google Gemini", "key": "gemini",
     "name": "Gemini 3.5 Flash", "model": "gemini-3.5-flash",
     "base_url": GEMINI_BASE,
     "blurb": "Best balance of quality and speed · the owner's pick"},
    {"id": "gemini-38", "provider": "Google Gemini", "key": "gemini",
     "name": "Gemini 3.8 Flash", "model": "gemini-3.8-flash",
     "base_url": GEMINI_BASE,
     "blurb": "Strong backup · slower — use it when the others are busy or out of quota"},
    {"id": "groq-oss", "provider": "Groq", "key": "groq",
     "name": "Groq · GPT-OSS 120B", "model": "openai/gpt-oss-120b",
     "base_url": "https://api.groq.com/openai/v1",
     "blurb": "Very strong + extremely fast · free · 1,000 requests a day · no card"},
    {"id": "groq-llama", "provider": "Groq", "key": "groq",
     "name": "Groq · Llama 3.3 70B", "model": "llama-3.3-70b-versatile",
     "base_url": "https://api.groq.com/openai/v1",
     "blurb": "Fast all-rounder · free · 1,000 requests a day · no card"},
    {"id": "or-deepseek", "provider": "OpenRouter", "key": "openrouter",
     "name": "OpenRouter · DeepSeek V3", "model": "deepseek/deepseek-chat-v3-0324:free",
     "base_url": "https://openrouter.ai/api/v1",
     "blurb": "Strong reasoning and tool use · free tier · no card"},
    {"id": "or-llama", "provider": "OpenRouter", "key": "openrouter",
     "name": "OpenRouter · Llama 3.3 70B", "model": "meta-llama/llama-3.3-70b-instruct:free",
     "base_url": "https://openrouter.ai/api/v1",
     "blurb": "Reliable all-rounder · free tier · no card"},
]
PROFILE_BY_ID = {p["id"]: p for p in PROFILES}
PROVIDER_NAMES = {"gemini": "Google Gemini", "groq": "Groq",
                  "openrouter": "OpenRouter"}
PROVIDER_BASE = {"gemini": GEMINI_BASE,
                 "groq": "https://api.groq.com/openai/v1",
                 "openrouter": "https://openrouter.ai/api/v1"}


def _load_keys():
    try:
        with open(KEYS_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _save_keys(data):
    with open(KEYS_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    try:
        os.chmod(KEYS_PATH, 0o600)
    except Exception:
        pass


def _section_span(text, header):
    m = re.search(r"(?m)^\[" + re.escape(header) + r"\][ \t]*$", text)
    if not m:
        return None
    start = m.end()
    nxt = re.search(r"(?m)^\[", text[start:])
    return (start, start + nxt.start()) if nxt else (start, len(text))


def _get_in_section(text, header, key):
    span = _section_span(text, header)
    if not span:
        return ""
    m = re.search(r'(?m)^' + key + r'\s*=\s*"([^"]*)"', text[span[0]:span[1]])
    return m.group(1) if m else ""


def _set_in_section(text, header, key, value):
    span = _section_span(text, header)
    if not span:
        return text, 0
    s, e = span
    body = text[s:e]
    new_body, n = re.subn(r"(?m)^" + key + r'\s*=\s*"[^"]*"',
                          key + ' = "' + value + '"', body)
    if n == 0:
        new_body = "\n" + key + ' = "' + value + '"' + body
        n = 1
    return text[:s] + new_body + text[e:], n


def _get_key(slot):
    keys = _load_keys()
    if keys.get(slot):
        return keys[slot]
    if slot == "gemini":
        # seed from the live config — the key he pasted at setup time
        text = _read_config_text()
        if _get_in_section(text, "llm", "base_url") == GEMINI_BASE:
            k = _get_in_section(text, "llm", "api_key")
            if k and k != "YOUR_GEMINI_API_KEY":
                keys["gemini"] = k
                _save_keys(keys)
                return k
    return ""


def _apply_profile(profile, key_value):
    # capture (and if needed, seed) the Gemini key BEFORE overwriting [llm],
    # or switching away from Gemini would lose it
    gem = _get_key("gemini")
    text = _read_config_text()
    for k, v in (("model", profile["model"]),
                 ("base_url", profile["base_url"]),
                 ("api_key", key_value)):
        text, _ = _set_in_section(text, "llm", k, v)
    if gem:  # vision stays on Gemini whatever the main brain is
        for k, v in (("model", VISION_MODEL),
                     ("base_url", GEMINI_BASE),
                     ("api_key", gem)):
            text, _ = _set_in_section(text, "llm.vision", k, v)
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        fh.write(text)
    return True


def _models_payload():
    text = _read_config_text()
    cur_model = _get_in_section(text, "llm", "model")
    cur_base = _get_in_section(text, "llm", "base_url")
    profiles = []
    for p in PROFILES:
        profiles.append({
            "id": p["id"], "name": p["name"], "provider": p["provider"],
            "blurb": p["blurb"],
            "active": p["model"] == cur_model and p["base_url"] == cur_base,
            "needs_key": p["key"] != "gemini",
            "has_key": bool(_get_key(p["key"])),
        })
    return {"current": cur_model, "profiles": profiles,
            "providers": [{"slot": s, "name": n,
                           "has_key": bool(_get_key(s))}
                          for s, n in PROVIDER_NAMES.items()]}


# ---------------------------------------------------------------- http server
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # quiet
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif self.path == "/manifest.webmanifest":
            try:
                with open(os.path.join(BASE_DIR, "manifest.webmanifest"), "rb") as fh:
                    self._send(200, fh.read(), "application/manifest+json")
            except OSError:
                self._send(404, json.dumps({"error": "no manifest"}))
        elif self.path.startswith("/icons/"):
            name = os.path.basename(self.path)
            fpath = os.path.join(ICONS_DIR, name)
            if name.endswith(".png") and os.path.isfile(fpath):
                with open(fpath, "rb") as fh:
                    self._send(200, fh.read(), "image/png")
            else:
                self._send(404, json.dumps({"error": "no icon"}))
        elif self.path == "/status":
            self._send(200, json.dumps({"ok": True, "agent_ready": agent_ready(), "busy": _run_lock.locked()}))
        elif self.path == "/api/connectors":
            self._send(200, json.dumps(_connectors_payload()))
        elif self.path == "/api/models":
            self._send(200, json.dumps(_models_payload()))
        elif self.path == "/health":
            self._send(200, json.dumps({"ok": True}))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            payload = {}
        if self.path == "/transcribe":
            ctype = (self.headers.get("Content-Type") or "audio/webm")
            if not ctype.startswith("audio/") or not (800 <= length <= 12 * 1024 * 1024):
                self._send(400, json.dumps({"error": "Bad audio."}))
                return
            self._send(200, json.dumps({"text": _transcribe(raw, ctype)}))
            return
        if self.path == "/chat":
            message = (payload.get("message") or "").strip()
            if not message:
                self._send(400, json.dumps({"error": "Empty message."}))
                return
            if not _run_lock.acquire(blocking=False):
                self._send(409, json.dumps({"error": "OpenManus is still working on the previous task. Wait for it to finish."}))
                return
            try:
                reply = run_task(message)
                self._send(200, json.dumps({"reply": reply}))
            except Exception as exc:  # surface a clean error to the page
                self._send(200, json.dumps({"error": f"Agent error: {exc}"[:600]}))
            finally:
                _run_lock.release()
        elif self.path == "/reset":
            try:
                reset_agent()
            except Exception:
                pass
            self._send(200, json.dumps({"ok": True}))
        elif self.path == "/api/connectors/toggle":
            cid = (payload.get("id") or "").strip()
            want = bool(payload.get("enabled"))
            fields = payload.get("fields") or {}
            cfg = None
            if want:
                if cid in TPL_BY_ID:
                    cfg = _build_cfg(TPL_BY_ID[cid], fields)
                    if cfg is None:
                        self._send(400, json.dumps({"error": "Fill in every key field first."}))
                        return
                else:
                    customs = _load_customs()
                    if cid not in customs:
                        self._send(404, json.dumps({"error": "Unknown connector."}))
                        return
                    cfg = customs[cid]["cfg"]
            elif cid not in TPL_BY_ID and cid not in _load_customs():
                self._send(404, json.dumps({"error": "Unknown connector."}))
                return
            _set_server(cid, cfg)
            _schedule_restart()
            self._send(200, json.dumps({"ok": True, "restarting": True}))
        elif self.path == "/api/connectors/custom":
            name = (payload.get("name") or "").strip()
            ctype = (payload.get("type") or "stdio").strip()
            if not name:
                self._send(400, json.dumps({"error": "Give the connector a name."}))
                return
            env = {}
            for line in (payload.get("env") or "").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip():
                        env[k.strip()] = v.strip()
            if ctype == "sse":
                url = (payload.get("url") or "").strip()
                if not url:
                    self._send(400, json.dumps({"error": "An SSE connector needs its URL."}))
                    return
                cfg = {"type": "sse", "url": url}
            else:
                command = (payload.get("command") or "").strip()
                args = (payload.get("args") or "").split()
                if not command:
                    self._send(400, json.dumps({"error": "A connector needs a command (e.g. uvx or npx)."}))
                    return
                if env:
                    cfg = {"type": "stdio", "command": "env",
                           "args": [f"{k}={v}" for k, v in env.items()] + [command] + args}
                else:
                    cfg = {"type": "stdio", "command": command, "args": args}
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "connector"
            cid = "custom-" + slug
            customs = _load_customs()
            customs[cid] = {"name": name, "cfg": cfg}
            _save_customs(customs)
            _set_server(cid, cfg)
            _schedule_restart()
            self._send(200, json.dumps({"ok": True, "restarting": True, "id": cid}))
        elif self.path == "/api/connectors/delete":
            cid = (payload.get("id") or "").strip()
            customs = _load_customs()
            if cid in customs:
                del customs[cid]
                _save_customs(customs)
            _set_server(cid, None)
            _schedule_restart()
            self._send(200, json.dumps({"ok": True, "restarting": True}))
        elif self.path == "/api/models/select":
            pid = (payload.get("id") or "").strip()
            key_in = (payload.get("key") or "").strip()
            if pid == "custom":
                custom = payload.get("custom") or {}
                slot = (custom.get("provider") or "").strip()
                model = (custom.get("model") or "").strip()
                if slot not in PROVIDER_BASE or not re.fullmatch(
                        r"[A-Za-z0-9][A-Za-z0-9._/:+-]{2,119}", model):
                    self._send(400, json.dumps(
                        {"error": "Pick a provider and type a valid model name."}))
                    return
                profile = {"model": model, "base_url": PROVIDER_BASE[slot],
                           "key": slot}
            elif pid in PROFILE_BY_ID:
                profile = PROFILE_BY_ID[pid]
            else:
                self._send(404, json.dumps({"error": "Unknown model."}))
                return
            if key_in:
                keys = _load_keys()
                keys[profile["key"]] = key_in
                _save_keys(keys)
            kv = _get_key(profile["key"])
            if not kv:
                self._send(400, json.dumps(
                    {"error": "Add the " + PROVIDER_NAMES[profile["key"]]
                     + " API key first — it stays inside this Codespace only."}))
                return
            _apply_profile(profile, kv)
            _schedule_restart()
            self._send(200, json.dumps(
                {"ok": True, "restarting": True, "model": profile["model"]}))
        else:
            self._send(404, json.dumps({"error": "not found"}))


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"OpenManus Chat UI on http://0.0.0.0:{PORT}  (agent warms up on first message)")
    server.serve_forever()
