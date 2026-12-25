"""OCR in its own process, where the kernel refuses to open any socket.

Native libraries can open connections that a Python-level guard never sees, so the model runtime runs behind the
sandbox's seccomp filter instead. Frames on stdin: height, width, rec_only, then RGB bytes. Replies: length, JSON.
"""
import json
import os
import socket
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sandbox"))
from guard import seccomp  # noqa: E402

if sys.platform == "linux":
    enforced = seccomp(block_all_sockets=True)
    try:
        socket.socket().close()
        enforced = False
    except PermissionError:
        pass
    if not enforced:
        sys.exit("OCR worker refused to start: the kernel did not apply the no-network filter")

import numpy as np  # noqa: E402
from rapidocr_onnxruntime import RapidOCR  # noqa: E402  (bundles its models, nothing to download)

replies = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)  # anything a library prints goes to the log, not into the reply stream
engine = RapidOCR()
while header := sys.stdin.buffer.read(9):
    h, w, rec_only = struct.unpack(">IIB", header)
    img = np.frombuffer(sys.stdin.buffer.read(h * w * 3), np.uint8).reshape(h, w, 3)[:, :, ::-1]
    result, _ = engine(img, use_det=False, use_cls=False, use_rec=True) if rec_only else engine(img)
    if rec_only:
        out = [[r[0], float(r[1])] for r in result or []]
    else:
        out = [[[[float(x), float(y)] for x, y in box], text, float(conf)] for box, text, conf in result or []]
    data = json.dumps(out).encode()
    replies.write(struct.pack(">I", len(data)) + data)
    replies.flush()
