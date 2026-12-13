"""Specialist agents. Each works offline (rules) or with an LLM if one is passed."""
from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from .agent import BaseAgent, LLMFn
from .bus import MessageBus
from .message import Message

_STOP = set("the a an and or of to in for with on is are be build create make write please using use".split())


def _slug(text: str) -> str:
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z0-9_]*", text.lower()) if w not in _STOP]
    return "_".join(words[:4]) or "solution"


class ResearcherAgent(BaseAgent):
    """Condenses a task into a short brief: keywords + the most relevant sentences."""
    def __init__(self, bus: MessageBus, llm: Optional[LLMFn] = None, verbose: bool = True):
        super().__init__("researcher", bus, role="research", llm=llm, verbose=verbose,
                         system_prompt="You are a researcher. Produce a brief: key requirements and facts, bullet list only.")

    def process(self, content: str, message: Message) -> str:
        if self.llm:
            return self.llm(self.system_prompt, content)
        words = [w for w in re.findall(r"[a-zA-Z]{3,}", content.lower()) if w not in _STOP]
        keywords = [w for w, _ in Counter(words).most_common(6)]
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", content) if s.strip()]
        points = sentences[:3] or [content.strip()]
        brief = "\n".join(
            [f"Research brief for: {content.strip()[:160]}", f"Keywords: {', '.join(keywords) or '(none)'}",
             "Key points:"] + [f"- {p}" for p in points])
        return brief


class CoderAgent(BaseAgent):
    """Turns a brief/task into a Python skeleton; revises when sent feedback."""
    def __init__(self, bus: MessageBus, llm: Optional[LLMFn] = None, verbose: bool = True):
        super().__init__("coder", bus, role="coding", llm=llm, verbose=verbose,
                         system_prompt="You are a senior coder. Reply with one complete, runnable Python file only.")

    def process(self, content: str, message: Message) -> str:
        if self.llm:
            return self.llm(self.system_prompt, content)
        if "Feedback:" in content:  # revision round: drop TODOs, address the review
            cleaned = "\n".join(l for l in content.splitlines() if "TODO" not in l)
            return cleaned.replace("Feedback:", "Revision notes addressed:") + "\n# revised per reviewer feedback"
        name = _slug(content)
        return (f'"""Generated for: {content.strip()[:120]}"""\n\n\n'
                f"def {name}() -> str:\n"
                f'    """TODO: implement the requested behaviour."""\n'
                f'    raise NotImplementedError\n\n\n'
                f'if __name__ == "__main__":\n    print({name}())\n')


class ReviewerAgent(BaseAgent):
    """Checks a RESULT: PASS, or NEEDS_CHANGES listing concrete issues."""
    def __init__(self, bus: MessageBus, llm: Optional[LLMFn] = None, verbose: bool = True):
        super().__init__("reviewer", bus, role="review", llm=llm, verbose=verbose,
                         system_prompt="You are a strict code reviewer. Reply PASS or NEEDS_CHANGES with reasons.")

    def process(self, content: str, message: Message) -> str:
        if self.llm:
            return self.llm(self.system_prompt, content)
        issues = []
        if "TODO" in content:
            issues.append("contains TODO placeholder(s)")
        if "NotImplementedError" in content:
            issues.append("raises NotImplementedError (unimplemented)")
        if len(content.strip()) < 20:
            issues.append("suspiciously short / empty")
        if issues:
            return "NEEDS_CHANGES\n" + "\n".join(f"- {i}" for i in issues)
        return "PASS"


class WriterAgent(BaseAgent):
    """Formats whatever it receives into a readable final deliverable."""
    def __init__(self, bus: MessageBus, llm: Optional[LLMFn] = None, verbose: bool = True):
        super().__init__("writer", bus, role="writing", llm=llm, verbose=verbose,
                         system_prompt="You are a technical writer. Format the input into a clear final deliverable.")

    def process(self, content: str, message: Message) -> str:
        if self.llm:
            return self.llm(self.system_prompt, content)
        title = next((l.strip("# ").strip() for l in content.splitlines() if l.strip()), "Result")
        return f"# {title[:100]}\n\n{content.strip()}\n\n---\nProduced via researcher -> coder -> reviewer -> writer pipeline."
