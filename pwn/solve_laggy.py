#!/usr/bin/env python3
"""Recover Laggy Tetris' leaked PRNG state, plan a replay, and submit it.

Requires: pip install requests z3-solver; g++ available on PATH.
Usage: python3 solve_laggy.py http://34.14.161.157:8081
Keep laggy_tetris_solver.cpp beside this script.
"""
import json
import pathlib
import subprocess
import sys
import time

import requests
from z3 import BitVec, BitVecVal, LShR, Solver, sat


def next_state(state):
    x, y = state
    t = (x ^ ((x << 23) & ((1 << 64) - 1))) & ((1 << 64) - 1)
    return y, (t ^ y ^ (t >> 18) ^ (y >> 5)) & ((1 << 64) - 1)


def recover(scores):
    s0, s1 = BitVec("s0", 64), BitVec("s1", 64)
    state = (s0, s1)
    z3 = Solver()
    for score in scores:
        x, y = state
        t = x ^ (x << 23)
        state = (y, t ^ y ^ LShR(t, 18) ^ LShR(y, 5))
        output = state[0] + state[1]
        z3.add(LShR(output, 12) == BitVecVal(score, 64))
    if z3.check() != sat:
        raise RuntimeError("Could not recover state from scores")
    model = z3.model()
    initial = (model[s0].as_long(), model[s1].as_long())
    after_scores = initial
    for _ in scores:
        after_scores = next_state(after_scores)
    return initial, after_scores


def main(base_url):
    here = pathlib.Path(__file__).resolve().parent
    source = here / "laggy_tetris_solver.cpp"
    binary = here / "laggy_tetris_solver"
    if not source.exists():
        raise SystemExit(f"Missing companion source: {source}")

    # Compile before creating the time-limited game session.
    subprocess.run(["g++", "-O3", "-std=c++17", str(source), "-o", str(binary)], check=True)
    session = requests.Session()
    started = time.monotonic()
    start = session.post(base_url.rstrip("/") + "/api/start", json={}, timeout=10)
    start.raise_for_status()
    data = start.json()
    print("Opening deal:", data["deal"])
    print("Leaked scores:", data["scores"])

    initial, post_scores = recover(data["scores"])
    print("Recovered initial RNG state:", initial)
    print("RNG state after score leak:", post_scores)

    run = subprocess.run(
        [str(binary), str(post_scores[0]), str(post_scores[1])],
        capture_output=True,
        text=True,
        timeout=90,
        check=True,
    )
    windows = run.stdout.splitlines()
    if not windows or len(windows) > data["max_windows"]:
        raise RuntimeError("Planner returned an invalid window count")
    if any(len(w) > data["max_actions"] for w in windows):
        raise RuntimeError("Planner returned a window exceeding the action limit")
    print("Plan:", len(windows), "windows; action counts:", [len(w) for w in windows])

    # /api/play checks all submitted windows against the session's elapsed time.
    minimum_elapsed = len(windows) * data["window_ms"] / 1000 - 0.5 + 1.2
    delay = minimum_elapsed - (time.monotonic() - started)
    if delay > 0:
        time.sleep(delay)

    payload = {"token": data["token"], "windows": windows}
    for attempt in range(5):
        response = session.post(base_url.rstrip("/") + "/api/play", json=payload, timeout=20)
        if response.status_code != 425:
            break
        time.sleep(0.5)
    print("Replay response:", response.status_code)
    print(json.dumps(response.json(), indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} BASE_URL")
    main(sys.argv[1])
