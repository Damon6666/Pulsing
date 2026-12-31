"""Waiting out a machine that is out of file handles.

A shared box can run out of file handles system-wide (``ENFILE``) when another job
leaks them. A process that opens a file at that moment fails; for the director that
means losing a run an hour long over a condition that is gone minutes later. The
director's own writes -- the ledger and the checkpoint -- wait for it instead.
"""

from __future__ import annotations

import errno
import time

OUT_OF_HANDLES = (errno.ENFILE, errno.EMFILE)
# about ten minutes in all: the limit is usually back within minutes
WAITS = (1, 2, 4, 8, 16, 30, 60, 60, 60, 60, 60, 60, 60, 60)


def retry(action, waits=WAITS):
    """Call `action` until it stops failing for want of a file handle.

    Any other error is raised at once, and so is the last one if the waits run out.
    """
    for seconds in waits:
        try:
            return action()
        except OSError as error:
            if error.errno not in OUT_OF_HANDLES:
                raise
            time.sleep(seconds)
    return action()
