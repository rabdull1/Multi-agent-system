"""Smoke tests: run_system() logic + real HTTP endpoints. Stdlib unittest only.

Run from the project folder:  python -m unittest discover -s tests -v
LLM is forced OFF here so tests are deterministic and need no API key.
"""
import sys
import threading
import unittest
import urllib.request
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import AGENT_CATALOGUE, make_server, run_system


class TestRunSystem(unittest.TestCase):
    def test_pipeline_trace_and_results(self):
        out = run_system("build a todo app with add and delete", mode="pipeline", use_llm=False)
        self.assertTrue(out["ok"])
        self.assertFalse(out["llm"])
        self.assertIn("writer", out["results"])
        senders = {m["sender"] for m in out["messages"]}
        receivers = {m["receiver"] for m in out["messages"]}
        self.assertTrue({"researcher", "coder", "reviewer", "writer"} <= senders)
        self.assertIn("coordinator", receivers)
        self.assertTrue(any(m["receiver"] == "*" for m in out["messages"]), "expected a broadcast")

    def test_negotiate(self):
        out = run_system("write a calculator", mode="negotiate", rounds=2, use_llm=False)
        self.assertIn("coder", out["results"])
        self.assertTrue(any("NEEDS_CHANGES" in m["content"] or "Feedback" in m["content"]
                            for m in out["messages"]))

    def test_parallel(self):
        out = run_system("summarise monsoon season", mode="parallel", use_llm=False)
        self.assertEqual(set(out["results"]), {"researcher", "coder", "writer"})

    def test_agent_error_surfaces_immediately(self):
        # Regression: an agent whose LLM call raises used to be swallowed or
        # surface as a 30s timeout. delegate() must raise RuntimeError fast,
        # carrying the agent's error text.
        from multi_agent_system import BaseAgent, CoordinatorAgent, MessageBus

        class BoomAgent(BaseAgent):
            def process(self, content, message):
                raise RuntimeError("LLM HTTP 429: quota exceeded")

        bus = MessageBus()
        boom = BoomAgent("boom", bus, verbose=False).start()
        coord = CoordinatorAgent(bus, verbose=False).start()
        try:
            with self.assertRaises(RuntimeError) as ctx:
                coord.delegate("boom", "hi", timeout=5)
            self.assertIn("429", str(ctx.exception))
        finally:
            boom.stop(); coord.stop()

    def test_bad_mode_and_empty_task(self):
        with self.assertRaises(ValueError):
            run_system("x", mode="bogus", use_llm=False)
        with self.assertRaises(ValueError):
            run_system("  ", mode="pipeline", use_llm=False)


class TestLoadDotenvMerge(unittest.TestCase):
    def test_empty_project_env_does_not_hide_parent_key(self):
        # Regression: loader used to stop at the first .env found, so an
        # empty project .env hid a valid parent key ("llm key not present").
        import os
        import tempfile
        from multi_agent_system.llm import load_dotenv

        old_cwd = os.getcwd()
        old_val = os.environ.pop("GEMINI_API_KEY", None)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / ".env").write_text("GEMINI_API_KEY=parent-secret-key\n", encoding="utf-8")
                sub = root / "proj"
                sub.mkdir()
                (sub / ".env").write_text("# copied from example, key not pasted yet\n", encoding="utf-8")
                os.chdir(sub)
                load_dotenv()
                self.assertEqual(os.environ.get("GEMINI_API_KEY"), "parent-secret-key")
                os.chdir(old_cwd)  # leave temp dir before TemporaryDirectory cleanup (Windows)
        finally:
            os.chdir(old_cwd)
            if old_val is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = old_val


class TestPortFallback(unittest.TestCase):
    def test_taken_port_falls_back(self):
        # Occupy a port, then ask make_server for it: it must pick another.
        import socket
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        taken = blocker.getsockname()[1]
        try:
            server = make_server("127.0.0.1", taken, use_llm=False)
            try:
                self.assertNotEqual(server.server_address[1], taken)
            finally:
                server.server_close()
        finally:
            blocker.close()


class TestHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server("127.0.0.1", 0, use_llm=False)  # port 0 = ephemeral
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as r:
            return r.status, r.read().decode("utf-8")

    def test_health_and_agents(self):
        status, body = self._get("/api/health")
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual([a["name"] for a in data["agents"]],
                         [a["name"] for a in AGENT_CATALOGUE])
        status, body = self._get("/api/agents")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["agents"]), 5)

    def test_index_and_static(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("Multi-agent Project", body)
        for asset in ("/static/style.css", "/static/app.js"):
            status, _ = self._get(asset)
            self.assertEqual(status, 200, asset)

    def test_post_run_offline(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/run",
            data=json.dumps({"task": "build a todo app", "mode": "pipeline",
                             "use_llm": False}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
        self.assertTrue(data["ok"])
        self.assertGreater(len(data["messages"]), 3)
        self.assertIn("writer", data["results"])


if __name__ == "__main__":
    unittest.main()
