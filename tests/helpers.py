import re


def find_id(snapshot: str, needle: str) -> int:
    """Return N from the first snapshot line matching `[N] <needle>`."""
    for line in snapshot.splitlines():
        m = re.match(r"\[(\d+)\] " + re.escape(needle), line)
        if m:
            return int(m.group(1))
    raise AssertionError(f"no element matching {needle!r} in snapshot:\n{snapshot}")
