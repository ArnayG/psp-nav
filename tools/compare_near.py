#!/usr/bin/env python3
"""Check that a rebuilt zone's near content (lod 0 + lod 1) equals a reference pak triangle for
triangle (per chunk and submesh kind, order-independent). Used to prove that adding far LODs left
Stanford's detailed geometry unchanged.

    tools/.venv/bin/python tools/compare_near.py REF.pak data/zones/stanford/chunks.pak
"""
import struct
import sys

import numpy as np

import pnfmt as F


def tris(blob, near_only):
    _, _, ns, _, _, _, _ = struct.unpack_from("<4sHHhhHH", blob, 0)
    off, out = 40, {}
    for _ in range(ns):
        kind, _, lod, n = struct.unpack_from("<BBHI", blob, off)
        off += 8
        raw = np.frombuffer(blob, np.uint8, 16 * n, off).reshape(-1, 48)
        off += 16 * n
        if near_only and lod == 2:
            continue
        out.setdefault(kind, []).append(raw)
    return {k: np.sort(np.concatenate(v).view("V48").ravel()) for k, v in out.items()}, blob[off:]


def main(ref, new):
    _, A = F.read_pak(ref)
    _, B = F.read_pak(new)
    assert set(A) == set(B), "chunk sets differ"
    bad = 0
    for k in sorted(A):
        ta, ca = tris(A[k], False)
        tb, cb = tris(B[k], True)
        same = set(ta) == set(tb) and all(len(ta[x]) == len(tb[x]) and (ta[x] == tb[x]).all() for x in ta) and ca == cb
        if not same:
            bad += 1
            if bad <= 5:
                print("differs:", k, {x: len(v) for x, v in ta.items()}, {x: len(v) for x, v in tb.items()}, ca == cb)
    print(f"{len(A) - bad}/{len(A)} chunks identical near content")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
