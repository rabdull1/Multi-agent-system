"""CoordinatorAgent: the orchestrator that talks to every other agent.

It never does specialist work itself -- it delegates with ``ask()`` and
collects RESULT/ANSWER replies, either sequentially (pipeline) or in
parallel threads. It also drives the coder<->reviewer negotiation loop:
reviewer says NEEDS_CHANGES -> feedback goes back to the coder -> re-review.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from .agent import BaseAgent
from .bus import MessageBus
from .message import Message, MessageType


class CoordinatorAgent(BaseAgent):
    def __init__(self, bus: MessageBus, verbose: bool = True):
        super().__init__("coordinator", bus, role="orchestration", verbose=verbose,
                         system_prompt="You coordinate specialist agents via the message bus.")

    def delegate(self, agent: str, content: str, timeout: float = 30.0) -> str:
        """Ask one agent and return its reply text.

        Raises LookupError (unknown agent), TimeoutError (no reply in time),
        or RuntimeError carrying the agent's ERROR reply -- e.g. an LLM
        HTTP 429/401 -- instead of silently returning the error text as a
        normal result.
        """
        reply = self.ask(agent, content, timeout=timeout, type=MessageType.TASK)
        if reply.type == MessageType.ERROR:
            raise RuntimeError(f"{agent} failed: {reply.content}")
        return reply.content

    def run_pipeline(self, task: str, agents: List[str], timeout: float = 30.0) -> Dict[str, str]:
        """Sequentially pass the task (then each output) through ``agents``."""
        results: Dict[str, str] = {}
        current = task
        for agent in agents:
            current = self.delegate(agent, current, timeout=timeout)
            results[agent] = current
        return results

    def run_parallel(self, task: str, agents: List[str], timeout: float = 30.0) -> Dict[str, str]:
        """Send the same task to several agents at once; collect all replies."""
        results: Dict[str, str] = {}
        errors: Dict[str, str] = {}
        lock = threading.Lock()

        def _work(agent: str) -> None:
            try:
                out = self.delegate(agent, task, timeout=timeout)
                with lock:
                    results[agent] = out
            except Exception as e:
                with lock:
                    errors[agent] = str(e)

        with ThreadPoolExecutor(max_workers=max(1, len(agents))) as pool:
            list(pool.map(_work, agents))
        if errors:
            hint = ""
            if any("no reply" in e for e in errors.values()):
                hint = (" (an LLM call likely exceeded the timeout or was rate-limited; "
                        "wait a few seconds and retry, use Pipeline mode, or uncheck 'Use LLM')")
            raise RuntimeError(f"parallel delegation failed: {errors}{hint}")
        return results

    def negotiate(self, coder: str = "coder", reviewer: str = "reviewer",
                  task: str = "", max_rounds: int = 2, timeout: float = 30.0) -> str:
        """Coder drafts -> reviewer critiques -> coder revises ... until PASS or rounds exhausted."""
        draft = self.delegate(coder, task, timeout=timeout)
        for round_no in range(1, max_rounds + 1):
            verdict = self.delegate(reviewer, draft, timeout=timeout)
            if verdict.strip().upper().startswith("PASS"):
                return draft
            self._log(f"round {round_no}: reviewer requested changes")
            draft = self.delegate(coder, f"{draft}\n\nFeedback: {verdict}", timeout=timeout)
        return draft

    def run_full_pipeline(self, task: str, max_rounds: int = 2, timeout: float = 30.0) -> Dict[str, str]:
        """researcher -> (coder <-> reviewer negotiation) -> writer"""
        self.broadcast(f"New task: {task[:120]}", type=MessageType.ANNOUNCE)
        brief = self.delegate("researcher", task, timeout=timeout)
        draft = self.negotiate(task=brief, max_rounds=max_rounds, timeout=timeout)
        final = self.delegate("writer", draft, timeout=timeout)
        self.broadcast("Task complete.", type=MessageType.ANNOUNCE)
        return {"researcher": brief, "coder": draft, "writer": final}

    def process(self, content: str, message: Message) -> Optional[str]:
        # The coordinator is normally driven programmatically (main.py);
        # if another agent TASKs it anyway, echo back what it would do.
        return f"Coordinator received: {content}"
