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


async def _ensure_agent():
    global _agent
    if _agent is None:
        from app.agent.manus import Manus

        _agent = await Manus.create()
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


async def _run_task(message: str) -> str:
    async with _agent_lock:
        agent = await _ensure_agent()
        try:
            start = len(agent.memory.messages)
        except Exception:
            start = 0
        wrapped = (
            message
            + "\n\n(Important: when you finish, write your final answer as a"
            " short, clean summary in plain language in your last step —"
            " that text is what the user will see.)"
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
    return _final_answer(agent, text, start)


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
    <button class="iconbtn" id="newchat" title="New chat" aria-label="New chat">
      <svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>
    </button>
  </header>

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

  <div class="composer">
    <div class="box">
      <textarea id="input" rows="1" placeholder="Give OpenManus a task..."></textarea>
      <button id="send" aria-label="Send">
        <svg viewBox="0 0 24 24" fill="none" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20V5M5.5 11.5L12 5l6.5 6.5"/></svg>
      </button>
    </div>
    <div class="hint">GEMINI 3.5 FLASH-LITE · FREE TIER · KEEP THIS TAB PRIVATE</div>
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
function save(){
  const items = [...chat.querySelectorAll('.msg')].map(m => ({t: m.childNodes[0].textContent, w: m.classList.contains('user') ? 'user' : 'agent'}));
  try{ localStorage.setItem('om_chat', JSON.stringify(items.slice(-60))); }catch(e){}
}
function load(){
  try{
    const items = JSON.parse(localStorage.getItem('om_chat') || '[]');
    items.forEach(it => addMsg(it.t, it.w));
    if (items.length) setStatus('ready','READY');
  }catch(e){}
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
document.getElementById('newchat').addEventListener('click', async () => {
  if (busy) return;
  try{ await fetch('/reset', {method:'POST'}); }catch(e){}
  localStorage.removeItem('om_chat'); location.reload();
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
</script>
</body>
</html>
"""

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
        else:
            self._send(404, json.dumps({"error": "not found"}))


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"OpenManus Chat UI on http://0.0.0.0:{PORT}  (agent warms up on first message)")
    server.serve_forever()
