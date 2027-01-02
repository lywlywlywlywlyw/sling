"""Shared session-save throttling for the REPL and the TUI.

Both front ends persist the same ``version: 1`` session file.  Saving on
every tool call rewrites the whole file each time, so disk cost grows with
the square of the session length.  This throttle bounds that cost: callers
mark the session dirty whenever it changes, and a write happens at most
once per ``SAVE_INTERVAL`` seconds -- unless the caller forces one at a
point where losing the tail would hurt (turn end, compaction, exit,
switching sessions).

The trade-off is explicit: a crash can lose the not-yet-flushed tail
of the current turn.  While tool calls keep arriving that tail spans
at most about one interval, because each call re-checks the throttle;
but there is no background timer, so a single long-running call (or a
stalled model request) can leave a longer unflushed window.  Completed
turns are never in that window, because turn end always forces a
flush.
"""
import time

SAVE_INTERVAL = 2.0


class SaveThrottle:
    """Dirty flag plus a minimum interval between session-file writes."""

    def __init__(self, interval: float = SAVE_INTERVAL, clock=time.monotonic):
        self.interval = interval
        self._clock = clock
        self.dirty = False
        self._last_saved: float | None = None

    def mark_dirty(self) -> None:
        self.dirty = True

    def due(self, force: bool = False) -> bool:
        """True when a write should happen now.  The first write of a
        session is never throttled, so a new session materializes at once."""
        if not self.dirty:
            return False
        if force or self._last_saved is None:
            return True
        return self._clock() - self._last_saved >= self.interval

    def saved(self) -> None:
        self.dirty = False
        self._last_saved = self._clock()

    def reset(self) -> None:
        """Forget the previous session (after /new or /resume): the next
        session's first write is immediate again."""
        self.dirty = False
        self._last_saved = None
