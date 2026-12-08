import re


def find_id(snapshot: str, needle: str) -> int:
    """Return N from the first snapshot line matching `[N] <needle>`."""
    for line in snapshot.splitlines():
        m = re.match(r"\[(\d+)\] " + re.escape(needle), line)
        if m:
            return int(m.group(1))
    raise AssertionError(f"no element matching {needle!r} in snapshot:\n{snapshot}")


class FakeIO:
    """Scripted UserIO for tests; raises UserAbort when a script runs out."""

    def __init__(self, answers=(), confirms=()):
        self._answers = list(answers)
        self._confirms = list(confirms)
        self.narrations: list[str] = []
        self.infos: list[str] = []
        self.asked: list[tuple[str, list[str]]] = []
        self.confirm_messages: list[str] = []
        self.waits: list[str] = []

    def narrate(self, text):
        self.narrations.append(text)

    def info(self, text):
        self.infos.append(text)

    def ask(self, question, options):
        from webpage_agent.terminal import UserAbort

        self.asked.append((question, list(options)))
        if not self._answers:
            raise UserAbort()
        return self._answers.pop(0)

    def confirm(self, message):
        from webpage_agent.terminal import UserAbort

        self.confirm_messages.append(message)
        if not self._confirms:
            raise UserAbort()
        return self._confirms.pop(0)

    def wait_for_enter(self, instructions):
        self.waits.append(instructions)
