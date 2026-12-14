"""Focused regressions for publication races and duration-independent audit helpers."""
import json
import subprocess

import numpy as np
import pytest

from scripts.ai_arrangement import rhythmic_overlap
from scripts.ai_history import git, reserve
from scripts.ai_quality import same_cue, scan
from soundtrack.common import RATE


def test_signature_catches_gain_equivalent_shape_but_not_unrelated_audio():
    pattern = [2, 1, -1, 4]
    first = {"seed": 1, "sha256": "a", "signature": {"seconds": 30, "shape": pattern}}
    close = {"seed": 2, "sha256": "b", "signature": {"seconds": 30, "shape": [4, 2, -2, 8]}}
    other = {"seed": 3, "sha256": "c", "signature": {"seconds": 30, "shape": [4, -2, 2, 0]}}
    assert same_cue(first, close)
    assert not same_cue(first, other)


def test_pulse_and_transition_with_generated_clicks():
    sr = 6000
    audio = np.zeros(12 * sr)
    audio[::sr // 2] = 1
    measured = scan(audio, target_bpm=120)
    assert measured["bpm"] == 120 and measured["confidence"] >= 0.18
    a = np.zeros((4 * RATE, 2))
    b = np.zeros((4 * RATE, 2))
    for clip in (a, b):
        for i in range(0, len(clip), RATE // 2):
            clip[i:i + 1000] = 0.5
    assert 0 < rhythmic_overlap(a, b) <= RATE


def test_history_preserves_concurrent_reservation(tmp_path, monkeypatch):
    bare, left, right = (tmp_path / name for name in ("remote", "left", "right"))
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(bare), str(left)], check=True, capture_output=True)
    git(left, "checkout", "-b", "ai-cue-history")
    git(left, "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "--allow-empty", "-m", "Initialize")
    git(left, "push", "origin", "HEAD:ai-cue-history")
    subprocess.run(["git", "clone", "-b", "ai-cue-history", str(bare), str(right)],
                   check=True, capture_output=True)
    for repo, seed in ((left, 1), (right, 2)):
        (repo / f"{seed}.json").write_text(json.dumps(
            {"run_id": str(seed), "cues": [{"seed": seed, "sha256": str(seed)}]}))
    from scripts import ai_history
    once = False

    def racing_push(directory, *args, **kwargs):
        nonlocal once
        if directory == left and args[0] == "push" and not once:
            once = True
            reserve(right, "2")
        return git(directory, *args, **kwargs)

    monkeypatch.setattr(ai_history, "git", racing_push)
    reserve(left, "1")
    assert once
    assert {p.name for p in left.glob("*.json")} == {"1.json", "2.json"}

    (left / "3.json").write_text(json.dumps({"run_id": "3", "cues": [{"seed": 3, "sha256": "1"}]}))
    with pytest.raises(RuntimeError, match="reserved"):
        reserve(left, "3")
