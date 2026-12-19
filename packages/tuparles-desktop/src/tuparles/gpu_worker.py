"""The CUDA engine's child process: the only way the card can truly sleep.

Dropping the model in-process frees the VRAM (2.3 GB → 215 MiB, measured) but
the CUDA context stays — ctranslate2 links its runtime statically, so there is
no `cudaDeviceReset` to call — and with it 21 open /dev/nvidia fds, so the PCI
device never leaves `active` and a hybrid laptop's dGPU never powers down. A
process exit is the one release the driver cannot refuse. So when idle unload is
on, the GPU engine lives here and the daemon holds only a pipe to it.

Protocol (private pipe, our own child, so pickle is fine): a frame is a 4-byte
big-endian length + a pickle. Parent sends ``(op, args)``; the child replies
``("ok", value, partial_language)`` or ``("err", message)``. The first frame the
child sends is ``("ready",)`` or ``("err", message)`` once the engine is built.
EOF-on-stdin means the parent is gone: exit, so a crashed daemon never orphans a
card-holding process.

stdout belongs to the protocol; native libraries print there, so fd 1 is
re-pointed at stderr (the journal) before anything loads.
"""

import importlib
import os
import pickle
import struct
import sys

DEFAULT_ENGINE = "tuparles.engine:GpuEngine"
ENGINE_ENV = "TUPARLES_GPU_WORKER_ENGINE"  # "module:attr"; tests point it at a fake


def send(stream, obj) -> None:
    payload = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(struct.pack(">I", len(payload)) + payload)
    stream.flush()


def recv(stream):
    """The next frame, or None on a clean EOF (the other side closed)."""
    header = stream.read(4)
    if len(header) < 4:
        return None
    (size,) = struct.unpack(">I", header)
    payload = stream.read(size)
    if len(payload) < size:
        return None
    return pickle.loads(payload)


def _load_factory():
    spec = os.environ.get(ENGINE_ENV) or DEFAULT_ENGINE
    module, _, attr = spec.partition(":")
    return getattr(importlib.import_module(module), attr)


def main() -> int:
    proto_out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)  # stray native prints go to the journal, not the protocol
    proto_in = sys.stdin.buffer
    try:
        engine = _load_factory()()
    except Exception as exc:  # the parent turns this into the CPU fallback
        send(proto_out, ("err", f"{type(exc).__name__}: {exc}"))
        return 1
    send(proto_out, ("ready",))
    while True:
        frame = recv(proto_in)
        if frame is None or frame[0] == "quit":
            return 0
        op, args = frame
        try:
            if op == "transcribe":
                value = engine.transcribe(*args)
            elif op == "transcribe_partial":
                value = engine.transcribe_partial(*args)
            elif op == "reset_partial_language":
                value = engine.reset_partial_language()
            else:
                raise ValueError(f"unknown op {op!r}")
            send(proto_out, ("ok", value, getattr(engine, "partial_language", None)))
        except Exception as exc:
            send(proto_out, ("err", f"{type(exc).__name__}: {exc}"))


if __name__ == "__main__":
    raise SystemExit(main())
