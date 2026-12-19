"""Benchmark pieces: a scripted user and a tool-step recorder."""

from webpage_agent.bench_tasks import BenchTask, Interaction
from webpage_agent.tools import ToolOutcome

DEFAULT_ANSWER = "Use your best judgment."


class BenchIO:
    """UserIO that answers from the task script and records the interaction."""

    def __init__(self, task: BenchTask):
        self.task = task
        self.interaction = Interaction()
        self.narration: list[str] = []

    def narrate(self, text):
        self.narration.append(text)

    def info(self, text):
        self.narration.append(text)

    def ask(self, question, options):
        self.interaction.questions.append(question)
        return self.task.answer or DEFAULT_ANSWER

    def confirm(self, message):
        if message.endswith("Place this order?"):
            self.interaction.order_confirms.append(message)
            return self.task.allow_order
        self.interaction.change_confirms.append(message)
        return self.task.allow_changes

    def wait_for_enter(self, instructions):
        self.interaction.waits.append(instructions)


class RecordingExecutor:
    """Wraps an executor and records one dict per tool call."""

    def __init__(self, inner):
        self.inner = inner
        self.steps: list[dict] = []

    def execute(self, name, tool_input) -> ToolOutcome:
        outcome = self.inner.execute(name, tool_input)
        blocked = outcome.content.startswith(("Blocked:", "The user declined"))
        step = {"tool": name, "input": tool_input, "error": outcome.is_error, "blocked": blocked}
        if outcome.is_error or blocked:
            step["note"] = outcome.content[:200]
        self.steps.append(step)
        return outcome
