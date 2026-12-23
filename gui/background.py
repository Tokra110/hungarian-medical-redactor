"""The one way to run work beside the window, and to stop it safely.

Qt aborts the whole program when a QThread object is deleted while it runs.
So a task belongs to no window: it stays in `_running` until it has ended.
"""

import logging
import os
import threading
import time

from PySide6.QtCore import QThread

STOP_SECONDS = 5  # a download on a dead network can hang much longer


def quit_now(exit_code: int = 0) -> None:
    """End the program without the work that still runs.

    Files are written through a temporary one, so none is left half done.
    """
    logging.shutdown()
    os._exit(exit_code)


class BackgroundTask(QThread):
    _running: set["BackgroundTask"] = set()

    def __init__(self):
        super().__init__(None)  # no parent: a closed window must not delete it
        self._stop_event = threading.Event()
        # A method of this object runs in the window's thread, after the work.
        self.finished.connect(self._forget)

    def launch(self) -> None:
        BackgroundTask._running.add(self)
        self.start()

    def stop(self) -> None:
        """Ask the work to end. It ends at its next check, not at once."""
        self._stop_event.set()

    @property
    def stopping(self) -> bool:
        return self._stop_event.is_set()

    def _forget(self) -> None:
        self.wait()
        BackgroundTask._running.discard(self)

    @classmethod
    def stop_and_wait_for_all(cls, timeout: float = STOP_SECONDS) -> bool:
        """Call once, after the event loop has ended. False: some work still runs."""
        end = time.monotonic() + timeout
        for task in list(cls._running):
            task.stop()
        for task in list(cls._running):
            if task.wait(max(0, round((end - time.monotonic()) * 1000))):
                cls._running.discard(task)
        return not cls._running
