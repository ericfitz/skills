"""Stop work on a repository that takes too long or too much memory."""

import contextlib
import resource
import signal
import sys
import time

# shortcut: work over either is refused; the largest measured call graph takes 9 seconds and 330 MB. Raise them when a
# real repository needs more
_SECONDS = 300
_BYTES = 2 * 1024**3


class TooLarge(BaseException):
    """The work is over one of its limits; the message says which. Not an `Exception`: it may be raised at any point
    of the work, by the timer too, and no handler for what a file trips over may take it."""


@contextlib.contextmanager
def watched(what):
    """Raise ``TooLarge`` in what runs inside, named ``what``, once it has taken too long or too much memory.

    A timer asks every second, so it also stops a loop that no count of the work's own reaches, and asks again should
    one exception be lost.
    """
    started = time.monotonic()

    def check(_signal, _frame):
        if time.monotonic() - started > _SECONDS:
            raise TooLarge(f"{what} ran longer than {_SECONDS} seconds")
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if peak * (1 if sys.platform == "darwin" else 1024) > _BYTES:  # Linux counts KiB
            raise TooLarge(f"{what} used more than {_BYTES / 1024**3:g} GiB of memory")

    previous = signal.signal(signal.SIGALRM, check)
    try:
        signal.setitimer(signal.ITIMER_REAL, 1, 1)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
