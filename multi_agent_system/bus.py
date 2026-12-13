"""MessageBus: the communication backbone every agent talks through.

Agents never call each other directly. They register a delivery callback
with the bus and exchange ``Message`` objects:

* ``send(msg)``        -- 1-to-1 delivery to ``msg.receiver``
* ``broadcast(msg)``   -- delivery to every registered agent except the sender
* topics               -- ``publish(topic, msg)`` reaches only subscribers

Delivery is synchronous (the callback runs on the sender's thread, so an
agent just enqueues), thread-safe, and every message is kept in ``history``
(and optionally appended as JSONL to ``log_file``) for tracing.

Unknown receivers raise ``LookupError`` (recorded in ``undelivered``)
instead of silently dropping the message or hanging a request/reply.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

from .message import Message, MessageType

DeliveryCallback = Callable[[Message], None]


class MessageBus:
    def __init__(self, name: str = "default", log_file: Optional[str] = None):
        self.name = name
        self._agents: Dict[str, DeliveryCallback] = {}
        self._topics: Dict[str, Set[str]] = {}
        self._lock = threading.RLock()
        self.history: List[Message] = []
        self.undelivered: List[Message] = []
        self._log_file = Path(log_file) if log_file else None
        if self._log_file:
            self._log_file.parent.mkdir(parents=True, exist_ok=True)

    # -- registration -----------------------------------------------------
    def register(self, agent_name: str, callback: DeliveryCallback) -> None:
        with self._lock:
            if agent_name in self._agents:
                raise ValueError(f"Agent {agent_name!r} is already registered on bus {self.name!r}")
            self._agents[agent_name] = callback

    def unregister(self, agent_name: str) -> None:
        with self._lock:
            self._agents.pop(agent_name, None)
            for subs in self._topics.values():
                subs.discard(agent_name)

    @property
    def agents(self) -> List[str]:
        with self._lock:
            return list(self._agents.keys())

    def subscribe(self, topic: str, agent_name: str) -> None:
        with self._lock:
            self._topics.setdefault(topic, set()).add(agent_name)

    def unsubscribe(self, topic: str, agent_name: str) -> None:
        with self._lock:
            self._topics.get(topic, set()).discard(agent_name)

    # -- routing ----------------------------------------------------------
    def send(self, message: Message) -> Message:
        """Deliver to one agent (or broadcast if receiver == '*'). Unknown -> LookupError."""
        if message.receiver == "*":
            return self.broadcast(message)
        with self._lock:
            callback = self._agents.get(message.receiver)
            self._record(message)
            if callback is None:
                self.undelivered.append(message)
        if callback is None:
            raise LookupError(
                f"Unknown agent {message.receiver!r} on bus {self.name!r}. "
                f"Registered: {self.agents}"
            )
        callback(message)
        return message

    def broadcast(self, message: Message) -> Message:
        if message.receiver != "*":
            message.receiver = "*"
        if message.type == MessageType.TASK:
            message.type = MessageType.BROADCAST
        with self._lock:
            targets = {n: cb for n, cb in self._agents.items() if n != message.sender}
            self._record(message)
        for cb in targets.values():
            cb(message)
        return message

    def publish(self, topic: str, message: Message) -> int:
        """Deliver to subscribers of ``topic`` (excluding the sender). Returns count."""
        with self._lock:
            names = self._topics.get(topic, set()) - {message.sender}
            targets = [self._agents[n] for n in names if n in self._agents]
            self._record(message)
        for cb in targets:
            cb(message)
        return len(targets)

    # -- introspection ----------------------------------------------------
    def _record(self, message: Message) -> None:
        self.history.append(message)
        if self._log_file:
            try:
                with open(self._log_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(message.to_dict()) + "\n")
            except OSError:
                pass  # logging must never break delivery

    def get_history(self, sender: Optional[str] = None, receiver: Optional[str] = None,
                    type: Optional[MessageType] = None) -> List[Message]:
        with self._lock:
            out = list(self.history)
        if sender:
            out = [m for m in out if m.sender == sender]
        if receiver:
            out = [m for m in out if m.receiver == receiver]
        if type:
            out = [m for m in out if m.type == type]
        return out

    def trace(self) -> str:
        with self._lock:
            lines = [f"[{i:02d}] {m.sender} -> {m.receiver} [{m.type.value}] {m.content[:70]!r}"
                     for i, m in enumerate(self.history)]
        return "\n".join(lines) or "(no messages)"
