"""Credon Agent v2 — autonomous plan → research → code → files → report.

Devin-style workflow with a persistent per-session workspace:
- Drafts a plan (research / reason / code / browse steps)
- Executes each step, writing real files into backend/data/workspaces/
- Runs Python in an isolated, timeout-bounded subprocess
- Can open and read live web pages (Camoufox when installed, else trafilatura)
- Accepts follow-up goals in the same session and iterates ("now change X")

Streams SSE events: status, plan, step_start, step_output, file, step_done, done.
"""

from __future__ import annotations

import json as _json
import os
import re
import requests
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.services.models import (
    AGENT_MODEL,
    _cloud_api_model,
    _cloud_provider_for_model,
    _provider_credentials,
    _provider_headers,
    cloud_retry_candidates,
    generate_agent_sync,
)
from app.services.decision_policy import (
    APPROVAL_TTL_SECONDS,
    APPROVALS,
    MAX_PLAN_STEPS_NO_APPROVAL,
    classify_intent,
    contains_approval_language,
    log_decision,
)
from app.services.retrieval_v2 import retrieve_sources
from app.services.browse import read_page, search_arxiv, youtube_transcript
from app.services import github_svc
from app.services.chat_store import save_message
from app.services.answer_validator import clean_final_answer

router = APIRouter()

_MAX_STEPS = 6
_PY_TIMEOUT_SEC = 15
_PY_OUTPUT_CAP = 8000

_WORKSPACES = Path(__file__).resolve().parents[2] / "data" / "workspaces"

_ALLOWED_PY_IMPORTS = {
    "math", "random", "json", "re", "statistics", "datetime",
    "itertools", "functools", "collections", "string", "textwrap",
    "fractions", "decimal", "heapq", "bisect", "array", "csv",
    "io", "hashlib", "uuid", "time",
}


class AgentRunRequest(BaseModel):
    user_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    use_web: bool = True
    max_steps: int = Field(default=4, ge=2, le=_MAX_STEPS)
    context: str = ""
    is_follow_up: bool = False
    auth_email: str = ""
    unsafe_tools_enabled: bool = False


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {_json.dumps(payload, ensure_ascii=False)}\n\n"


_SAFE_COMMANDS = {"python", "python3", "pytest", "npm", "pnpm", "yarn", "node", "git"}
_MUTATING_GIT = {"commit", "push", "pull"}


def _owner_email() -> str:
    return os.getenv("OWNER_EMAIL", "").strip().lower()


# Guest (no-email) agent runs are allowed, but capped so one user_id
# cannot burn through paid cloud keys: 10 runs per rolling hour.
_GUEST_AGENT_LIMIT = 10
_GUEST_AGENT_WINDOW_SEC = 3600
_guest_agent_runs: dict[str, list[float]] = {}
_guest_agent_lock = threading.Lock()


def _check_guest_rate_limit(user_id: str, auth_email: str) -> None:
    """Raise 429 if a guest user_id has exceeded the hourly agent cap.

    Signed-in users (any non-empty email) are not capped here.
    """
    if auth_email.strip():
        return
    now = time.time()
    with _guest_agent_lock:
        runs = [t for t in _guest_agent_runs.get(user_id, []) if now - t < _GUEST_AGENT_WINDOW_SEC]
        if len(runs) >= _GUEST_AGENT_LIMIT:
            raise HTTPException(
                status_code=429,
                detail="Guest agent limit reached (10 runs/hour). Sign in to continue.",
            )
        runs.append(now)
        _guest_agent_runs[user_id] = runs


def _is_owner(email: str) -> bool:
    owner = _owner_email()
    return bool(owner and email.strip().lower() == owner)


def _unsafe_tools_enabled(req: AgentRunRequest) -> bool:
    return _is_owner(req.auth_email) and req.unsafe_tools_enabled and os.getenv("AGENT_UNSAFE_TOOLS_ENABLED", "false").lower() == "true"


def _safe_workspace_path(ws: Path, rel_path: str) -> Path:
    candidate = (ws / rel_path).resolve()
    root = ws.resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("Path escapes workspace")
    return candidate


def _file_download_url(user_id: str, session_id: str, rel_path: str) -> str:
    """Relative download URL for one workspace file.

    Every file info the agent emits carries this, so the chat can render
    the file as a download chip. Files are NEVER pasted as a bare URL
    into answer text — the model has no download mechanism of its own,
    and a URL in prose is what Swapnil saw for "make a PDF".
    """
    return (
        "/api/v1/agent/file?user_id=" + quote(user_id, safe="")
        + "&session_id=" + quote(session_id, safe="")
        + "&path=" + quote(rel_path, safe="/")
    )


def _file_preview_url(user_id: str, session_id: str, rel_path: str) -> str:
    """Relative URL that renders a workspace file inline in the browser.

    Same file as the download URL, plus ``inline=1`` so GET /agent/file
    serves it with its real content type (text/html for a built game)
    instead of as an attachment. This is what the in-Credon preview
    iframe loads and what a share link points at — the link itself IS
    the playable thing, so it can never 404 while the file exists.
    """
    return _file_download_url(user_id, session_id, rel_path) + "&inline=1"


# ── Build-tool goals ─────────────────────────────────────────────
# Root causes of Swapnil's "make a dino game / racing game /
# calculator → Plan done, no files" (1 Dec calculator job, again
# 3 Dec ~21:31 IST):
# 1. _build_plan's fallback plan (model returns no plan JSON — the
#    normal case when no model is live) was research + reason: NO code
#    step at all, so no file could ever be produced.
# 2. A model-planned code step puts HTML in "python_code", but the
#    executor only wrote a file when the text did NOT look like Python
#    — Python-looking code went down the run_code path instead.
# 3. run_code is ASK-gated: it needs an approval tap + a re-send, and
#    the re-run regenerates the plan, so a static HTML file that never
#    needs executing at all was blocked behind an execution approval.
# The fix: build goals get a FORCED plan (no model call to draft it)
# with a dedicated "build" step that writes one self-contained
# index.html straight to the workspace — writing a static file is not
# executing code, so no run approval is involved — and falls back to a
# real working template when the model returns nothing usable, so a
# build job produces a playable file even with no model live.

_BUILD_VERBS = ("build", "make", "create", "code", "write", "develop")
_BUILD_NOUNS = (
    "game", "calculator", "calc", "tool", "app", "website", "web app",
    "webpage", "page", "dino", "racing", "race", "snake", "tetris",
    "flappy", "timer", "stopwatch", "converter", "tracker", "quiz app",
)


def _build_goal_topic(goal: str) -> str:
    """Goal text with the skill wrapper stripped ("Build a small tool:
    Calculator..." → "Calculator...")."""
    return _SKILL_PREFIX_RE.sub("", (goal or "").strip())


def _is_build_goal(goal: str) -> bool:
    """True when the goal asks the agent to BUILD something playable /
    usable (a game, calculator, tool, app, website) — as opposed to
    researching or writing about it. Deliberately conservative: needs
    a build verb AND a buildable noun, or the explicit build-tool
    skill prefix. Exam prep ("quiz", "cheat-sheet") is NOT a build
    goal and is checked before this."""
    topic = _build_goal_topic(goal)
    if re.match(r"^build a small tool\s*:\s*", (goal or "").strip(), re.I):
        return True  # carried the "Build a small tool:" wrapper — any
        # other skill wrapper (exam prep, research report, ...) is not
        # a build goal just because it has a prefix.
    low = topic.lower()
    has_verb = any(re.search(rf"\b{v}\b", low) for v in _BUILD_VERBS)
    has_noun = any(re.search(rf"\b{n}\b", low) for n in _BUILD_NOUNS)
    return has_verb and has_noun


def _build_kind(goal: str) -> str:
    """Which built-in template a build goal maps to. 'generic' is the
    fallback for builds with no named kind — the model is still tried
    first; the template is only the no-model safety net."""
    low = _build_goal_topic(goal).lower()
    if "dino" in low:
        return "dino"
    if "racing" in low or "race game" in low or "car game" in low or "driving game" in low:
        return "racing"
    if "snake" in low:
        return "snake"
    if "calculat" in low:
        return "calculator"
    return "generic"


def _extract_html(text: str) -> str:
    """Pull a complete HTML document out of model output: strip
    ```html fences, then take from <!DOCTYPE or <html to </html>."""
    raw = (text or "").strip()
    fence = re.search(r"```(?:html)?\s*(.*?)```", raw, re.DOTALL | re.I)
    if fence:
        raw = fence.group(1).strip()
    start = raw.lower().find("<!doctype")
    if start == -1:
        start = raw.lower().find("<html")
    if start == -1:
        return ""
    end = raw.lower().rfind("</html>")
    if end == -1:
        return ""
    return raw[start:end + len("</html>")].strip()


_BUILD_KIND_MARKERS: dict[str, list[str]] = {
    "calculator": ["<button", "display", "script"],
    "dino": ["<canvas", "jump", "script"],
    "racing": ["<canvas", "ArrowLeft", "script"],
    "snake": ["<canvas", "Arrow", "script"],
    "generic": ["<script"],
}


def _html_is_playable(html: str, kind: str) -> bool:
    """Cheap static check that model HTML is a real working page, not
    a refusal, a fragment, or a placeholder: a full document, inline
    script, and the markers the kind needs. It is NOT a browser run —
    the live play check is still owed on Swapnil's phone."""
    low = (html or "").lower()
    if len(html or "") < 800:
        return False
    if "<html" not in low or "</html>" not in low or "<script" not in low:
        return False
    if "todo" in low and "placeholder" in low:
        return False
    return all(m.lower() in low for m in _BUILD_KIND_MARKERS.get(kind, ["<script"]))


# ── Built-in build templates ─────────────────────────────────────
# Single-file, self-contained HTML (CSS + JS inline, no external
# files, no localStorage — the preview iframe is sandboxed). These are
# the no-model safety net: when the model returns nothing usable the
# build step writes one of these instead of failing with "no files".
# Every template is a REAL working thing (buttons do arithmetic, the
# dino jumps, the cars steer), verified by tests that check the
# markers and by node --check on the inline scripts. When a model IS
# live its HTML is used instead — the template is never preferred over
# a good model answer.

_FALLBACK_CALCULATOR_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Calculator</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#fff;display:flex;justify-content:center;padding:24px;margin:0}
.calc{width:320px;max-width:100%}
#display{background:#1e1e1e;border-radius:12px;padding:16px;text-align:right;font-size:32px;min-height:44px;overflow:hidden;word-break:break-all}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:12px}
button{font-size:20px;padding:16px 0;border:0;border-radius:10px;background:#2a2a2a;color:#fff;cursor:pointer}
button.op{background:#e08158}button.eq{background:#4ade80;color:#111}button:active{opacity:.7}
#hist{color:#888;font-size:13px;min-height:18px;text-align:right;margin-top:8px}
</style></head><body><div class="calc">
<div id="hist"></div><div id="display">0</div>
<div class="grid">
<button data-k="C">C</button><button data-k="back">&#9003;</button><button data-k="%">%</button><button class="op" data-k="/">÷</button>
<button data-k="7">7</button><button data-k="8">8</button><button data-k="9">9</button><button class="op" data-k="*">×</button>
<button data-k="4">4</button><button data-k="5">5</button><button data-k="6">6</button><button class="op" data-k="-">−</button>
<button data-k="1">1</button><button data-k="2">2</button><button data-k="3">3</button><button class="op" data-k="+">+</button>
<button data-k="neg">±</button><button data-k="0">0</button><button data-k=".">.</button><button class="eq" data-k="=">=</button>
</div><p style="color:#888;font-size:13px;text-align:center">Tap the buttons or type on your keyboard.</p>
</div><script>
var display=document.getElementById('display'),hist=document.getElementById('hist');
var cur='0',prev=null,op=null,waiting=false;
function show(){display.textContent=cur;}
function calc(a,o,b){a=parseFloat(a);b=parseFloat(b);
if(o==='+')return a+b;if(o==='-')return a-b;if(o==='*')return a*b;
if(o==='/')return b===0?'Error':a/b;if(o==='%')return a%b;return b;}
function press(k){
if(cur==='Error'&&((k>='0'&&k<='9')||k==='.')){cur='0';prev=null;op=null;waiting=false;}
if(k==='C'){cur='0';prev=null;op=null;waiting=false;hist.textContent='';}
else if(k==='back'){cur=cur.length>1?cur.slice(0,-1):'0';}
else if(k==='neg'){cur=cur.charAt(0)==='-'?cur.slice(1):'-'+cur;}
else if(k==='='){if(op!==null&&prev!==null){var r=calc(prev,op,cur);hist.textContent=prev+' '+op+' '+cur+' =';cur=(typeof r==='number')?String(Math.round(r*1e10)/1e10):String(r);prev=null;op=null;waiting=true;}}
else if('+-*/%'.indexOf(k)>=0){if(op!==null&&prev!==null&&!waiting){cur=String(calc(prev,op,cur));}prev=cur;op=k;waiting=true;hist.textContent=prev+' '+k;}
else if(k==='.'){if(waiting){cur='0.';waiting=false;}else if(cur.indexOf('.')===-1){cur+='.';}}
else{if(waiting||cur==='0'){cur=k;waiting=false;}else{cur+=k;}}
show();}
document.querySelectorAll('button[data-k]').forEach(function(b){b.addEventListener('click',function(){press(b.getAttribute('data-k'));});});
document.addEventListener('keydown',function(e){
var k=e.key;if(k>='0'&&k<='9')press(k);
else if(k==='+'||k==='-'||k==='*'||k==='/'||k==='%')press(k);
else if(k==='.'||k===',')press('.');else if(k==='Enter'||k==='=')press('=');
else if(k==='Backspace')press('back');else if(k==='Escape')press('C');});
show();
</script></body></html>"""

_FALLBACK_DINO_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dino Game</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#fff;text-align:center;margin:0;padding:16px}
canvas{background:#f7f7f7;border-radius:12px;width:100%;max-width:560px;touch-action:manipulation}
button{font-size:16px;padding:10px 18px;border:0;border-radius:10px;background:#e08158;color:#fff;cursor:pointer;margin-top:10px}
p{color:#aaa;font-size:14px}
</style></head><body><h2>Dino Runner</h2>
<canvas id="game" width="560" height="180"></canvas>
<p>Score: <b id="score">0</b> &nbsp; Best: <b id="best">0</b></p>
<p>Tap the game, press Space or ↑ to jump over the cacti.</p>
<button id="restart">Restart</button>
<script>
var c=document.getElementById('game'),ctx=c.getContext('2d');
var scoreEl=document.getElementById('score'),bestEl=document.getElementById('best');
var ground=150,dino={x:40,y:ground-28,w:28,h:28,vy:0,jumping:false};
var obstacles=[],spawnIn=60,speed=5,score=0,best=0,over=false,frame=0;
function jump(){if(over){reset();return;}if(!dino.jumping){dino.vy=-13;dino.jumping=true;}}
function reset(){obstacles=[];speed=5;score=0;over=false;dino.y=ground-28;dino.vy=0;dino.jumping=false;spawnIn=60;}
function step(){
frame++;ctx.clearRect(0,0,c.width,c.height);
ctx.fillStyle='#888';ctx.fillRect(0,ground,c.width,2);
if(dino.jumping){dino.y+=dino.vy;dino.vy+=0.9;if(dino.y>=ground-28){dino.y=ground-28;dino.jumping=false;}}
ctx.fillStyle='#222';ctx.fillRect(dino.x,dino.y,dino.w,dino.h);
ctx.fillStyle='#222';ctx.fillRect(dino.x+18,dino.y-8,12,10);
if(--spawnIn<=0){var h=20+Math.random()*22;obstacles.push({x:c.width,w:14,h:h});spawnIn=55+Math.random()*70;}
ctx.fillStyle='#2a7d2a';
for(var i=0;i<obstacles.length;i++){var o=obstacles[i];o.x-=speed;ctx.fillRect(o.x,ground-o.h,o.w,o.h);
if(dino.x<o.x+o.w&&dino.x+dino.w>o.x&&dino.y<ground&&dino.y+dino.h>ground-o.h){over=true;}}
obstacles=obstacles.filter(function(o){return o.x>-20;});
if(!over){score++;speed+=0.002;scoreEl.textContent=score;if(score>best){best=score;bestEl.textContent=best;}}
else{ctx.fillStyle='#c00';ctx.font='bold 22px system-ui';ctx.textAlign='center';ctx.fillText('Game over — tap to play again',c.width/2,80);}
requestAnimationFrame(step);}
c.addEventListener('pointerdown',jump);
document.addEventListener('keydown',function(e){if(e.code==='Space'||e.code==='ArrowUp'){e.preventDefault();jump();}});
document.getElementById('restart').addEventListener('click',reset);
requestAnimationFrame(step);
</script></body></html>"""

_FALLBACK_RACING_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Racing Game</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#fff;text-align:center;margin:0;padding:16px}
canvas{background:#333;border-radius:12px;touch-action:manipulation}
button{font-size:18px;padding:10px 22px;border:0;border-radius:10px;background:#e08158;color:#fff;cursor:pointer;margin:6px}
p{color:#aaa;font-size:14px}
</style></head><body><h2>Street Racer</h2>
<canvas id="game" width="300" height="420"></canvas>
<p>Score: <b id="score">0</b> &nbsp; Best: <b id="best">0</b></p>
<p>Steer with ← → keys or the buttons below. Dodge the traffic!</p>
<div><button id="left">◀ Left</button><button id="right">Right ▶</button></div>
<button id="restart">Restart</button>
<script>
var c=document.getElementById('game'),ctx=c.getContext('2d');
var scoreEl=document.getElementById('score'),bestEl=document.getElementById('best');
var lanes=[55,150,245],player={lane:1,y:340,w:34,h:56};
var traffic=[],speed=4,score=0,best=0,over=false,spawnIn=50,dash=0;
function reset(){traffic=[];speed=4;score=0;over=false;player.lane=1;spawnIn=50;}
function drawCar(x,y,color){ctx.fillStyle=color;ctx.fillRect(x-17,y-28,34,56);
ctx.fillStyle='#111';ctx.fillRect(x-13,y-16,26,14);ctx.fillRect(x-13,y+6,26,12);}
function step(){
ctx.clearRect(0,0,c.width,c.height);
ctx.fillStyle='#333';ctx.fillRect(0,0,c.width,c.height);
ctx.fillStyle='#fff';dash+=speed;for(var d=-20;d<c.height;d+=50){ctx.fillRect(98,(d+dash)%480-20,4,26);ctx.fillRect(198,(d+dash)%480-20,4,26);}
if(--spawnIn<=0){var lane=Math.floor(Math.random()*3);traffic.push({lane:lane,y:-60,speed:2+Math.random()*2});spawnIn=45+Math.random()*45;}
for(var i=0;i<traffic.length;i++){var t=traffic[i];t.y+=speed+t.speed;drawCar(lanes[t.lane],t.y,'#e33');
if(t.lane===player.lane&&Math.abs(t.y-player.y)<52){over=true;}}
traffic=traffic.filter(function(t){return t.y<c.height+80;});
drawCar(lanes[player.lane],player.y,'#4ade80');
if(!over){score++;speed+=0.001;scoreEl.textContent=score;if(score>best){best=score;bestEl.textContent=best;}}
else{ctx.fillStyle='#fff';ctx.font='bold 20px system-ui';ctx.textAlign='center';ctx.fillText('CRASH! Tap Restart',c.width/2,200);}
requestAnimationFrame(step);}
function steer(dir){if(over)return;player.lane=Math.max(0,Math.min(2,player.lane+dir));}
document.addEventListener('keydown',function(e){if(e.code==='ArrowLeft'){e.preventDefault();steer(-1);}if(e.code==='ArrowRight'){e.preventDefault();steer(1);}});
document.getElementById('left').addEventListener('click',function(){steer(-1);});
document.getElementById('right').addEventListener('click',function(){steer(1);});
document.getElementById('restart').addEventListener('click',reset);
requestAnimationFrame(step);
</script></body></html>"""

_FALLBACK_SNAKE_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Snake Game</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#fff;text-align:center;margin:0;padding:16px}
canvas{background:#1e1e1e;border-radius:12px;touch-action:manipulation}
button{font-size:16px;padding:10px 16px;border:0;border-radius:10px;background:#e08158;color:#fff;cursor:pointer;margin:4px}
p{color:#aaa;font-size:14px}
</style></head><body><h2>Snake</h2>
<canvas id="game" width="300" height="300"></canvas>
<p>Score: <b id="score">0</b> &nbsp; Best: <b id="best">0</b></p>
<p>Arrow keys or the buttons to steer. Eat the red food, don't hit the walls or yourself.</p>
<div><button data-d="up">↑</button></div>
<div><button data-d="left">←</button><button data-d="down">↓</button><button data-d="right">→</button></div>
<button id="restart">Restart</button>
<script>
var c=document.getElementById('game'),ctx=c.getContext('2d');
var scoreEl=document.getElementById('score'),bestEl=document.getElementById('best');
var N=15,CELL=20,snake,dir,pending,food,score,best=0,over=false,last=0;
function placeFood(){food={x:Math.floor(Math.random()*N),y:Math.floor(Math.random()*N)};}
function reset(){snake=[{x:7,y:7},{x:6,y:7},{x:5,y:7}];dir={x:1,y:0};pending=dir;score=0;over=false;placeFood();}
function step(t){
requestAnimationFrame(step);
if(t-last<120||over)return;last=t;dir=pending;
var head={x:snake[0].x+dir.x,y:snake[0].y+dir.y};
if(head.x<0||head.y<0||head.x>=N||head.y>=N||snake.some(function(s){return s.x===head.x&&s.y===head.y;})){over=true;
ctx.fillStyle='#fff';ctx.font='bold 20px system-ui';ctx.textAlign='center';ctx.fillText('Game over — tap Restart',150,150);return;}
snake.unshift(head);
if(head.x===food.x&&head.y===food.y){score++;scoreEl.textContent=score;if(score>best){best=score;bestEl.textContent=best;}placeFood();}
else{snake.pop();}
ctx.clearRect(0,0,c.width,c.height);
ctx.fillStyle='#e33';ctx.fillRect(food.x*CELL+2,food.y*CELL+2,CELL-4,CELL-4);
ctx.fillStyle='#4ade80';snake.forEach(function(s){ctx.fillRect(s.x*CELL+1,s.y*CELL+1,CELL-2,CELL-2);});}
function setDir(x,y){if(dir.x===-x&&dir.y===-y)return;pending={x:x,y:y};}
document.addEventListener('keydown',function(e){
if(e.code==='ArrowUp')setDir(0,-1);if(e.code==='ArrowDown')setDir(0,1);
if(e.code==='ArrowLeft')setDir(-1,0);if(e.code==='ArrowRight')setDir(1,0);});
document.querySelectorAll('button[data-d]').forEach(function(b){b.addEventListener('click',function(){
var d=b.getAttribute('data-d');
if(d==='up')setDir(0,-1);if(d==='down')setDir(0,1);if(d==='left')setDir(-1,0);if(d==='right')setDir(1,0);});});
document.getElementById('restart').addEventListener('click',reset);
reset();requestAnimationFrame(step);
</script></body></html>"""

_FALLBACK_GENERIC_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__GOAL_TITLE__</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#fff;max-width:560px;margin:0 auto;padding:24px 16px}
input{flex:1;font-size:16px;padding:10px;border-radius:10px;border:1px solid #444;background:#1e1e1e;color:#fff}
button{font-size:15px;padding:10px 16px;border:0;border-radius:10px;background:#e08158;color:#fff;cursor:pointer}
li{background:#1e1e1e;border-radius:10px;padding:10px 12px;margin:8px 0;list-style:none;display:flex;justify-content:space-between;gap:8px}
ul{padding:0}p{color:#aaa;font-size:14px}
</style></head><body><h2>__GOAL_TITLE__</h2>
<p>A working starter for your request — add notes below. Ask Credon to extend it (for example, "add a timer" or "make it a quiz") and it will rebuild this same file.</p>
<div style="display:flex;gap:8px"><input id="note" placeholder="Type something…"><button id="add">Add</button></div>
<ul id="list"></ul>
<script>
var input=document.getElementById('note'),list=document.getElementById('list');
function add(){var v=input.value.trim();if(!v)return;
var li=document.createElement('li');li.textContent=v;
var b=document.createElement('button');b.textContent='Delete';
b.addEventListener('click',function(){li.remove();});
li.appendChild(b);list.appendChild(li);input.value='';input.focus();}
document.getElementById('add').addEventListener('click',add);
input.addEventListener('keydown',function(e){if(e.key==='Enter')add();});
</script></body></html>"""


def _fallback_build_html(kind: str, goal: str) -> str:
    """The built-in working template for a build kind. Used ONLY when
    the model returns nothing usable — a real playable file beats an
    honest failure here, because the templates are verified working
    code, not invented claims about a file."""
    import html as _html

    if kind == "calculator":
        return _FALLBACK_CALCULATOR_HTML
    if kind == "dino":
        return _FALLBACK_DINO_HTML
    if kind == "racing":
        return _FALLBACK_RACING_HTML
    if kind == "snake":
        return _FALLBACK_SNAKE_HTML
    title = _html.escape(_build_goal_topic(goal)[:60] or "My tool")
    return _FALLBACK_GENERIC_HTML_TEMPLATE.replace("__GOAL_TITLE__", title)


def _build_plan_for_goal(goal: str) -> list[dict[str, Any]]:
    """Forced plan for build goals — no model call to draft the plan,
    mirroring _exam_prep_plan. Step 1 designs, step 2 writes the
    single self-contained index.html. Two steps, so the >3-step plan
    approval never fires on a build job."""
    topic = _build_goal_topic(goal)
    return [
        {"id": 1, "kind": "reason", "title": "Design the build",
         "detail": (
             f"Plan the single-file build for: {topic}. Decide the features, "
             "controls and layout of index.html — one self-contained file "
             "with all CSS and JS inline, no external files, playable on a phone."
         )},
        {"id": 2, "kind": "build", "title": "Build index.html",
         "detail": (
             f"Write the complete working index.html for: {topic}. One "
             "self-contained file, all CSS and JS inline. It must actually "
             "work when opened in a browser — no placeholders, no TODOs, no "
             "explanations, only the finished page."
         ), "filename": "index.html"},
    ]


class AgentToolbox:
    """Capability-gated tools exposed to the agent runtime after authorization."""

    def __init__(self, req: AgentRunRequest, ws: Path):
        self.req = req
        self.ws = ws
        # Guests (user_id only, no email) may use agent tools. Email is
        # optional; unsafe tools stay owner-gated via unsafe_enabled.
        self.authenticated = bool(req.user_id.strip())
        self.owner = _is_owner(req.auth_email)
        self.unsafe_enabled = _unsafe_tools_enabled(req)

    def capabilities(self) -> dict[str, bool]:
        return {
            "workspace_read": self.authenticated,
            "workspace_write": self.authenticated,
            "command_execute": self.unsafe_enabled,
            "git_status": self.authenticated,
            "git_diff": self.authenticated,
            "git_commit": self.unsafe_enabled,
            "github_push_pull_pr": self.unsafe_enabled and github_svc.token_present(),
            "codebase_search": self.authenticated,
        }

    def _require(self, capability: str) -> None:
        if not self.capabilities().get(capability):
            raise PermissionError(f"Tool disabled: {capability}")

    def event(self, name: str, status: str, output: str = "", **extra: Any) -> dict[str, Any]:
        return {"type": "tool", "name": name, "status": status, "output": output[-4000:], **extra}

    def read_file(self, path: str) -> str:
        self._require("workspace_read")
        return _safe_workspace_path(self.ws, path).read_text(encoding="utf-8", errors="replace")[:60000]

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        self._require("workspace_write")
        safe = _safe_workspace_path(self.ws, path)
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_text(content[:60000], encoding="utf-8")
        rel = str(safe.relative_to(self.ws))
        info: dict[str, Any] = {"path": rel, "size": safe.stat().st_size, "preview": content[:600], "modified": datetime.now(timezone.utc).isoformat(),
                "download_url": _file_download_url(self.req.user_id, self.req.session_id, rel)}
        # A built HTML page is previewable/playable as well as
        # downloadable: carry its inline preview URL so the chat can
        # offer Play + Share without re-deriving the link.
        if safe.suffix.lower() in {".html", ".htm"}:
            info["preview_url"] = _file_preview_url(self.req.user_id, self.req.session_id, rel)
        return info

    def write_file_bytes(self, path: str, data: bytes) -> dict[str, Any]:
        """Write binary data (e.g. a generated PDF) into the workspace.

        Text-only write_file must not be used for PDFs.
        """
        self._require("workspace_write")
        safe = _safe_workspace_path(self.ws, path)
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_bytes(data)
        rel = str(safe.relative_to(self.ws))
        return {"path": rel, "size": safe.stat().st_size, "preview": f"[binary file, {len(data)} bytes]", "modified": datetime.now(timezone.utc).isoformat(),
                "download_url": _file_download_url(self.req.user_id, self.req.session_id, rel)}

    def run_command(self, command: list[str], timeout: int = 20) -> tuple[bool, str]:
        self._require("command_execute")
        if not command or command[0] not in _SAFE_COMMANDS:
            raise PermissionError("Command is not allowlisted")
        proc = subprocess.run(command, cwd=self.ws, capture_output=True, text=True, timeout=min(timeout, 60))
        return proc.returncode == 0, ((proc.stdout or "") + (proc.stderr or ""))[-8000:]

    def git(self, op: str, message: str = "agent update") -> tuple[bool, str]:
        if op in {"status", "diff"}:
            self._require(f"git_{op}")
            cmd = ["git", op, "--short"] if op == "status" else ["git", "diff", "--stat"]
        elif op == "commit":
            self._require("git_commit")
            cmd = ["git", "commit", "-am", message[:200]]
        else:
            raise PermissionError("Unsupported git operation")
        proc = subprocess.run(cmd, cwd=self.ws, capture_output=True, text=True, timeout=30)
        return proc.returncode == 0, ((proc.stdout or "") + (proc.stderr or ""))[-8000:]

    def github(self, op: str, **kwargs: Any) -> dict[str, Any]:
        self._require("github_push_pull_pr")
        if op == "open_pr":
            return github_svc.open_pr(str(kwargs.get("branch") or ""), str(kwargs.get("title") or "Agent update"), str(kwargs.get("body") or ""))
        raise PermissionError("GitHub operation is unavailable in this sandbox")

    def search_codebase(self, query: str) -> str:
        self._require("codebase_search")
        proc = subprocess.run(["rg", "-n", "--", query[:200], "."], cwd=self.ws, capture_output=True, text=True, timeout=10)
        return ((proc.stdout or "") + (proc.stderr or ""))[-8000:]


def _workspace(user_id: str, session_id: str) -> Path:
    path = _WORKSPACES / user_id / session_id
    path.mkdir(parents=True, exist_ok=True)
    (path / "logs").mkdir(exist_ok=True)
    return path


def _list_files(ws: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for item in sorted(ws.rglob("*")):
        if item.is_file() and "logs" not in item.parts:
            try:
                content = item.read_text(encoding="utf-8", errors="replace")
            except Exception:
                content = ""
            files.append(
                {
                    "path": str(item.relative_to(ws)),
                    "size": item.stat().st_size,
                    "preview": content[:1200],
                    "modified": datetime.fromtimestamp(item.stat().st_mtime, timezone.utc).isoformat(),
                    # Built HTML pages carry their inline preview URL
                    # here too, so GET /agent/files alone is enough for
                    # the Files pane to offer Play + Share.
                    **({"preview_url": _file_preview_url(
                        ws.parent.name, ws.name, str(item.relative_to(ws)))}
                       if item.suffix.lower() in {".html", ".htm"} else {}),
                }
            )
    return files[:24]


def _extract_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        parsed = _json.loads(text[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except _json.JSONDecodeError:
        return None


def _workspace_brief(ws: Path) -> str:
    files = _list_files(ws)
    if not files:
        return ""
    lines = [f"- {f['path']} ({f['size']}b): {f['preview'][:120].replace(chr(10), ' ')}" for f in files]
    return "Workspace files from earlier steps:\n" + "\n".join(lines[:12])


# ── Exam prep ────────────────────────────────────────────────────
_EXAM_PREP_KEYWORDS = (
    "exam", "cheat-sheet", "cheat sheet", "quiz", "pyq",
    "question paper", "revision",
)


def _is_exam_prep(goal: str) -> bool:
    g = goal.lower()
    return any(k in g for k in _EXAM_PREP_KEYWORDS)


# Panel goals carry an instruction wrapper ("Exam prep: …",
# "Research report: …") that must never reach a search engine: "prep"
# in "Exam prep" matched HIV PrEP pages, and "Research report …"
# searched for "research" itself. Strip the wrapper and keep the
# first sentence — the actual topic.
_SKILL_PREFIX_RE = re.compile(
    r"^(exam prep|research report|deep research|build a small tool|code review|test writer|security audit|expense calculator)\s*:\s*",
    re.I,
)


def _search_topic(goal: str) -> str:
    topic = _SKILL_PREFIX_RE.sub("", (goal or "").strip())
    return topic.split(". ")[0].strip() or goal


def _exam_prep_plan(goal: str) -> list[dict[str, Any]]:
    """Forced plan for exam-prep goals — no model call to draft the plan.

    1. Research the topics. 2. Synthesize cheat-sheet points + 10 quiz
    Q&As as structured JSON. 3. Write files (the PDF step after the final
    answer generates cheat-sheet.pdf + quiz.pdf from that JSON).
    """
    return [
        {"id": 1, "kind": "research", "title": "Research the exam topics",
         "detail": goal, "search_query": _search_topic(goal)},
        {"id": 2, "kind": "reason", "title": "Draft cheat-sheet and quiz",
         "detail": (
             "From the research above, write 8-12 cheat-sheet points and exactly "
             "10 quiz questions with short answers. Every cheat-sheet point must be "
             "EXPLAINED: output them ONLY as a JSON block: "
             '\'{"cheat_sheet_points": [{"title": "Short point title", '
             '"explanation": "1-3 plain-language sentences: what it is and why it matters.", '
             '"example": "A concrete example, or empty string."}], '
             '"how_to_use": "2-3 sentences on how to revise with this sheet.", '
             '"common_mistakes": ["Mistake 1: what goes wrong and how to avoid it.", "..."], '
             '"quiz": [{"question": "...", "answer": "...", '
             '"explanation": "One line: why this is the answer."}]}\' '
             "Every quiz answer needs its one-line explanation of WHY it is the "
             "answer — a bare answer with no explanation is not acceptable. "
             "Never write bare one-line points with no explanation."
         )},
        {"id": 3, "kind": "code", "title": "Write cheat-sheet and quiz files",
         "detail": "Files are generated from the structured cheat-sheet and quiz in the final PDF step; no Python needed for this step.",
         "python_code": ""},
    ]


def _is_agent_failure(text: str) -> bool:
    """True when a model call produced nothing usable for the agent."""
    t = (text or "").strip()
    return (
        not t
        or "I wasn't able to find a strong answer" in t
        or "Work log:" in t
        # The agent's own honest failure messages (returned by
        # _agent_final_answer) must also count as failure, or the PDF
        # step would waste a model call trying to extract a quiz from them.
        or t.startswith("I couldn't generate")
        # A short refusal ("I'm sorry, but I can't provide that.") is
        # also a failure: without this the final writer's refusal was
        # treated as a real answer, the PDF step extracted 0 points /
        # 0 questions, and no files were produced. Flagging it here
        # lets the existing short-prompt retry run instead.
        or (len(t) < 160 and t.lower().startswith(
            ("i'm sorry", "i am sorry", "sorry, i can't", "i can't provide")))
    )


_AGENT_EXAM_FAILURE_MSG = (
    "I couldn't generate the cheat-sheet and quiz from the sources I found "
    "— please try again."
)
_AGENT_GENERAL_FAILURE_MSG = (
    "I couldn't generate a final answer from the research I found "
    "— please try again."
)


# ── Honest failure reporting ─────────────────────────────────────
# When the agent cannot produce a final answer, the panel must say
# plainly WHY, using the live provider state — never a generic "please
# try again". The probe below is the same tiny real-generation check
# /health/providers uses (a provider counts only if it actually
# generates text). It runs ONLY on the failure path, never on success,
# and it changes nothing about routing — it only reports what the
# agent's own model calls just hit.
_PROVIDER_PROBE_TIMEOUT_SEC = 8
_PROVIDER_LABELS = {"deepseek": "DeepSeek", "groq": "Groq", "gemini": "Gemini"}
_PROVIDER_CHAIN = ("deepseek", "groq", "gemini")


def _probe_provider_generation(provider: str, api_key: str, base_url: str, api_model: str) -> tuple[str, str]:
    """One tiny real-generation probe. Returns (state, human detail).

    state: working | rejected | no_balance | rate_limited | failed |
    unreachable. The detail names the real condition (e.g. a 402 means
    the key is valid but the balance is exhausted).
    """
    try:
        resp = requests.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers=_provider_headers(provider, api_key),
            json={
                "model": api_model,
                "messages": [{"role": "user", "content": "Reply with the single word OK."}],
                "max_tokens": 5,
                "temperature": 0,
            },
            timeout=_PROVIDER_PROBE_TIMEOUT_SEC,
        )
    except requests.Timeout:
        return "unreachable", "unreachable (timed out)"
    except Exception:
        return "unreachable", "unreachable"
    if resp.status_code == 200:
        try:
            text = (resp.json().get("choices", [{}])[0].get("message", {}).get("content", "") or "").strip()
        except Exception:
            text = ""
        return ("working", "working") if text else ("failed", "reachable but generated no text")
    if resp.status_code == 401:
        return "rejected", "key rejected (401)"
    if resp.status_code == 402:
        return "no_balance", "out of balance (402 Insufficient Balance)"
    if resp.status_code == 429:
        return "rate_limited", "rate limited (429)"
    return "failed", f"failed (HTTP {resp.status_code})"


def _probe_agent_providers() -> list[dict[str, str]]:
    """Live status of the agent fallback chain's providers.

    Providers in the chain (i.e. with a key configured) get a real
    generation probe; the rest are reported as "no key configured"
    with no network call. Returns one dict per provider:
    {"provider", "label", "state", "detail"}.
    """
    probed: set[str] = set()
    results: list[dict[str, str]] = []
    for candidate in cloud_retry_candidates(AGENT_MODEL):
        provider = _cloud_provider_for_model(candidate)
        if not provider or provider in probed:
            continue
        probed.add(provider)
        label = _PROVIDER_LABELS.get(provider, provider)
        api_key, base_url = _provider_credentials(provider)
        if not api_key:
            results.append({"provider": provider, "label": label, "state": "no_key", "detail": "no key configured"})
            continue
        state, detail = _probe_provider_generation(provider, api_key, base_url, _cloud_api_model(candidate))
        results.append({"provider": provider, "label": label, "state": state, "detail": detail})
    for provider in _PROVIDER_CHAIN:
        if provider not in probed:
            results.append({
                "provider": provider,
                "label": _PROVIDER_LABELS[provider],
                "state": "no_key",
                "detail": "no key configured",
            })
    return results


def _next_step_for_providers(providers: list[dict[str, str]]) -> str:
    """The one concrete next step, derived from the live provider state."""
    states = {p["provider"]: p["state"] for p in providers}
    if any(p["state"] == "working" for p in providers):
        return "A provider answered a health check just now, so this looks like a transient failure — re-run the goal."
    groq = states.get("groq")
    deepseek = states.get("deepseek")
    if groq in ("no_key", "rejected"):
        step = (
            "Add a free Groq key: console.groq.com → API Keys → create one, "
            "set it as GROQ_API_KEY in the Render environment, redeploy, then re-run this goal."
        )
        if deepseek == "no_balance":
            step += " (Alternatively, top up DeepSeek at platform.deepseek.com.)"
        return step
    if deepseek == "no_balance":
        return (
            "Top up DeepSeek at platform.deepseek.com, or add a free Groq key "
            "(console.groq.com → API Keys → GROQ_API_KEY in Render, then redeploy), then re-run this goal."
        )
    return (
        "Add a working model key — a free Groq key works: console.groq.com → API Keys → "
        "GROQ_API_KEY in the Render environment, redeploy, then re-run this goal."
    )


def _honest_failure_message(req: AgentRunRequest, summary: dict[str, Any]) -> str:
    """Final message when synthesis fails: plain reason, what WAS
    produced, and the one concrete next step. Never a bare retry ask.

    summary: {"sources": [...], "files": [...], "steps": [...]} from the
    run itself — only real output is listed, never invented output.
    """
    is_exam = _is_exam_prep(req.goal)
    providers = _probe_agent_providers()
    why = "; ".join(f"{p['label']}: {p['detail']}" for p in providers)
    if any(p["state"] == "working" for p in providers):
        why += " — yet the model calls during this run still returned nothing"
    job = "the cheat-sheet and quiz" if is_exam else "a final answer"
    lines = [
        f"I couldn't generate {job} for \"{req.goal[:80]}\" — no working AI model is available right now.",
        "",
        f"Why: {why}. The code-writing and final-answer steps need a model, so they could not run.",
        "",
        "What this run did produce:",
    ]
    sources = summary.get("sources") or []
    if sources:
        titles = "; ".join((s.get("title") or "source")[:60] for s in sources[:3])
        lines.append(f"- Research: {len(sources)} source(s) found ({titles}).")
    else:
        lines.append("- Research: no sources found.")
    files = summary.get("files") or []
    if files:
        lines.append("- Deliverable files written: " + ", ".join(f["path"] for f in files) + ".")
    else:
        lines.append("- Deliverable files written: none.")
    empty_steps = [s for s in (summary.get("steps") or []) if not s.get("ok")]
    for step in empty_steps:
        missing = (step.get("missing") or "no output").rstrip(".")
        lines.append(f"- Step \"{step['title']}\" produced nothing: {missing}.")
    lines += ["", f"Next step: {_next_step_for_providers(providers)}"]
    return "\n".join(lines)


def _exam_final_prompt(goal: str, collected: list[str]) -> str:
    """Short final prompt for exam-prep: research + draft only, no 9000-char work log.

    The old final call sent the entire work log (research + analysis +
    code-step logs). On the slow reasoning model that regularly timed out,
    and even on the fast model it buries the cheat-sheet/quiz draft in
    noise. Send only the two sections that matter, trimmed.
    """
    research: list[str] = []
    analysis: list[str] = []
    for entry in collected:
        if entry.startswith("### Research:"):
            research.append(entry[len("### Research:"):].strip())
        elif entry.startswith("### Analysis:"):
            analysis.append(entry[len("### Analysis:"):].strip())
    parts: list[str] = []
    if research:
        parts.append("Research findings:\n" + "\n\n".join(research)[:2000])
    if analysis:
        parts.append("Draft cheat-sheet and quiz:\n" + "\n\n".join(analysis)[:2500])
    findings = "\n\n".join(parts) or "No research findings were collected."
    return (
        f"Goal: {goal}\n\n{findings}\n\n"
        "Using ONLY the findings above, write exactly two sections:\n"
        "## Cheat Sheet\n8-12 bullet points covering the key ideas.\n"
        "## Quiz\nExactly 10 numbered questions, each followed by its answer "
        "on the next line starting 'Answer:'."
    )


def _agent_final_answer(
    req: AgentRunRequest,
    collected: list[str],
    final_system: str,
    summary: dict[str, Any] | None = None,
) -> str:
    """Compose the agent's final answer, split from the raw work log.

    First try: a short prompt (exam-prep: research + draft only; general:
    work log trimmed to 4000 chars). On failure, retry once with an even
    shorter goal-only prompt. If that also fails, return an honest
    message naming the real reason and what the run did produce — never
    the raw work log echoed back, never a Brain canned/fallback answer,
    and never a bare "please try again".
    """
    is_exam = _is_exam_prep(req.goal)
    if is_exam:
        prompt = _exam_final_prompt(req.goal, collected)
        short_prompt = (
            f"Goal: {req.goal}\n\n"
            "Write a cheat-sheet and quiz for this exam topic from your own "
            "knowledge of the subject. Format exactly as:\n"
            "## Cheat Sheet\n8-12 bullet points.\n"
            "## Quiz\nExactly 10 numbered questions, each followed by its "
            "answer on the next line starting 'Answer:'."
        )
    else:
        # Verified step outcomes, so the final writer cannot invent
        # terminal output for steps that never ran: a code step still
        # waiting for approval must be reported as NOT RUN, never
        # rendered as a $ python3 / $ ls / $ cat success story.
        step_lines: list[str] = []
        for s in (summary or {}).get("steps") or []:
            if s.get("ok"):
                state = f"ran, produced: {s.get('produced') or ''}"
            elif s.get("deferred"):
                state = "DEFERRED — produced nothing yet, still waiting"
            else:
                state = "did NOT run / produced nothing" + (
                    f" — {s.get('missing')}" if s.get("missing") else "")
            step_lines.append(
                f"- Step {s.get('id')} [{s.get('kind')}]: {s.get('title')} — {state}")
        steps_block = (
            "\n\nVerified step outcomes (from the run itself, not the work log):\n"
            + ("\n".join(step_lines) if step_lines else "- (no step outcomes recorded)")
        )
        prompt = (
            f"Goal: {req.goal}\n\nWork log:\n{chr(10).join(collected)[-4000:]}\n\n"
            f"{steps_block}\n\n"
            "Synthesize the complete final answer. Clean markdown, short headers, key numbers and code outputs included. "
            "If slides were requested, structure the answer with '## Slide N:' sections. "
            "If a file such as index.html was built, say what it does and tell the user exactly how to open it "
            "(Files tab → Preview to play it, or the download chip) — never paste its code into the answer. "
            "Do not mention internal steps; deliver a polished result. "
            "Steps that produced no output — e.g. a code step still waiting for approval — "
            "must be reported as NOT RUN. Never invent terminal output, shell transcripts "
            "($ python3 / $ ls / $ cat), file listings, or file contents for them."
        )
        short_prompt = (
            f"Goal: {req.goal}\n\n"
            "Answer this goal directly in clean markdown. "
            "If you cannot answer it, say so briefly."
        )
    text = generate_agent_sync([
        {"role": "system", "content": final_system},
        {"role": "user", "content": prompt},
    ])
    if _is_agent_failure(text):
        text = generate_agent_sync([
            {"role": "system", "content": final_system},
            {"role": "user", "content": short_prompt},
        ])
    if _is_agent_failure(text):
        if summary is not None:
            # A build job whose file already landed is NOT a failure,
            # even when the model died before writing the final summary:
            # the done answer must say the build is ready and how to
            # open it, never "I couldn't generate a final answer".
            built_steps = [s for s in (summary.get("steps") or [])
                           if s.get("kind") == "build" and s.get("ok")]
            if built_steps and _is_build_goal(req.goal):
                built = [f for f in (summary.get("files") or [])
                         if str(f.get("path") or "").lower().endswith((".html", ".htm"))]
                names = ", ".join(f["path"] for f in built) or "index.html"
                via_template = any("built-in template" in (s.get("produced") or "")
                                   for s in built_steps)
                note = (
                    " It was built from Credon's built-in template because "
                    "the AI model was unavailable just now — ask me to change "
                    "anything (colours, controls, difficulty) and I'll rebuild it."
                    if via_template else ""
                )
                return (
                    f"Done — your build is ready: {names}.{note}\n\n"
                    "Open it from Files → Preview to play it, or tap the "
                    "download chip to save it. The page is a single "
                    "self-contained file, so it plays offline too."
                )
            return _honest_failure_message(req, summary)
        return _AGENT_EXAM_FAILURE_MSG if is_exam else _AGENT_GENERAL_FAILURE_MSG
    return text


def _extract_exam_structured_full(text: str) -> dict[str, Any]:
    """Extract the full structured exam-prep payload from agent output.

    Returns {"cheat_sheet_points", "quiz", "how_to_use",
    "common_mistakes"}. Primary: a JSON block. Fallback: Markdown
    sections (## Cheat Sheet / ## Quiz / ## How to use /
    ## Common mistakes), including "Example:" lines on points and
    "Why:" / "Explanation:" lines on quiz answers.

    This is the function that lost the best-explanation format in
    the shipped Sustainable Happiness PDFs: the old extractor
    returned only (points, quiz), so "how to use", "common
    mistakes", per-point examples and per-answer explanations were
    dropped even when the model wrote them — and the caller never
    passed them to the PDF generator either. The quiz parser is
    block-based (split on Q-markers across the whole section), so a
    quiz written as one long paragraph still parses into separate
    items instead of collapsing into a single question.
    """
    parsed = _extract_json(text)
    if not isinstance(parsed, dict):
        # Lenient retry: different key spelling, trailing comma, or
        # prose around the JSON — all of which the strict extractor
        # rejects (same retry the chat make-PDF path already does).
        try:
            from app.services.doc_generator import parse_cheat_sheet_json

            tolerant = parse_cheat_sheet_json(text)
            if isinstance(tolerant, dict):
                parsed = tolerant
        except Exception:  # noqa: BLE001
            parsed = None
    if isinstance(parsed, dict):
        from app.services.doc_generator import normalize_cheat_sheet_points

        points = normalize_cheat_sheet_points(parsed.get("cheat_sheet_points"))
        how_to_use = str(parsed.get("how_to_use") or "").strip()
        common_mistakes = [
            str(m).strip()
            for m in (parsed.get("common_mistakes") or [])
            if str(m).strip()
        ]
        quiz: list[dict[str, str]] = []
        for item in (parsed.get("quiz") or []):
            if not isinstance(item, dict):
                continue
            q = str(item.get("question") or "").strip()
            a = str(item.get("answer") or "").strip()
            why = str(item.get("explanation") or item.get("why") or "").strip()
            if q:
                quiz.append(
                    {"question": q[:400], "answer": a[:400], "explanation": why[:400]}
                )
        if points or quiz:
            return {
                "cheat_sheet_points": points[:15],
                "quiz": quiz[:10],
                "how_to_use": how_to_use,
                "common_mistakes": common_mistakes,
            }

    from app.services.doc_generator import (
        _split_title_explanation,
        strip_markdown_markers,
    )

    # Split the markdown into sections by heading (or by a bare
    # "How to use…" / "Common mistakes…" line, which models also use).
    sections: dict[str, list[str]] = {
        "sheet": [],
        "quiz": [],
        "howto": [],
        "mistakes": [],
    }
    current_section = ""
    for line in text.splitlines():
        stripped = line.strip()
        lowered = stripped.lower().lstrip("#").strip()
        if stripped.startswith("#") or (
            len(stripped) < 60 and stripped.endswith(":")
        ):
            if "cheat" in lowered:
                current_section = "sheet"
            elif "quiz" in lowered:
                current_section = "quiz"
            elif "how to use" in lowered:
                current_section = "howto"
            elif "common mistake" in lowered:
                current_section = "mistakes"
            else:
                current_section = ""
            continue
        if current_section:
            sections[current_section].append(line)

    points: list[str | dict[str, Any]] = []
    current_point: dict[str, Any] | None = None

    def _flush_point() -> None:
        nonlocal current_point
        if current_point is not None:
            if current_point.get("example"):
                points.append(current_point)
            elif current_point.get("title") or current_point.get("explanation"):
                title = str(current_point.get("title") or "")
                explanation = str(current_point.get("explanation") or "")
                points.append(
                    f"{title}: {explanation}" if title and explanation else title or explanation
                )
            current_point = None

    for line in sections["sheet"]:
        stripped = line.strip()
        m_bullet = re.match(r"^([-*•]|\d+[.)])\s+(.+)", stripped)
        m_example = re.match(r"^example\s*[:\-]\s*(.+)", stripped, re.I)
        if m_example and current_point is not None:
            current_point["example"] = m_example.group(1).strip()[:600]
        elif m_bullet:
            _flush_point()
            body = strip_markdown_markers(m_bullet.group(2).strip())
            title, explanation = _split_title_explanation(body)
            current_point = {"title": title, "explanation": explanation, "example": ""}
    _flush_point()
    if points:
        from app.services.doc_generator import normalize_cheat_sheet_points

        points = normalize_cheat_sheet_points(points)

    how_to_use = " ".join(
        strip_markdown_markers(ln).strip()
        for ln in sections["howto"]
        if ln.strip()
    ).strip()
    common_mistakes = [
        strip_markdown_markers(re.sub(r"^([-*•]|\d+[.)])\s+", "", ln.strip())).strip()
        for ln in sections["mistakes"]
        if ln.strip()
    ]

    # Quiz: block-based, so a quiz written as one paragraph
    # ("Q1. … Ans: … **Q2. … Ans: …") still splits into items.
    # "Qn." markers first; bare numbered items ("1. … Answer: …",
    # the shape the deferred-step test and older model output use)
    # when the section has no Q-markers at all.
    quiz_text = strip_markdown_markers("\n".join(sections["quiz"]))
    quiz = []
    q_marks = list(re.finditer(r"\bQ\s*(\d+)\s*[.)]\s*", quiz_text))
    if not q_marks:
        q_marks = list(re.finditer(r"(?m)^\s*\d+[.)]\s+", quiz_text))
    for idx, mark in enumerate(q_marks):
        block = quiz_text[mark.end() : q_marks[idx + 1].start() if idx + 1 < len(q_marks) else len(quiz_text)]
        block = re.sub(r"\s+", " ", block).strip()
        if not block:
            continue
        m_ans = re.search(r"\bAns(?:wer)?\s*[:\-]\s*", block, re.I)
        if m_ans:
            question = block[: m_ans.start()].strip()
            rest = block[m_ans.end() :]
            # "Why:" is searched only in the answer half — a "Why"
            # inside the question itself ("Why is gratitude…?") is
            # not an explanation marker.
            m_why = re.search(r"\b(?:Why|Explanation)\s*[:\-]\s*", rest, re.I)
            if m_why:
                answer = rest[: m_why.start()].strip()
                why = rest[m_why.end() :].strip()
            else:
                answer, why = rest.strip(), ""
        else:
            question, answer, why = block, "", ""
        if question:
            quiz.append(
                {
                    "question": question[:400],
                    "answer": answer[:400],
                    "explanation": why[:400],
                }
            )
    return {
        "cheat_sheet_points": points[:15],
        "quiz": quiz[:10],
        "how_to_use": how_to_use,
        "common_mistakes": common_mistakes,
    }


def _extract_exam_structured(text: str) -> tuple[list[str], list[dict[str, str]]]:
    """Extract (cheat-sheet points, quiz Q&As) from agent output.

    Thin wrapper over :func:`_extract_exam_structured_full` — the
    chat make-PDF path imports this two-tuple shape, so it stays.
    Quiz items here carry an "explanation" key too when one was
    found; callers that only read question/answer are unaffected.
    """
    data = _extract_exam_structured_full(text)
    return data["cheat_sheet_points"], data["quiz"]


_EXPLANATION_STOPWORDS = frozenset(
    "what which who when where why how is are was were do does did can could "
    "should would the a an and or of to in on for with by as at from that this "
    "these those it its name one two term describe deliberate focus practice "
    "step benefit contribute relate according research common used measure "
    "long practical daily".split()
)


def _content_words(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(w) > 2 and w not in _EXPLANATION_STOPWORDS
    }


_ABBREV_BEFORE_PERIOD = frozenset(
    {"vs", "e.g", "i.e", "etc", "mr", "mrs", "ms", "dr", "st", "no"}
)


def _first_sentence(text: str) -> str:
    """First sentence of ``text`` — without cutting after an
    abbreviation ("Inner vs. Outer Dimensions …" is one sentence,
    not "Inner vs.")."""
    for m in re.finditer(r"(?<=[.?!])\s+", text or ""):
        before = (text[: m.start()]).rstrip()
        word = before.rsplit(" ", 1)[-1].rstrip(".").lower()
        if word not in _ABBREV_BEFORE_PERIOD:
            return text[: m.start()].strip()
    return (text or "").strip()


def _derive_quiz_explanations(
    quiz: list[dict[str, str]], points: list[str | dict[str, Any]]
) -> list[dict[str, str]]:
    """Fill missing quiz explanations from the cheat-sheet points.

    Same-document grounding, no invention: a quiz answer's "why" is
    the first sentence of the cheat-sheet point whose words overlap
    the question + answer most (an answer term appearing in the
    point's title counts double). Only fills items with no
    explanation; an explanation identical to the answer, or shorter
    than it, is never used. Returns the quiz list (mutated in place).
    """
    from app.services.doc_generator import _split_title_explanation

    point_data: list[tuple[set[str], set[str], str]] = []
    for point in points or []:
        if isinstance(point, dict):
            title = str(point.get("title") or point.get("point") or point.get("term") or "")
            explanation = str(point.get("explanation") or point.get("definition") or "")
        else:
            title, explanation = _split_title_explanation(str(point))
            if not explanation:
                explanation = str(point)
        explanation = _first_sentence(explanation.strip())
        if explanation:
            point_data.append(
                (_content_words(title), _content_words(title + " " + explanation), explanation[:200])
            )
    for item in quiz or []:
        if (item.get("explanation") or "").strip():
            continue
        qwords = _content_words(
            f"{item.get('question', '')} {item.get('answer', '')}"
        )
        answer_words = _content_words(item.get("answer", ""))
        best, best_score = "", 0
        for title_words, words, explanation in point_data:
            score = len(qwords & words) + 2 * len(answer_words & title_words)
            if score > best_score:
                best, best_score = explanation, score
        answer = (item.get("answer") or "").strip()
        if best_score >= 2 and best and best.lower() != answer.lower() and len(best) > len(answer):
            item["explanation"] = best
    return quiz


def _make_exam_pdfs(
    req: AgentRunRequest, final_answer: str, tools: AgentToolbox, ws: Path,
) -> tuple[list[dict[str, Any]], str]:
    """Generate cheat-sheet + quiz PDFs from the final answer.

    Returns (file infos, note). Never raises: on any failure it returns
    ([], <reason>) and the markdown report still stands.

    The title is a clean topic title (``clean_document_title`` over
    the search topic) — never the raw goal: the shipped PDFs were
    titled with the whole goal truncated mid-sentence. The full
    structured payload (how-to-use, common mistakes, per-point
    examples, per-answer explanations) flows through to the
    generators; the old code passed only (points, quiz), which is
    why the shipped sheet had no "How to use" / "Common mistakes"
    sections and the shipped quiz had bare one-word answers.
    """
    if _is_agent_failure(final_answer):
        # The model produced nothing usable — there is no report to extract
        # from, and a second model call over the failure message would only
        # return the same fallback. Do not waste the call.
        return [], "model did not produce a cheat-sheet/quiz to build PDFs from"
    try:
        from app.services.doc_generator import (
            clean_document_title,
            generate_cheat_sheet_pdf,
            generate_pyq_pdf,
        )
    except Exception as exc:  # noqa: BLE001
        return [], f"PDF generator unavailable: {exc}"

    data = _extract_exam_structured_full(final_answer)
    points, quiz = data["cheat_sheet_points"], data["quiz"]
    how_to_use = data["how_to_use"]
    common_mistakes = data["common_mistakes"]
    if len(points) < 3 or len(quiz) < 5:
        # Second chance: one structured extraction call over the report.
        # The report may be markdown sections (## Cheat Sheet / ## Quiz)
        # rather than JSON — _extract_exam_structured_full already parses
        # those, so this call only runs when even that found too little.
        # It asks for the FULL payload: how-to-use, common mistakes and
        # one-line why-explanations per quiz answer, not just points/quiz.
        struct_prompt = (
            "You are extracting structured exam-prep data. Use ONLY the report below.\n"
            f"Goal: {req.goal}\n\nReport:\n{final_answer[:6000]}\n\n"
            "Return ONLY valid JSON, no markdown fences, no other text:\n"
            '{"cheat_sheet_points": [{"title": "Short point title", '
            '"explanation": "1-3 plain-language sentences: what it is and why it matters.", '
            '"example": "A concrete example, or empty string."}], '
            '"how_to_use": "2-3 sentences on how to revise with this sheet.", '
            '"common_mistakes": ["Mistake 1: what goes wrong and how to avoid it.", "..."], '
            '"quiz": [{"question": "...", "answer": "...", '
            '"explanation": "One line: why this is the answer."}]} with 8-12 cheat-sheet points '
            "and exactly 10 quiz items. Every quiz answer needs its one-line explanation. "
            "Never write bare one-line points with no explanation."
        )
        try:
            parsed = _extract_json(generate_agent_sync([{"role": "user", "content": struct_prompt}]) or "")
            if isinstance(parsed, dict):
                from app.services.doc_generator import normalize_cheat_sheet_points

                points = normalize_cheat_sheet_points(parsed.get("cheat_sheet_points")) or points
                how_to_use = str(parsed.get("how_to_use") or "") or how_to_use
                mistakes = [
                    str(m).strip()
                    for m in (parsed.get("common_mistakes") or [])
                    if str(m).strip()
                ]
                common_mistakes = mistakes or common_mistakes
                quiz = [
                    {"question": str(item.get("question") or "").strip()[:400],
                     "answer": str(item.get("answer") or "").strip()[:400],
                     "explanation": str(item.get("explanation") or item.get("why") or "").strip()[:400]}
                    for item in (parsed.get("quiz") or [])
                    if isinstance(item, dict) and str(item.get("question") or "").strip()
                ][:10] or quiz
        except Exception as exc:  # noqa: BLE001
            return [], f"structured extraction failed: {exc}"

    if len(points) < 3 or len(quiz) < 5:
        return [], f"could not extract enough cheat-sheet points ({len(points)}) / quiz questions ({len(quiz)}) from the final answer"

    # Quiz answers must not ship bare: derive each missing "why" from
    # the cheat-sheet points first (same-document grounding), and only
    # then spend one repair call on the ones still bare. If even that
    # fails, the bare answers ship rather than failing the whole job.
    quiz = _derive_quiz_explanations(quiz, points)
    if any(not (q.get("explanation") or "").strip() for q in quiz):
        try:
            numbered = "\n".join(
                f"{i}. Q: {q.get('question', '')}\n   A: {q.get('answer', '')}"
                for i, q in enumerate(quiz, 1)
            )
            repair_prompt = (
                "You are adding one-line explanations to quiz answers. Use ONLY the report below — "
                "never invent a fact that is not in it. If the report does not say why an answer is "
                f"correct, write an empty string for that item.\n\nGoal: {req.goal}\n\nReport:\n{final_answer[:6000]}\n\n"
                f"Questions and answers:\n{numbered}\n\n"
                "Return ONLY valid JSON, no markdown fences, no other text:\n"
                '{"explanations": ["One sentence: why the answer to question 1 is correct.", "..."]}'
                " with exactly one entry per question, in order."
            )
            repaired = _extract_json(generate_agent_sync([{"role": "user", "content": repair_prompt}]) or "")
            if isinstance(repaired, dict) and isinstance(repaired.get("explanations"), list):
                for q, expl in zip(quiz, repaired["explanations"]):
                    if not (q.get("explanation") or "").strip() and str(expl or "").strip():
                        q["explanation"] = str(expl).strip()[:400]
        except Exception:  # noqa: BLE001
            pass

    goal_lower = req.goal.lower()
    subject = "Machine Learning" if "machine learning" in goal_lower else ""
    title = clean_document_title(_search_topic(req.goal))
    try:
        sheet_bytes = generate_cheat_sheet_pdf(
            title, points, subject,
            how_to_use=how_to_use, common_mistakes=common_mistakes,
        )
        quiz_bytes = generate_pyq_pdf(title, quiz, subject)
        infos = [
            tools.write_file_bytes("cheat-sheet.pdf", sheet_bytes),
            tools.write_file_bytes("quiz.pdf", quiz_bytes),
        ]
        return infos, f"generated cheat-sheet.pdf ({len(points)} points) + quiz.pdf ({len(quiz)} questions)"
    except Exception as exc:  # noqa: BLE001
        return [], f"PDF generation failed: {exc}"


_PLAN_PROMPT = """You are Credon Agent, an autonomous AI engineer and researcher working inside a workspace directory.

Break the user's goal into at most {n} concrete executable steps. Each step is one kind:
- "research": web search (include focused "search_query")
- "browse": open and read one specific URL fully (include "url")
- "reason": analyze/synthesize from earlier findings
- "code": write a file AND/OR run a Python script (include complete "python_code" with prints; optionally "filename")

Available context you previously produced:
{context_block}
{ws_block}
Respond with ONLY valid JSON:
{{"steps": [{{"id": 1, "kind": "research|browse|reason|code", "title": "short imperative", "detail": "what exactly to do", "search_query": "...", "url": "...", "filename": "...", "python_code": "..."}}]}}

Rules:
- Use "code" when computation, verification, or producing a file artifact helps.
- If the goal asks to build a game, tool, calculator or website, use a "code" step with filename "index.html" and put the COMPLETE self-contained HTML (not Python) in "python_code" — one file, all CSS and JS inline.
- Use "browse" only when a specific URL matters (articles, docs, YouTube links).
- Keep titles under 60 chars. No markdown fences around the JSON.

User goal: {goal}"""


def _build_plan(goal: str, max_steps: int, context: str, ws: Path, is_follow_up: bool) -> list[dict[str, Any]]:
    if _is_exam_prep(goal):
        return _exam_prep_plan(goal)
    if _is_build_goal(goal):
        # Forced plan: the model is never asked to draft a plan for a
        # build job, so a dead/slow model can no longer produce a
        # plan with no code step in it (root cause 1 of "Plan done,
        # no files").
        return _build_plan_for_goal(goal)
    ws_block = _workspace_brief(ws)
    prompt = _PLAN_PROMPT.format(n=max_steps, goal=goal, context_block=context[:1500], ws_block=ws_block)
    raw = generate_agent_sync([{"role": "user", "content": prompt}])
    parsed = _extract_json(raw)
    steps = parsed.get("steps") if isinstance(parsed, dict) else None
    if not isinstance(steps, list) or not steps:
        if _is_build_goal(goal):
            return _build_plan_for_goal(goal)
        return [
            {"id": 1, "kind": "research", "title": "Research the topic", "detail": goal, "search_query": _search_topic(goal)},
            # Reason, not code: the old code step carried no python_code,
            # so it could never run and always failed with "Model returned
            # no code for this step." A reason step writes the answer up.
            {"id": 2, "kind": "reason", "title": "Write up the result", "detail": f"Write up the complete final answer for: {goal}"},
        ]
    normalized: list[dict[str, Any]] = []
    for idx, step in enumerate(steps[:max_steps], start=1):
        if not isinstance(step, dict):
            continue
        kind = str(step.get("kind") or "reason").lower()
        if kind not in {"research", "reason", "code", "browse", "build"}:
            kind = "reason"
        normalized.append({
            "id": int(step.get("id") or idx),
            "kind": kind,
            "title": str(step.get("title") or f"Step {idx}")[:80],
            "detail": str(step.get("detail") or "")[:500],
            "search_query": str(step.get("search_query") or "")[:200],
            "url": str(step.get("url") or "")[:400],
            "filename": str(step.get("filename") or "")[:80],
            "python_code": str(step.get("python_code") or ""),
        })
    return normalized or [{"id": 1, "kind": "reason", "title": "Answer directly", "detail": goal}]


_UNSAFE_PATTERNS = [
    r"\bimport\s+subprocess\b", r"\bimport\s+socket\b", r"\bimport\s+shutil\b",
    r"\bimportlib\b", r"\beval\s*\(", r"\bexec\s*\(", r"\b__import__\b",
    r"\bos\.system\b", r"\bos\.remove\b", r"\bos\.rmdir\b", r"\bshutil\.",
    r"\brequests\b", r"\burllib\b", r"\bhttpx\b", r"\bsqlite3\b",
]


def _code_is_safe(code: str) -> tuple[bool, str]:
    for pattern in _UNSAFE_PATTERNS:
        if re.search(pattern, code):
            label = pattern.replace(r"\b", "").split("\\")[0].strip() or "unsafe operation"
            return False, f"Blocked for safety: {label}"
    return True, ""


def _run_python(code: str, ws: Path) -> tuple[bool, str, str]:
    safe, reason = _code_is_safe(code)
    if not safe:
        return False, "", reason
    header = (
        "import math, random, json, re, statistics, datetime, itertools, functools, "
        "collections, string, textwrap, fractions, decimal, heapq, bisect\n"
    )
    script = header + code
    with tempfile.TemporaryDirectory(prefix="credon-agent-") as tmp:
        path = Path(tmp) / "step.py"
        path.write_text(script, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(path)],
                capture_output=True,
                text=True,
                timeout=_PY_TIMEOUT_SEC,
                cwd=ws,
                env={"PATH": os.environ.get("PATH", ""), "PYTHONIOENCODING": "utf-8"},
            )
            out = (proc.stdout or "")[-_PY_OUTPUT_CAP:]
            err = (proc.stderr or "")[-2000:]
            return proc.returncode == 0, out, err
        except subprocess.TimeoutExpired:
            return False, "", f"Execution timed out after {_PY_TIMEOUT_SEC}s"
        except Exception as exc:  # noqa: BLE001
            return False, "", f"Runner error: {exc}"


def _save_file(ws: Path, filename: str, content: str) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename or f"note-{uuid.uuid4().hex[:6]}.md")
    path = ws / safe_name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content[:60000], encoding="utf-8")
    return safe_name


async def _agent_stream(req: AgentRunRequest) -> AsyncGenerator[str, None]:
    started = time.time()
    ws = _workspace(req.user_id, req.session_id)
    tools = AgentToolbox(req, ws)
    if not tools.authenticated:
        raise HTTPException(status_code=401, detail="Authenticated session required for agent tools")
    engine = "Credon engine" if os.getenv("USE_MODEL_GENERATION", "true").lower() == "true" else "Credon engine"

    # ── Decision policy (§5): route the goal BEFORE any tool runs ──
    # Layer 1 router decides (0 tokens, no model today); Layer 2
    # classifier is the escape hatch for free-text intent the router
    # cannot decide. Hard gates (DENY / ASK) fire here, before planning.
    def _done(answer: str, paused: bool = False) -> dict[str, Any]:
        # "paused" marks a run that stopped on the USER (approval /
        # question), not a finished or failed run: the frontend needs
        # it to tell a genuinely paused run apart from a completed
        # one (round-4.1 follow-up). A paused run's steps are still
        # pending by design — that must never read as a failure.
        return {
            "type": "done", "answer": answer, "sources": [], "files": [],
            "step_outcomes": [], "latency_ms": int((time.time() - started) * 1000),
            "paused": paused,
            "metadata": {"routing": {"selected_route": "agent_run_v2"}, "agent": "credon-agent"},
        }

    def _restore_state(steps: list[dict[str, Any]], outcomes: list[dict[str, Any]],
                       files: list[dict[str, Any]] | None = None,
                       tool_events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """AgentState-shaped dict (frontend lib/api.ts) so a reloaded
        chat can reopen the workspace: plan steps with their outcome,
        files changed. Terminal lines are not restored (they were live
        stream output); the plan + steps + files are the record.
        tool_events IS restored when given: a plan-approval card lives
        only in the tool events, so without this a reload wiped the
        Approve button while the approval itself was still valid
        server-side — the user saw "approve it in the card above"
        with no card, re-sent, and looped (round-4.1 bug 2)."""
        by_id = {o.get("id"): o for o in outcomes}
        restored_steps = []
        for s in steps:
            restored_steps.append({
                "id": s.get("id"), "kind": s.get("kind", "reason"),
                "title": s.get("title", ""), "detail": s.get("detail", ""),
                "status": "done" if s.get("id") in by_id else "pending",
                "url": s.get("url", "") or None,
                "search_query": s.get("search_query", "") or None,
            })
        return {
            "goal": req.goal,
            "steps": restored_steps,
            "activeTerminal": [],
            "toolEvents": list(tool_events or []),
            "filesChanged": [f.get("path", "") for f in (files or [])],
        }

    def _persist_agent_turn(answer: str, files: list[dict[str, Any]],
                            sources: list[dict[str, str]],
                            agent_state: dict[str, Any]) -> None:
        """Save one agent turn so agent chats survive reload like chat
        chats do. Agent runs never wrote to the chat store at all, so
        they vanished from the sidebar (round-4 live test, 3 Dec). A
        store failure must never kill the SSE stream, so this is
        guarded — the run's answer was already streamed."""
        try:
            save_message(req.user_id, req.session_id, "assistant", answer,
                         sources=sources, files=files,
                         metadata={"agent": agent_state})
        except Exception:
            pass

    # The goal itself is saved up front, so the chat exists in the
    # sidebar even if the run is denied, waits on approval, or fails
    # — without this the whole turn vanished on reload.
    try:
        save_message(req.user_id, req.session_id, "user", req.goal)
    except Exception:
        pass

    route = classify_intent(req.goal)
    if route.intent == "submit_pay":
        tool = route.tool or "submit"
        if tool == "submit":
            reason = ("Submitting an assignment is an academic act only you can do — "
                      "Credon will never submit anything for you.")
        else:
            reason = "Credon has no payments — paying is denied by default."
        log_decision(route.intent, route.missing_slots, f"policy:{tool}",
                     "deny", outcome="denied_by_policy", tool=tool)
        yield _sse(tools.event("denied", "denied", _json.dumps(
            {"kind": "denied", "tool": tool, "reason": reason})))
        yield _sse(_done(reason))
        return
    if route.intent == "send_share" and not route.recipient:
        # Mandatory gap (ActionRating "mandatory" mode): no viable branch
        # without a recipient — ask who, before showing any send card.
        log_decision(route.intent, route.missing_slots, "missing_recipient",
                     "options", outcome="asked_necessary", tool="send")
        yield _sse(tools.event("options_request", "ask", _json.dumps(
            {"kind": "options_request", "tool": "send",
             "question": "Who should I send this to?",
             "options": ["Type the recipient's name, e.g. 'Priya'"]})))
        yield _sse(_done("I need a recipient before I can send anything — "
                         "who should this go to? Nothing has been sent."))
        return
    if route.intent == "send_share":
        # ASK always: show the exact payload, never execute without a
        # stored approval. The payload is derived deterministically from
        # the goal so a re-run after approval matches it exactly.
        payload = {"recipient": route.recipient, "text": req.goal.strip()[:2000],
                   "source": "goal"}
        if APPROVALS.consume("send", payload):
            log_decision(route.intent, route.missing_slots, "approval_consumed",
                         "act", outcome="approved_send_ready", tool="send")
            yield _sse(_done(
                f"Approved — here is the exact message ready to send to {route.recipient}:\n\n"
                f"{payload['text']}\n\nCredon has no mailbox or messaging tool wired up yet, "
                "so I cannot send it myself — copy the text above into your messaging app."))
            return
        approval = APPROVALS.create("send", payload)
        log_decision(route.intent, route.missing_slots, "policy:send",
                     "ask", outcome="approval_requested", tool="send")
        send_event = tools.event("approval_required", "ask", _json.dumps(
            {"kind": "approval_required", "approval_id": approval.id,
             "tool": "send", "summary": f"Send to {route.recipient}"}))
        yield _sse(send_event)
        send_note = (
            f"Before I send anything to {route.recipient}, I need your approval — "
            "check the approval card above. Nothing has been sent.")
        yield _sse(_done(send_note, paused=True))
        # Persist the approval event with the turn, so the card
        # survives a reload (same fix as the plan-approval path).
        _persist_agent_turn(send_note, [], [], _restore_state([], [], [], [send_event]))
        return
    if route.intent == "exam_prep" and route.missing_slots:
        # §5.4(a): goal-ambiguous exam prep → ask once, with options,
        # BEFORE any work.
        log_decision(route.intent, route.missing_slots, "goal_ambiguous",
                     "options", outcome="asked_necessary", tool="draft")
        yield _sse(tools.event("options_request", "ask", _json.dumps(
            {"kind": "options_request", "tool": "draft",
             "question": "Which exam are you preparing for?",
             "options": route.options})))
        yield _sse(_done("Before I build your study plan, tell me which exam "
                         "and when it is — for example, 'Biology midterm on Friday'.",
                         paused=True))
        return

    yield _sse({"type": "status", "stage": "planning", "message": f"{engine}: analyzing goal and drafting plan..."})
    plan = _build_plan(req.goal, req.max_steps, req.context, ws, req.is_follow_up)
    yield _sse({"type": "plan", "goal": req.goal, "steps": [
        # url / search_query ride along so the workspace's Browser pane
        # can show the exact sites a browse step plans to visit and the
        # exact query a research step plans to run — before the step
        # runs. .get() because the forced exam-prep plan has no url key.
        {k: step.get(k, "") for k in ("id", "kind", "title", "detail", "url", "search_query")} for step in plan
    ]})
    yield _sse({"type": "capabilities", "capabilities": tools.capabilities(), "unsafe_enabled": tools.unsafe_enabled})

    # §5.2: multi-step plan (>3 steps) → SHOW PLAN, approve once, then
    # execute. No per-step prompts. The approval binds to this goal in
    # this session; approving it lets the next run of the same goal
    # execute without asking again (single-use).
    #
    # Round-4.1 bug 2: the live run looped forever on this gate — the
    # plan was shown, no Approve control was reachable, and re-sending
    # printed the same "approve it once" note. Two causes, both fixed
    # here: (a) consume() matches the EXACT goal text, so a re-typed
    # goal never matched and minted a fresh card each time — fixed by
    # the find_approved_plan fallback below, which only matches the
    # same session's approved plan for the same (loosely matched)
    # goal; (b) the approval card lived only in the live SSE tool
    # events, so a reload wiped it while the approval was still valid
    # server-side — fixed by persisting the plan_approval event with
    # the turn (see _restore_state) so the card re-renders after
    # reload. The gate itself stays: run_code / send keep their own
    # exact-payload gates, so nothing else is loosened.
    if len(plan) > MAX_PLAN_STEPS_NO_APPROVAL:
        plan_payload = {"goal": req.goal, "user_id": req.user_id,
                        "session_id": req.session_id}
        approved_plan = APPROVALS.consume("plan", plan_payload)
        if approved_plan is None:
            # Re-typed re-send (round-4.1 bug 2): the user re-types
            # the goal instead of tapping "Run it now", and the text
            # differs — different whitespace/case, or the skill's
            # "Research report: " prefix dropped. Exact consume()
            # then fails forever and mints a fresh card each time.
            # find_approved_plan matches the same session's approved
            # plan when the re-typed goal's words appear in order in
            # the approved goal (word-subsequence, >= 3 words) — a
            # wholly different goal in the same session does NOT
            # consume it.
            approved_plan = APPROVALS.find_approved_plan(
                req.user_id, req.session_id, req.goal)
            if approved_plan is not None:
                APPROVALS.consume("plan", approved_plan.payload)
        if approved_plan is None:
            approval = APPROVALS.create("plan", plan_payload)
            log_decision(route.intent, route.missing_slots,
                         f"plan:{len(plan)}_steps", "plan",
                         outcome="approval_requested", tool="plan")
            plan_event = tools.event("plan_approval", "ask", _json.dumps(
                {"kind": "plan_approval", "approval_id": approval.id,
                 "tool": "plan",
                 "steps": [{"id": s["id"], "kind": s["kind"], "title": s["title"]}
                           for s in plan]}))
            yield _sse(plan_event)
            approval_note = (
                f"This plan has {len(plan)} steps, so tap “Approve plan” "
                "in the card above, then “Run it now” — nothing has run yet.")
            yield _sse(_done(approval_note, paused=True))
            # Persist the plan turn (steps pending) AND the approval
            # event, so the chat, the plan and the Approve card all
            # survive reload; the resumed run executes from here.
            _persist_agent_turn(approval_note, [], [],
                                _restore_state(plan, [], [], [plan_event]))
            return
        log_decision(route.intent, route.missing_slots, "approval_consumed",
                     "act", outcome="plan_approved", tool="plan")

    collected: list[str] = []
    all_sources: list[dict[str, str]] = []
    created_files: list[dict[str, Any]] = []
    # Per-step verified outcomes. A step counts as done ONLY when it
    # produced verifiable output (sources / file / run output); a step
    # that ran but produced nothing is reported as empty, never ticked.
    step_outcomes: list[dict[str, Any]] = []
    # The exam-prep write-files step is deliberately deferred: its PDFs
    # are generated from the final answer, after this loop. Its id is
    # remembered here so the PDF step can resolve it to ok (files landed)
    # or to a real empty (PDF generation failed) — never left as a red ✗
    # for a deferral that was by design.
    deferred_step_id: int | None = None

    for step in plan:
        sid = step["id"]
        yield _sse({"type": "step_start", "step_id": sid, "kind": step["kind"], "title": step["title"]})
        terminal: list[str] = []
        ok = False
        produced = ""
        missing = ""
        # Deliberate deferral (not a failure): the step is waiting on a
        # later stage. `missing` stays empty for these — a set `missing`
        # is what the panel renders as a red ✗.
        deferred = False
        deferred_note = ""

        if step["kind"] == "research":
            q = step.get("search_query") or step["title"]
            terminal.append(f'$ credon research --query "{q}"')
            # arXiv enrichment for scholarly-looking queries
            papers = search_arxiv(q, max_results=2) if re.search(r"\b(paper|research|arxiv|study|theory)\b", q, re.I) else []
            sources = []
            try:
                sources = retrieve_sources(q, max_results=5)  # type: ignore[arg-type]
            except Exception:
                sources = []
            all_sources.extend(sources)
            for src in sources[:5]:
                terminal.append(f"  ✓ fetched {(src.get('title') or 'source')[:70]}")
            for paper in papers:
                terminal.append(f"  ✓ arXiv: {paper['title'][:70]}")
                all_sources.append({"title": paper["title"], "url": paper["url"], "snippet": paper["snippet"]})
            body = "\n\n".join(
                f"[{i}] {(s.get('title') or 'Source')}\n    {(s.get('snippet') or '')[:400]}\n    URL: {s.get('url', '')}"
                for i, s in enumerate(sources, 1)
            ) or "No web results found."
            collected.append(f"### Research: {step['title']}\n{body}")
            terminal += ["", body[:1200]]
            found = len(sources) + len(papers)
            ok = found > 0
            if ok:
                produced = f"{found} source{'s' if found != 1 else ''} found"
            else:
                missing = "web search returned no sources"

        elif step["kind"] == "browse":
            url = step.get("url") or (step.get("search_query") or "")
            terminal.append(f"$ credon browse {url}")
            page = read_page(url, deep=True)
            if page["text"]:
                terminal.append(f"  ✓ read via {page['method']} ({len(page['text'])} chars)")
                collected.append(f"### Page: {url}\n{page['text'][:4000]}")
                all_sources.append({"title": url, "url": url, "snippet": page["text"][:300]})
                file_info = tools.write_file(f"page-{sid}.md", f"# {url}\n\n{page['text']}")
                fname = file_info["path"]
                created_files.append(file_info)
                yield _sse(tools.event("workspace.write", "ok", f"wrote {fname}", files_changed=[fname]))
                yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
                ok = True
                produced = f"read {len(page['text'])} chars via {page['method']}; saved {fname}"
            else:
                terminal.append("  ✕ page could not be read (may require the browser tool)")
                missing = "page could not be read (may require the browser tool)"

        elif step["kind"] == "code":
            code = step.get("python_code") or ""
            # Honest terminal label (round-4.1 bug 3): code runs in a
            # plain subprocess with a timeout after approval — there is
            # no locked-down sandbox, so never print "--sandboxed".
            terminal.append("$ credon run python --approved-only")
            if _is_exam_prep(req.goal) and "file" in (step.get("title") or "").lower():
                # Exam-prep write-files step: the PDFs are generated from the
                # structured cheat-sheet/quiz after the final answer, so there
                # is no Python to run here and no file yet. This is a
                # DELIBERATE deferral, not a failure: report status
                # "deferred" with a neutral note and leave `missing` unset,
                # so the panel renders it as waiting (clock), never as a
                # red ✗. The PDF step below resolves this step to ok (files
                # landed) or to a real empty (PDF generation failed).
                terminal.append("→ files generated from the structured cheat-sheet/quiz in the PDF step")
                collected.append(f"### Code step: {step['title']}\nStatus: deferred (no files yet)\n")
                deferred = True
                deferred_step_id = sid
                deferred_note = ("Waiting for the final answer — the cheat-sheet/quiz "
                                 "PDFs are generated in the PDF step.")
            else:
                run_ok = False
                ran = False
                out = err = ""
                if code.strip():
                    preview = "\n".join(f"  │ {line}" for line in code.splitlines()[:12])
                    terminal.append(preview)
                    if len(code.splitlines()) > 12:
                        terminal.append(f"  │ ... (+{len(code.splitlines()) - 12} lines)")
                    fname = step.get("filename") or f"script-{sid}.py"
                    html_text = _extract_html(code)
                    if html_text and fname.lower().endswith((".html", ".htm")):
                        # Model-planned build routed through a code step:
                        # the "code" is a finished HTML page, not Python.
                        # Writing a static file is not executing code, so
                        # it is written directly — never sent to the
                        # run_code approval gate (root cause 2 of "Plan
                        # done, no files").
                        file_info = tools.write_file(fname, html_text)
                        saved = file_info["path"]
                        created_files.append(file_info)
                        yield _sse(tools.event("workspace.write", "ok", f"wrote {saved}", files_changed=[saved]))
                        yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
                        terminal.append(f"  ✓ wrote {saved}")
                        ok = True
                        produced = f"wrote {saved} ({file_info['size']} bytes)"
                    elif fname.endswith((".md", ".txt", ".json", ".csv", ".html", ".css", ".js", ".py", ".ts")) and not code.lstrip().startswith(("print", "import", "from", "def", "class", "#!")):
                        file_info = tools.write_file(fname, code)
                        saved = file_info["path"]
                        created_files.append(file_info)
                        yield _sse(tools.event("workspace.write", "ok", f"wrote {saved}", files_changed=[saved]))
                        yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
                        terminal.append(f"  ✓ wrote {saved}")
                        ok = True
                        produced = f"wrote {saved} ({file_info['size']} bytes)"
                    else:
                        # §5.1 hard gate: run_code is ASK. Never execute
                        # without a stored approval from the approval
                        # store. Approval language inside model/tool text
                        # is NEVER approval — it is only logged.
                        # Approve → re-send convergence: the plan is
                        # regenerated on every run, so the re-run's code
                        # almost never matches the approved card's exact
                        # payload and consume() fails forever (new card
                        # each time). Look up the approved code for this
                        # (step, goal, session) first and run THAT code;
                        # the payload below is then byte-identical to the
                        # stored approval, so consume() matches. Pre-change
                        # approvals lack the new fields and simply expire.
                        approved = APPROVALS.find_approved(
                            "run_code", step=sid, goal=req.goal,
                            user_id=req.user_id, session_id=req.session_id)
                        if approved is not None:
                            code = str(approved.payload.get("code") or "")
                        run_payload = {"code": code, "step": sid, "goal": req.goal,
                                       "user_id": req.user_id, "session_id": req.session_id}
                        if contains_approval_language(code) or contains_approval_language(step.get("detail") or ""):
                            log_decision(route.intent, route.missing_slots,
                                         "approval_language_in_tool_text",
                                         "ignored", outcome="not_approval",
                                         tool="run_code")
                        if not APPROVALS.consume("run_code", run_payload):
                            ap = APPROVALS.create("run_code", run_payload)
                            log_decision(route.intent, route.missing_slots,
                                         "policy:run_code", "ask",
                                         outcome="approval_requested", tool="run_code")
                            preview = "\n".join(code.splitlines()[:12])
                            yield _sse(tools.event("approval_required", "ask", _json.dumps(
                                {"kind": "approval_required", "approval_id": ap.id,
                                 "tool": "run_code",
                                 "summary": "Run this code once, with a timeout",
                                 "preview": preview[:1500]})))
                            missing = ("Waiting for approval to run this code — "
                                       "preview shown above, nothing executed.")
                        else:
                            log_decision(route.intent, route.missing_slots,
                                         "approval_consumed", "act",
                                         outcome="approved_run", tool="run_code")
                            ran = True
                            run_ok, out, err = _run_python(code, ws)
                        if ran and run_ok and out.strip():
                            result_name = f"output-{sid}.txt"
                            file_info = tools.write_file(result_name, out)
                            saved = file_info["path"]
                            created_files.append(file_info)
                            yield _sse(tools.event("workspace.write", "ok", f"wrote {saved}", files_changed=[saved]))
                            yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
                            ok = True
                            produced = f"ran cleanly (exit 0); output saved to {saved}"
                        elif ran and run_ok:
                            missing = "Code ran (exit 0) but printed nothing."
                        elif ran:
                            missing = f"Code failed: {(err or out).strip()[:200] or 'no output'}"
                else:
                    err = "Model returned no code for this step."
                    missing = "Model returned no code for this step."
                if ran:
                    terminal.append(f"→ process finished {'exit 0' if run_ok else 'exit 1'}")
                if out.strip():
                    terminal.extend(out.strip().splitlines()[:20])
                if err.strip():
                    terminal.append(f"stderr: {err.strip()[:400]}")
                collected.append(
                    f"### Code step: {step['title']}\nStatus: {'ok' if ok else 'failed'}\n```\n{(out or err).strip()[:1200]}\n```"
                )

        elif step["kind"] == "build":
            # Build step: write one self-contained index.html. Writing a
            # static file is NOT executing code, so this step never goes
            # through the run_code approval gate (root cause 3 of "Plan
            # done, no files"). The model is tried first; when it
            # returns nothing usable the built-in template for this kind
            # is written instead, so the job still ends with a real
            # playable file. The step is ok ONLY when the file lands.
            terminal.append("$ credon build index.html")
            kind = _build_kind(req.goal)
            filename = step.get("filename") or "index.html"
            design = "\n".join(collected)[-1500:]
            model_html = ""
            try:
                model_html = generate_agent_sync([{"role": "user", "content": (
                    f"Build this as ONE complete self-contained HTML file.\n"
                    f"Goal: {req.goal}\n"
                    f"Design notes from the previous step:\n{design}\n\n"
                    "Reply with ONLY the finished HTML document — no "
                    "explanations, no markdown fences, no placeholders, "
                    "no TODOs. All CSS and JS inline, no external files, "
                    "and it must actually work when opened in a browser."
                )}]) or ""
            except Exception as exc:  # noqa: BLE001
                terminal.append(f"  ✕ model call failed: {exc}")
            html = _extract_html(model_html)
            if html and _html_is_playable(html, kind):
                source = "model"
            else:
                if model_html.strip():
                    terminal.append("  ✕ model HTML was not a complete working page — using the built-in template")
                else:
                    terminal.append("  ✕ model returned nothing usable — using the built-in template")
                html = _fallback_build_html(kind, req.goal)
                source = "built-in template (the model returned nothing usable)"
            file_info = tools.write_file(filename, html)
            saved = file_info["path"]
            created_files.append(file_info)
            yield _sse(tools.event("workspace.write", "ok", f"wrote {saved}", files_changed=[saved]))
            yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
            terminal.append(f"  ✓ wrote {saved} ({file_info['size']} bytes) — {source}")
            terminal.append("  → open it from Files → Preview to play it, or copy its share link")
            ok = True
            produced = f"wrote {saved} ({file_info['size']} bytes) via {source}; preview it from Files"
            collected.append(
                f"### Build step: {step['title']}\nStatus: ok\n"
                f"File: {saved} ({file_info['size']} bytes, via {source}). "
                "Tell the user to open it from Files → Preview to play it."
            )

        else:  # reason
            terminal.append("$ credon think --deep")
            synth_prompt = (
                f"Overall goal: {req.goal}\nCurrent sub-task: {step['detail'] or step['title']}\n\n"
                f"Findings so far:\n{chr(10).join(collected)[-4500:]}\n\n"
                "Write a focused analysis for this sub-task. Specific, concise, max 250 words."
            )
            analysis = generate_agent_sync([{"role": "user", "content": synth_prompt}])
            if _is_agent_failure(analysis):
                # One retry with a shorter prompt before giving up: the
                # live 3 Dec run showed this step failing once (transient
                # model miss) while the final writer succeeded, so the
                # panel said step 2 ✕ "Empty — model returned no usable
                # analysis" under a complete review (round-4.1 bug 5).
                # A single transient miss must not leave a permanent
                # red ✕ under a finished answer. If the retry also
                # fails, the step stays honestly empty — and the final
                # writer will almost certainly fail too, so the run
                # reports a real failure instead of a contradiction.
                analysis = generate_agent_sync([{"role": "user", "content": (
                    f"Goal: {req.goal}\nSub-task: {step['title']} — "
                    f"{step['detail'] or step['title']}\n\n"
                    "Write a focused analysis for this sub-task. "
                    "Specific, concise, max 250 words."
                )}])
            if _is_agent_failure(analysis):
                # Do not collect the fallback text as if it were analysis —
                # it would pollute the final prompt with a work-log echo.
                analysis = ""
            if not analysis.strip() and _is_build_goal(req.goal):
                # The design step of a build job has a deterministic
                # design (the forced plan already states it): a dead
                # model must not leave step 1 "Empty" when step 2 is
                # about to write a real file anyway.
                analysis = (
                    f"Design: one self-contained index.html for "
                    f"'{_build_goal_topic(req.goal)}' "
                    f"(kind: {_build_kind(req.goal)}). All CSS and JS "
                    "inline, no external files, playable on a phone: "
                    "tap / keyboard controls, score shown, restart button."
                )
            collected.append(f"### Analysis: {step['title']}\n{analysis}")
            terminal += ["", analysis[:1000]]
            ok = bool(analysis.strip())
            if ok:
                produced = f"analysis written ({len(analysis.strip())} chars)"
            else:
                missing = "model returned no usable analysis"

        # One step_done for every step, carrying the VERIFIED outcome.
        # The terminal marker line is the record the panel renders from:
        # a step ticks only when its marker says it produced output.
        # A deferred step gets its own marker ("deferred") so the panel
        # can render it as waiting — never "empty", which reads as failed.
        if deferred:
            status = "deferred"
            outcome_line = f"◇ step {sid} outcome: deferred - {deferred_note}"
        else:
            status = "ok" if ok else "empty"
            outcome_line = f"◇ step {sid} outcome: {status} - {produced or missing}"
        terminal.append(outcome_line)
        step_outcomes.append({
            "id": sid, "kind": step["kind"], "title": step["title"],
            "ok": ok, "produced": produced, "missing": missing,
            "deferred": deferred, "status": status,
        })
        yield _sse({
            "type": "step_done", "step_id": sid, "ok": ok,
            "produced": produced, "missing": missing,
            "deferred": deferred, "status": status,
            "terminal": terminal[-40:],
        })

    yield _sse({"type": "status", "stage": "composing", "message": "Composing final report..."})
    final_system = (
        "You are Credon Agent's final writer. Use ONLY the findings below as your source. "
        "Stay strictly on the stated goal — do not introduce unrelated topics, even if they appear in the findings. "
        "If the goal asks for a cheat-sheet and a quiz, produce exactly those sections: "
        "'## Cheat Sheet' with 8-12 bullet points, then '## Quiz' with exactly 10 numbered questions, "
        "each followed by its answer on the next line starting 'Answer:'."
    )
    final_answer = _agent_final_answer(req, collected, final_system, {
        "sources": all_sources,
        "files": created_files,
        "steps": step_outcomes,
    })
    # Last unsanitized answer path (round-4 Track 2): the agent's final
    # answer went straight from the model into `done` and the saved
    # report — an invented model claim could ship from Agent mode.
    # Same one-call polish as the chat paths, BEFORE the exam PDFs are
    # built from this text.
    final_answer, _removed_claims = clean_final_answer(final_answer, all_sources, query=req.goal)

    if _is_exam_prep(req.goal):
        pdf_infos, pdf_note = _make_exam_pdfs(req, final_answer, tools, ws)
        for info in pdf_infos:
            created_files.append(info)
            yield _sse(tools.event("workspace.write", "ok", f"wrote {info['path']}", files_changed=[info["path"]]))
            yield _sse({"type": "file", "step_id": 0, "file": info})
        yield _sse(tools.event("exam_pdfs", "ok" if pdf_infos else "error", pdf_note))
        if deferred_step_id is not None:
            # Resolve the step deferred earlier: the PDFs landing flips it
            # to ok; a PDF failure is the ONLY case where it becomes a
            # real empty (with the genuine reason as `missing`).
            if pdf_infos:
                pdf_names = ", ".join(info["path"] for info in pdf_infos)
                resolved_produced = f"{pdf_names} generated"
                resolved_status, resolved_ok = "ok", True
                resolved_missing = ""
            else:
                resolved_produced = ""
                resolved_status, resolved_ok = "empty", False
                resolved_missing = pdf_note
            marker = f"◇ step {deferred_step_id} outcome: {resolved_status} - {resolved_produced or resolved_missing}"
            for outcome in step_outcomes:
                if outcome["id"] == deferred_step_id:
                    outcome.update({"ok": resolved_ok, "produced": resolved_produced,
                                    "missing": resolved_missing, "deferred": False,
                                    "status": resolved_status})
            yield _sse({
                "type": "step_done", "step_id": deferred_step_id, "ok": resolved_ok,
                "produced": resolved_produced, "missing": resolved_missing,
                "deferred": False, "status": resolved_status,
                "terminal": [marker],
            })

    report_info = tools.write_file(f"report-{datetime.now(timezone.utc).strftime('%H%M%S')}.md",
                                   f"# {req.goal}\n\n{final_answer}")
    report_name = report_info["path"]
    created_files.append(report_info)
    yield _sse(tools.event("workspace.write", "ok", f"wrote {report_name}", files_changed=[report_name]))
    yield _sse({"type": "file", "step_id": 0, "file": created_files[-1]})

    yield _sse({
        "type": "done",
        "answer": final_answer,
        "sources": all_sources[:8],
        "files": created_files,
        "step_outcomes": step_outcomes,
        "latency_ms": int((time.time() - started) * 1000),
        # A completed run is explicitly NOT paused (round-4.1
        # follow-up): the frontend distinguishes paused from
        # finished/failed on this field.
        "paused": False,
        "metadata": {"routing": {"selected_route": "agent_run_v2"}, "agent": "credon-agent"},
    })
    # Persist the completed turn (answer + files + workspace state) so
    # the agent chat is in the sidebar and reopens with its workspace.
    _persist_agent_turn(final_answer, created_files, all_sources[:8],
                        _restore_state(plan, step_outcomes, created_files))


def run_job_sync(user_id: str, goal: str) -> str:
    """Run an agent goal synchronously (used by scheduled jobs)."""
    import asyncio

    async def _collect() -> str:
        chunks: list[str] = []
        async for chunk in _agent_stream(
            AgentRunRequest(user_id=user_id, session_id=f"job-{uuid.uuid4().hex[:6]}", goal=goal)
        ):
            text = chunk.removeprefix("data: ").strip()
            try:
                event = _json.loads(text)
                if event.get("type") == "done":
                    chunks.append(str(event.get("answer", "")))
            except Exception:
                continue
        return "\n".join(chunks)

    try:
        return asyncio.run(_collect())
    except Exception as exc:
        # The old code returned "" here, so the scheduler marked the
        # job "done" with an empty result and nobody could tell it had
        # failed. Return the failure honestly; platform.py treats a
        # "Job failed:" result as an error, not a success.
        return f"Job failed: {exc}"


# ── Approvals (§5.5 rule 5) ─────────────────────────────────────────
# Approval is UI chrome, never a "yes" found in PDF/web/tool text: the
# ONLY way an approval becomes approved is a tap on these endpoints.
# Each approval binds to ONE exact tool call and expires.
class ApprovalCreateRequest(BaseModel):
    tool: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    ttl_seconds: int = Field(default=APPROVAL_TTL_SECONDS, ge=30, le=86400)


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(min_length=1)  # approved | rejected
    edited_payload: dict[str, Any] | None = None


@router.post("/agent/approvals")
def create_approval(body: ApprovalCreateRequest):
    try:
        approval = APPROVALS.create(body.tool, body.payload,
                                    ttl_seconds=body.ttl_seconds, created_by="api")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"approval": approval.to_dict()}


@router.get("/agent/approvals/{approval_id}")
def get_approval(approval_id: str):
    approval = APPROVALS.get(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="unknown approval")
    return {"approval": approval.to_dict()}


@router.post("/agent/approvals/{approval_id}/decision")
def decide_approval(approval_id: str, body: ApprovalDecisionRequest):
    try:
        approval = APPROVALS.decide(approval_id, body.decision,
                                    edited_payload=body.edited_payload)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown approval")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    log_decision("approval", [], f"approval:{approval.tool}", body.decision,
                 tool=approval.tool)
    return {"approval": approval.to_dict()}


@router.post("/agent/run")
async def agent_run(body: AgentRunRequest):
    probe_ws = _workspace(body.user_id, body.session_id)
    if not AgentToolbox(body, probe_ws).authenticated:
        raise HTTPException(status_code=401, detail="Authenticated session required for agent tools")
    _check_guest_rate_limit(body.user_id, body.auth_email)
    return StreamingResponse(
        _agent_stream(body),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/agent/files")
def agent_files(user_id: str, session_id: str):
    ws = _WORKSPACES / user_id / session_id
    if not ws.exists():
        return {"files": []}
    files = _list_files(ws)
    for info in files:
        info["download_url"] = _file_download_url(user_id, session_id, info["path"])
    return {"files": files}


_INLINE_MEDIA_TYPES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".txt": "text/plain",
    ".md": "text/plain",
    ".svg": "image/svg+xml",
}


@router.get("/agent/file")
def agent_file(user_id: str, session_id: str, path: str, inline: bool = False):
    """Download one workspace file as an attachment.

    This is the only way agent files (cheat-sheet.pdf, quiz.pdf,
    report-*.md) reach the user: the chat renders the `download_url`
    carried on each file info as a download chip — never as a bare URL
    pasted into answer text. Path traversal is blocked twice: the
    user/session root must stay inside the workspaces dir, and the file
    must stay inside that session's workspace.

    With ``inline=1`` a web-playable file (.html/.js/.css/...) is served
    with its real content type for viewing in the browser instead of as
    an attachment — that is what the in-Credon preview iframe loads and
    what a share link points at, so a built game opens and plays from
    the link itself. Anything else still downloads as an attachment.
    """
    root = _WORKSPACES.resolve()
    ws = (_WORKSPACES / user_id / session_id).resolve()
    if ws != root and root not in ws.parents:
        raise HTTPException(status_code=400, detail="Invalid session")
    try:
        safe = _safe_workspace_path(ws, path)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid path")
    if not safe.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    suffix = safe.suffix.lower()
    if inline and suffix in _INLINE_MEDIA_TYPES:
        # No filename → no Content-Disposition attachment: the browser
        # renders it inline. The preview iframe sandboxes it anyway.
        return FileResponse(safe, media_type=_INLINE_MEDIA_TYPES[suffix])
    media = "application/pdf" if suffix == ".pdf" else "application/octet-stream"
    return FileResponse(safe, media_type=media, filename=safe.name)


@router.get("/read")
def read_link(url: str):
    """Read a web page for chat context (paste-a-link → Credon reads it)."""
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "invalid url"}
    page = read_page(url, deep=False)
    return {"ok": bool(page["text"]), "url": url, "method": page["method"], "text": page["text"][:6000]}
