"""The pinned L1 renderer in its own process, so a running render never starves Khipu.

Protocol (stdin): one JSON line {"recipe": <Recipe>, "seconds": <remaining allowance>,
"parent": <pid>} followed by the input WAV bytes. Stdout: one JSON line, then the output
bytes when the line says "ok". SIGTERM (cancellation), the allowance and the parent's exit
each stop the render at its next check; nothing is written anywhere else.
"""

import json
import os
import signal
import sys
import time

from fastapi import HTTPException

from .contracts import Recipe
from .dsp import render

STOP = {"signal": False}


def main():
    signal.signal(signal.SIGTERM, lambda *_: STOP.__setitem__("signal", True))
    stream = sys.stdin.buffer
    header = json.loads(stream.readline())
    data = stream.read()
    recipe = Recipe.model_validate(header["recipe"])
    deadline = time.monotonic() + float(header["seconds"])
    parent = int(header["parent"])

    def stopped():
        return STOP["signal"] or time.monotonic() > deadline or os.getppid() != parent

    out = sys.stdout.buffer
    try:
        output, measurements = render(data, recipe, stopped)
        out.write(
            json.dumps(dict(state="ok", measurements=measurements, bytes=len(output))).encode()
            + b"\n"
        )
        out.write(output)
    except HTTPException as exc:
        reason = (
            "cancelled"
            if STOP["signal"]
            else "deadline"
            if time.monotonic() > deadline
            else "refused"
        )
        out.write(
            json.dumps(dict(state=reason, status=exc.status_code, detail=exc.detail)).encode()
            + b"\n"
        )
    out.flush()


if __name__ == "__main__":
    main()
