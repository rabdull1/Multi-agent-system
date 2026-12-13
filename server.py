#!/usr/bin/env python3
"""Zero-dependency web server + API for the Multi-agent project UI.

Stdlib only (http.server). Serves the static UI and a small JSON API:

  GET  /              -> static/index.html
  GET  /static/*      -> UI assets
  GET  /api/health    -> {status, agents, llm}
  GET  /api/agents    -> agent catalogue
  POST /api/run       -> {task, mode: pipeline|parallel|negotiate, rounds}
                         -> {ok, mode, task, results, messages, duration_ms}

Each run uses a fresh MessageBus + fresh agents, so messages in the
response are exactly the communication trace the UI replays.

Run:  python server.py            (http://localhost:8000)
      python server.py --port 5173 --no-llm
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional, Tuple

from multi_agent_system import (CoderAgent, CoordinatorAgent, MessageBus,
                                ResearcherAgent, ReviewerAgent, WriterAgent)
from multi_agent_system.llm import create_llm

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"

AGENT_CATALOGUE = [
    {"name": "coordinator", "role": "Orchestration", "emoji": "🎛️", "color": "#f59e0b",
     "desc": "Delegates tasks, collects replies, drives pipelines & negotiation."},
    {"name": "researcher", "role": "Research", "emoji": "🔎", "color": "#38bdf8",
     "desc": "Turns a task into a brief: keywords + key points."},
    {"name": "coder", "role": "Coding", "emoji": "💻", "color": "#a78bfa",
     "desc": "Writes code; revises it when the reviewer requests changes."},
    {"name": "reviewer", "role": "Review", "emoji": "🧐", "color": "#fb7185",
     "desc": "Checks drafts: PASS or NEEDS_CHANGES with concrete issues."},
    {"name": "writer", "role": "Writing", "emoji": "✍️", "color": "#34d399",
     "desc": "Formats the approved draft into the final deliverable."},
]

DEFAULT_TASK = "Build a small todo app with add, complete and delete features"


def build_system(use_llm: bool = True, provider: Optional[str] = None,
                 model: Optional[str] = None, log_file: Optional[str] = None):
    """Create a fresh bus + agents. Returns (bus, agents, coordinator, llm_on)."""
    llm = create_llm(provider, model) if use_llm else None
    bus = MessageBus(name="ui-run", log_file=log_file)
    agents = [
        ResearcherAgent(bus, llm=llm, verbose=False),
        CoderAgent(bus, llm=llm, verbose=False),
        ReviewerAgent(bus, llm=llm, verbose=False),
        WriterAgent(bus, llm=llm, verbose=False),
    ]
    coordinator = CoordinatorAgent(bus, verbose=False)
    return bus, agents, coordinator, llm is not None


def run_system(task: str, mode: str = "pipeline", rounds: int = 2,
               use_llm: bool = True, provider: Optional[str] = None,
               model: Optional[str] = None) -> dict:
    """Run one delegated task end-to-end and return results + full message trace."""
    if not task or not task.strip():
        raise ValueError("task is required")
    if mode not in ("pipeline", "parallel", "negotiate"):
        raise ValueError(f"unknown mode {mode!r}: use pipeline, parallel or negotiate")
    rounds = max(1, min(int(rounds or 2), 5))

    bus, agents, coordinator, llm_on = build_system(use_llm, provider, model)
    # Per-agent reply budget: a single LLM call (with retries) can take far
    # longer than the old flat 30s -- that mismatch caused spurious
    # "no reply from 'writer' within 30.0s" timeouts in Parallel+LLM mode.
    timeout = 150.0 if llm_on else 30.0
    started = [coordinator.start()] + [a.start() for a in agents]
    t0 = time.time()
    try:
        if mode == "pipeline":
            results = coordinator.run_full_pipeline(task.strip(), max_rounds=rounds, timeout=timeout)
        elif mode == "negotiate":
            draft = coordinator.negotiate(task=task.strip(), max_rounds=rounds, timeout=timeout)
            results = {"coder": draft}
        else:  # parallel: same task to three specialists at once
            results = coordinator.run_parallel(
                task.strip(), ["researcher", "coder", "writer"], timeout=timeout)
    finally:
        for agent in started:
            agent.stop()
    return {
        "ok": True, "mode": mode, "task": task.strip(), "llm": llm_on,
        "results": results,
        "messages": [m.to_dict() for m in bus.history],
        "duration_ms": round((time.time() - t0) * 1000),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "MultiAgentUI/0.1"
    use_llm = True
    provider: Optional[str] = None
    model: Optional[str] = None

    # -- helpers ----------------------------------------------------------
    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static(self, rel: str) -> Tuple[bool, bytes, str]:
        path = (STATIC / rel).resolve()
        if STATIC.resolve() not in path.parents and path != STATIC.resolve():
            return False, b"", "text/plain"
        if not path.is_file():
            return False, b"", "text/plain"
        return True, path.read_bytes(), mimetypes.guess_type(str(path))[0] or "application/octet-stream"

    def log_message(self, fmt, *args):  # quieter console
        print(f"  {self.command} {self.path} -> {fmt % args}")

    # -- routes -----------------------------------------------------------
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/health":
            llm_on = False
            llm_provider = llm_model = None
            if self.use_llm:
                try:
                    client = create_llm(self.provider, self.model)
                    llm_on = client is not None
                    if client is not None:  # provider/model only -- never the key itself
                        llm_provider = getattr(client, "provider", None)
                        llm_model = getattr(client, "model", None)
                except Exception:
                    llm_on = False
            return self._json(200, {"status": "ok", "agents": AGENT_CATALOGUE,
                                    "llm": llm_on, "llm_provider": llm_provider,
                                    "llm_model": llm_model,
                                    "mode": "llm" if llm_on else "offline-rules"})
        if path == "/api/agents":
            return self._json(200, {"agents": AGENT_CATALOGUE})
        if path in ("/", "/index.html"):
            ok, data, ctype = self._static("index.html")
            return self._send_file(ok, data, ctype)
        if path.startswith("/static/"):
            ok, data, ctype = self._static(path[len("/static/"):])
            return self._send_file(ok, data, ctype)
        if path.startswith("/api/"):
            return self._json(404, {"ok": False, "error": f"unknown API route {path}"})
        return self._json(404, {"ok": False, "error": "not found"})

    def _send_file(self, ok: bool, data: bytes, ctype: str) -> None:
        if not ok:
            return self._json(404, {"ok": False, "error": "not found"})
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8" if ctype.startswith("text") else ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path.split("?")[0] != "/api/run":
            return self._json(404, {"ok": False, "error": "not found (POST /api/run only)"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length else {}
        except (ValueError, UnicodeDecodeError) as e:
            return self._json(400, {"ok": False, "error": f"invalid JSON body: {e}"})
        try:
            payload = run_system(
                task=str(body.get("task") or DEFAULT_TASK),
                mode=str(body.get("mode") or "pipeline"),
                rounds=int(body.get("rounds") or 2),
                use_llm=bool(body.get("use_llm", self.use_llm)),
                provider=str(body["provider"]) if body.get("provider") else self.provider,
                model=str(body["model"]) if body.get("model") else self.model)
        except ValueError as e:
            return self._json(400, {"ok": False, "error": str(e)})
        except Exception as e:
            return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})
        return self._json(200, payload)


class _Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_server(host: str = "127.0.0.1", port: int = 8000, use_llm: bool = True,
                provider: Optional[str] = None, model: Optional[str] = None) -> ThreadingHTTPServer:
    """Bind (host, port), falling back to the next free port if it is taken.

    Windows raises PermissionError [WinError 10013] (or 10048) when another
    program already listens on the port -- e.g. a leftover uvicorn on 8000.
    Instead of crashing, try port, port+1, ..., port+20, then a few common
    alternates. The caller should read the real port from
    ``server.server_address[1]`` (main() already does).
    """
    Handler.use_llm = use_llm
    Handler.provider = provider
    Handler.model = model
    candidates = []
    if port == 0:
        candidates = [0]  # ephemeral: OS picks a free port, never conflicts
    else:
        candidates = list(range(port, port + 21))
        for alt in (5173, 3000, 8765, 8001):
            if alt not in candidates:
                candidates.append(alt)
    last_error: Optional[OSError] = None
    for candidate in candidates:
        try:
            server = _Server((host, candidate), Handler)
        except OSError as e:  # includes PermissionError (WinError 10013/10048)
            last_error = e
            continue
        if candidate != port:
            print(f"  Port {port} is unavailable ({last_error}); using port {candidate} instead.", flush=True)
            print(f"  (Free it with: netstat -ano | findstr :{port}  then taskkill /PID <pid> /F)", flush=True)
        return server
    raise OSError(
        f"Could not bind any port (tried {candidates[:3]}...{len(candidates)} ports). "
        f"Last error: {last_error}. Try explicitly: python server.py --port 5173"
    ) from last_error


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-agent project UI server (zero dependencies)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", "-p", type=int, default=8000)
    parser.add_argument("--no-llm", action="store_true", help="force offline rule-based agents")
    parser.add_argument("--provider", default=None, help="gemini | groq | openai | ollama")
    parser.add_argument("--model", "-m", default=None)
    parser.add_argument("--open", action="store_true", help="open the UI in your browser")
    args = parser.parse_args()

    server = make_server(args.host, args.port, use_llm=not args.no_llm,
                         provider=args.provider, model=args.model)
    url = f"http://{args.host}:{server.server_address[1]}"
    print(f"\n  Multi-agent project UI  ->  {url}", flush=True)
    print(f"  Agents: {', '.join(a['name'] for a in AGENT_CATALOGUE)}", flush=True)
    print("  Press Ctrl+C to stop.\n", flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.shutdown()


if __name__ == "__main__":
    main()
