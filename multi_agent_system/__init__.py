"""Multi-agent system: agents communicate through a MessageBus."""
from .agent import BaseAgent
from .agents import CoderAgent, ResearcherAgent, ReviewerAgent, WriterAgent
from .bus import MessageBus
from .message import Message, MessageType
from .orchestrator import CoordinatorAgent

__all__ = [
    "BaseAgent", "CoderAgent", "ResearcherAgent", "ReviewerAgent", "WriterAgent",
    "MessageBus", "Message", "MessageType", "CoordinatorAgent",
]
__version__ = "0.1.0"
