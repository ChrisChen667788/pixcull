"""Spawn targets for speech tests. Child processes do not import pytest or the workbench."""


def recognizer_stub(pipe, cpu):
    import os

    while True:
        pipe.send("ready")
        try:
            samples, opts = pipe.recv()
        except EOFError:
            return
        if not cpu:
            os._exit(73)
        if samples is None:
            pipe.send("")
        else:
            pipe.send(str(len(samples)) if opts.get("language") == "ja" else None)


def stalled_recognizer(pipe, cpu):
    import time

    pipe.send("ready")
    pipe.recv()
    time.sleep(30)


def interruptible_stub(entered, pipe, cpu):
    import time

    while True:
        pipe.send("ready")
        try:
            samples, options = pipe.recv()
        except EOFError:
            return
        if "cancel_event" in options:
            raise AssertionError("A threading.Event must stay in the parent")
        if samples is not None and options["language"] == "ja":
            entered.set()
            time.sleep(30)
        pipe.send("pick eight photos")


def mandarin_stub(blocked, entered, resume, pipe, cpu):
    while True:
        pipe.send("ready")
        try:
            samples, options = pipe.recv()
        except EOFError:
            return
        assert cpu and not options
        if (samples is None) == blocked and not entered.is_set():
            entered.set()
            # Terminating a process inside Event.wait() may strand its semaphore.
            import time

            deadline = time.monotonic() + 20
            while not resume.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
        pipe.send("" if samples is None else "停止收音" if len(samples) == 8000 else "挑七张")


def inspect_pcm(samples, options, cpu):
    """Substitute only the speech model, retaining the real worker transport."""
    import hashlib

    if samples is None:
        return ""
    assert cpu and samples.ndim == 1 and samples.dtype.name == "float32"
    assert samples.flags.writeable
    return options["language"] + "/" + hashlib.sha256(samples.tobytes()).hexdigest()
