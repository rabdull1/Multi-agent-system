"""Message types exchanged between agents."""
from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class MessageType(str, Enum):
    TASK = "TASK"                    # do this work, reply with a RESULT
    RESULT = "RESULT"                # finished work (reply to a TASK)
    QUESTION = "QUESTION"            # asks something, expects an ANSWER
    ANSWER = "ANSWER"                # reply to a QUESTION / TASK
    BROADCAST = "BROADCAST"          # to every other registered agent
    REQUEST_CHANGES = "REQUEST_CHANGES"  # negotiation: please revise
    ANNOUNCE = "ANNOUNCE"            # informational, no reply expected
    ERROR = "ERROR"


@dataclass
class Message:
    sender: str
    receiver: str  # agent name, or "*" for broadcast
    content: str = ""
    type: MessageType = MessageType.TASK
    payload: Dict[str, Any] = field(default_factory=dict)
    reply_to: Optional[str] = None        # id of the message being answered
    correlation_id: Optional[str] = None  # groups a request with its reply
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    timestamp: float = field(default_factory=time.time)

    def __post_init__(self):
        if isinstance(self.type, str):
            self.type = MessageType(self.type)
        if self.correlation_id is None:
            # A reply inherits the correlation of the message it answers.
            self.correlation_id = self.reply_to or self.id

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["type"] = self.type.value
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Message":
        return cls(
            sender=d["sender"], receiver=d["receiver"],
            content=d.get("content", ""), type=d.get("type", "TASK"),
            payload=d.get("payload", {}), reply_to=d.get("reply_to"),
            correlation_id=d.get("correlation_id"), id=d.get("id", uuid.uuid4().hex[:12]),
            timestamp=d.get("timestamp", time.time()),
        )

    def __str__(self) -> str:
        return f"{self.sender} -> {self.receiver} [{self.type.value}] {self.content[:80]!r}"
