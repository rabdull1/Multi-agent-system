"""BaseAgent: every agent runs its own worker thread + inbox queue.

Communication primitives an agent gets for free:

* ``send(receiver, content, type=...)``     fire-and-forget 1-to-1 message
* ``broadcast(content)``                    message to all other agents
* ``publish(topic, content)``               message to topic subscribers only
* ``ask(receiver, content, timeout=...)``   blocking request/reply: sends a
  QUESTION/TASK tagged with a correlation id and waits for the ANSWER whose
  ``reply_to`` matches. Replies bypass the inbox queue, so an agent that is
  itself busy handling a message can still ``ask()`` another agent.

Subclasses override ``process(content, message) -> str``; the base class
turns TASK/QUESTION messages into ANSWER/RESULT replies automatically.
Override ``handle_message`` only if you need custom dispatch.
"""
from __future__ import annotations

import queue
import threading
from typing import Any, Callable, Dict, List, Optional

from .bus import MessageBus
from .message import Message, MessageType

LLMFn = Callable[[str, str], str]  # (system_prompt, user_prompt) -> text


class BaseAgent:
    def __init__(self, name: str, bus: MessageBus, role: str = "agent",
                 llm: Optional[LLMFn] = None, system_prompt: str = "",
                 verbose: bool = True):
        if not name or name == "*":
            raise ValueError("Agent name must be non-empty and not '*'")
        self.name = name
        self.bus = bus
        self.role = role
        self.llm = llm
        self.system_prompt = system_prompt or f"You are {name}, a {role} agent. Be concise and helpful."
        self.verbose = verbose
        self._inbox: "queue.Queue[Message]" = queue.Queue()
        self._waiters: Dict[str, Dict[str, Any]] = {}
        self._waiters_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.received: List[Message] = []

    # -- lifecycle --------------------------------------------------------
    def start(self) -> "BaseAgent":
        self.bus.register(self.name, self._deliver)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"agent-{self.name}", daemon=True)
        self._thread.start()
        self._log("started")
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None
        try:
            self.bus.unregister(self.name)
        except Exception:
            pass

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    # -- sending ----------------------------------------------------------
    def send(self, receiver: str, content: str, type: MessageType = MessageType.TASK,
             payload: Optional[Dict[str, Any]] = None, reply_to: Optional[str] = None,
             correlation_id: Optional[str] = None) -> Message:
        msg = Message(sender=self.name, receiver=receiver, content=content, type=type,
                      payload=payload or {}, reply_to=reply_to, correlation_id=correlation_id)
        self.bus.send(msg)
        return msg

    def broadcast(self, content: str, type: MessageType = MessageType.BROADCAST,
                  payload: Optional[Dict[str, Any]] = None) -> Message:
        msg = Message(sender=self.name, receiver="*", content=content, type=type, payload=payload or {})
        self.bus.broadcast(msg)
        return msg

    def publish(self, topic: str, content: str, type: MessageType = MessageType.ANNOUNCE) -> int:
        msg = Message(sender=self.name, receiver="*", content=content, type=type, payload={"topic": topic})
        return self.bus.publish(topic, msg)

    def ask(self, receiver: str, content: str, timeout: float = 30.0,
            type: MessageType = MessageType.QUESTION,
            payload: Optional[Dict[str, Any]] = None) -> Message:
        """Send a request and block until that agent replies (matched by reply_to)."""
        msg = Message(sender=self.name, receiver=receiver, content=content, type=type, payload=payload or {})
        waiter: Dict[str, Any] = {"event": threading.Event(), "message": None}
        with self._waiters_lock:
            self._waiters[msg.id] = waiter
        try:
            self.bus.send(msg)  # may raise LookupError for unknown agents
            if not waiter["event"].wait(timeout):
                raise TimeoutError(f"{self.name}: no reply from {receiver!r} within {timeout}s "
                                   f"(message {msg.id})")
            return waiter["message"]
        finally:
            with self._waiters_lock:
                self._waiters.pop(msg.id, None)

    # -- receiving --------------------------------------------------------
    def _deliver(self, message: Message) -> None:
        """Called synchronously by the bus on the sender's thread."""
        # Replies wake a blocked ask() immediately, even if our worker is busy.
        if message.reply_to:
            with self._waiters_lock:
                waiter = self._waiters.get(message.reply_to)
            if waiter is not None:
                waiter["message"] = message
                waiter["event"].set()
                return
        self._inbox.put(message)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                msg = self._inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            self.received.append(msg)
            try:
                self.handle_message(msg)
            except Exception as e:  # keep the worker alive; report back if we can
                self._log(f"ERROR handling {msg.type.value} from {msg.sender}: {e}")
                if msg.sender != self.name and msg.receiver in (self.name, "*"):
                    try:
                        self.send(msg.sender, f"Error: {e}", type=MessageType.ERROR, reply_to=msg.id)
                    except Exception:
                        pass

    def handle_message(self, message: Message) -> None:
        """Default dispatch: TASK/QUESTION/REQUEST_CHANGES -> process() -> reply."""
        if message.sender == self.name:
            return
        self._log(f"[{message.type.value}] from {message.sender}: {message.content[:90]!r}")
        if message.type in (MessageType.TASK, MessageType.QUESTION, MessageType.REQUEST_CHANGES):
            output = self.process(message.content, message)
            reply_type = MessageType.ANSWER if message.type == MessageType.QUESTION else MessageType.RESULT
            if output is not None:
                self.send(message.sender, output, type=reply_type, reply_to=message.id,
                          correlation_id=message.correlation_id)
        else:
            self.on_message(message)

    def on_message(self, message: Message) -> None:
        """Hook for BROADCAST / ANNOUNCE / RESULT messages. Default: ignore."""

    def process(self, content: str, message: Message) -> Optional[str]:
        """Override in subclasses. Default: LLM if configured, else echo."""
        if self.llm:
            return self.llm(self.system_prompt, content)
        return content

    def _log(self, text: str) -> None:
        if self.verbose:
            print(f"[{self.name}:{self.role}] {text}")
