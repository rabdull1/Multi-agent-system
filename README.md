# 🕸️ Multi-agent Project — UI for Agent-to-Agent Communication

A visual UI where **5 agents talk to each other through a message bus**:
you give a task, the Coordinator delegates it, specialists reply, the
Reviewer negotiates changes with the Coder, and the Writer delivers the
final result — every message lights up the network graph and lands in the
bus timeline.

**Zero dependencies** — Python stdlib server + vanilla HTML/CSS/JS. No `npm install`, no `pip install`.

img src="https://github.com/rabdull1/Multi-agent-system/blob/main/Screenshot%202026-12-13%20181339.png" alt="Multi-agent UI" width="800">

## ▶️ Run it

```powershell
cd "C:\Agent_from_scratch\Multi-agent project"
python server.py            # or double-click run.bat
```

Open **http://127.0.0.1:8000** (add `--open` to auto-open, `--port 5173` to change port).
If `8000` is already taken by another program (Windows: `WinError 10013`), the server
automatically falls back to the next free port and prints the real URL — just open that.

> The folder name contains a space, so in `cmd` either `cd` into it first and run
> `run.bat`, or quote the full path: `"C:\Agent_from_scratch\Multi-agent project\run.bat"`.

> Opening `static/index.html` directly (no server) also works — in **demo mode**
> the UI replays a simulated agent conversation. The real backend is used whenever `server.py` is running.

## 🔑 Gemini key (optional)

Agents work **offline with rule-based logic** when no key is set. To use a real LLM:

1. Get a free key at https://aistudio.google.com/apikey
2. Create `.env` in this folder (copy `.env.example`):

```env
GEMINI_API_KEY=your-gemini-api-key
```

The loader also searches parent folders, so a `GEMINI_API_KEY` in `../.env` is picked up automatically.
**Never paste a real key into chat/code/commits** — `.env` only.

Other providers work the same way (`GROQ_API_KEY`, `OPENAI_API_KEY`, or local Ollama via `OLLAMA_BASE_URL`).
In the UI you can also pick provider per-run and untick “Use LLM” to force offline mode.
The header pill shows `mode: LLM (key found)` vs `mode: offline rules`.

## 🎮 UI features

| Panel | What it shows |
|---|---|
| **Agents** (left) | Each agent's role, live status (idle/working/done), ↑sent / ↓received counts |
| **Agent network** (top) | Node graph; edges flash as messages travel; broadcasts use dashed lines |
| **Composer** | Task input + mode: **Pipeline** / **Negotiate** (coder↔reviewer loop) / **Parallel**, rounds, LLM provider |
| **Message bus timeline** | Every `TASK → RESULT` / `QUESTION → ANSWER` / `BROADCAST` message, filterable by agent or type |
| **Output** (right) | Final deliverable + per-stage tabs (Researcher / Coder / Writer), stats |

## 🧠 How agents communicate

```
Coordinator --TASK--> Researcher --RESULT--> Coordinator
Coordinator --TASK--> Coder      --RESULT--> Coordinator
Coordinator --TASK--> Reviewer   --RESULT(NEEDS_CHANGES)--> Coordinator
Coordinator --TASK+Feedback--> Coder (revises) ...
Coordinator --TASK--> Writer     --RESULT--> Coordinator
Coordinator --BROADCAST--> everyone ("Task complete.")
```

* `multi_agent_system/bus.py` — `MessageBus`: 1-to-1 send, broadcast, topics, history, optional JSONL log. Unknown agents raise `LookupError` instead of silently dropping messages.
* `multi_agent_system/agent.py` — `BaseAgent`: own inbox thread; `send()`, `broadcast()`, `publish(topic)`, and blocking `ask()` request/reply matched by `reply_to`/correlation id.
* `multi_agent_system/message.py` — `Message` + `MessageType` (TASK, RESULT, QUESTION, ANSWER, BROADCAST, REQUEST_CHANGES, ANNOUNCE, ERROR).
* `multi_agent_system/orchestrator.py` — `CoordinatorAgent`: sequential pipeline, parallel delegation, coder↔reviewer negotiation.
* `multi_agent_system/agents.py` — Researcher / Coder / Reviewer / Writer (LLM-backed if a key is set, deterministic rules otherwise).
* `multi_agent_system/llm.py` — stdlib-only Gemini / OpenAI-compatible client.

## 🔌 API

```
GET  /api/health     -> {status, agents[], llm, mode}
GET  /api/agents     -> agent catalogue (name, role, emoji, color, desc)
POST /api/run        -> {task, mode, rounds?, provider?, model?, use_llm?}
                        {ok, mode, task, llm, results{}, messages[], duration_ms}
```

```powershell
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/run -H "Content-Type: application/json" `
  -d '{"task":"Build a todo app","mode":"pipeline"}'
```

## 📁 Structure

```
Multi-agent project/
├── server.py                  # stdlib HTTP server + /api/run (ThreadingHTTPServer)
├── run.bat                    # double-click launcher (Windows)
├── .env.example               # GEMINI_API_KEY=... template
├── multi_agent_system/        # MessageBus, BaseAgent, agents, orchestrator, llm
├── static/
│   ├── index.html             # UI layout
│   ├── style.css              # dark theme
│   └── app.js                 # graph animation, timeline replay, demo-mode fallback
└── tests/test_server.py       # run_system + HTTP smoke tests (offline, no key needed)
```

## ✅ Tests

```powershell
python -m unittest discover -s tests -v
```

## ➕ Add your own agent

```python
from multi_agent_system import BaseAgent, Message, MessageBus

class TranslatorAgent(BaseAgent):
    def __init__(self, bus): super().__init__("translator", bus, role="translation")
    def process(self, content, message): return content.upper()  # return value = reply

bus = MessageBus(); t = TranslatorAgent(bus).start()
# any other agent: t.ask via coordinator.delegate("translator", "hello")
```
