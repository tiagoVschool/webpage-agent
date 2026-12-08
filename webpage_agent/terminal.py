from typing import Callable, Protocol


class UserAbort(Exception):
    """The user ended input (EOF / Ctrl-C)."""


class UserIO(Protocol):
    def narrate(self, text: str) -> None: ...
    def info(self, text: str) -> None: ...
    def ask(self, question: str, options: list[str]) -> str: ...
    def confirm(self, message: str) -> bool: ...
    def wait_for_enter(self, instructions: str) -> None: ...


class TerminalIO:
    def __init__(self, input_fn: Callable[[str], str] = input, output_fn: Callable[..., None] = print):
        self._input = input_fn
        self._out = output_fn

    def _read(self, prompt: str = "") -> str:
        try:
            return self._input(prompt)
        except (EOFError, KeyboardInterrupt):
            raise UserAbort() from None

    def narrate(self, text: str) -> None:
        self._out(f"[agent] {text}")

    def info(self, text: str) -> None:
        self._out(text)

    def ask(self, question: str, options: list[str]) -> str:
        n = len(options)
        self._out(question)
        for i, opt in enumerate(options, 1):
            self._out(f"  {i}) {opt}")
        self._out(f"  {n + 1}) Something else (type it)")
        while True:
            line = self._read("> ").strip()
            if not line:
                continue
            if line.isdigit():
                k = int(line)
                if 1 <= k <= n:
                    return options[k - 1]
                if k == n + 1:
                    while True:
                        text = self._read("Type it: ").strip()
                        if text:
                            return text
                continue
            return line

    def confirm(self, message: str) -> bool:
        return self._read(f"[!] {message} [y/N]: ").strip().lower() in ("y", "yes")

    def wait_for_enter(self, instructions: str) -> None:
        self._out(instructions)
        self._out("Press Enter here when you're done.")
        self._read()
