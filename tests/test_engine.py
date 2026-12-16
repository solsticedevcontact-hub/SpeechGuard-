import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sg_engine as eng  # noqa: E402

SR = 44100


def _runs(*spans):
    return [[int(a * SR), int(b * SR)] for a, b in spans]


def test_short_gaps_untouched():
    p = eng.Params()
    runs = _runs((0.5, 1.0), (1.2, 1.8))          # صمت 0.2s < 0.3s
    n = int(2.5 * SR)
    rem = eng.build_removals(runs, n, SR, p)
    assert all(not (a > 1.0 * SR and b < 1.2 * SR) for a, b in rem)


def test_long_gap_keeps_minimum_pause():
    p = eng.apply_safe_mode(eng.Params())
    runs = _runs((0.5, 1.0), (2.0, 2.5))          # صمت 1.0s
    rem = eng.build_removals(runs, int(3 * SR), SR, p)
    inner = [r for r in rem if r[0] > 1.0 * SR and r[1] < 2.0 * SR]
    assert len(inner) == 1
    kept = 1.0 - (inner[0][1] - inner[0][0]) / SR
    assert kept >= p.pause_min_ms / 1000 - 1e-3


def test_pause_is_proportional():
    p = eng.Params()
    assert eng.target_pause_ms(400, p) < eng.target_pause_ms(1200, p) < eng.target_pause_ms(5000, p)
    assert eng.target_pause_ms(5000, p) == pytest.approx(p.pause_max_ms)


def test_speech_never_removed():
    x, sr, truth = eng._synth()
    for name in eng.PRESETS:
        if eng.PRESETS[name].get("cut_silence") is False:
            continue
        _, rep = eng.process_audio(x, sr, eng.params_from_preset(name))
        for a, b in rep["removed_regions_sec"]:
            for s, e in truth:
                assert min(b, e) - max(a, s) <= 0.001, (name, a, b, s, e)


def test_assemble_length_is_exact():
    x = np.random.default_rng(1).standard_normal((SR * 3, 1)).astype(np.float32) * 0.01
    p = eng.Params()
    rem = [(int(0.5 * SR), int(1.0 * SR)), (int(2.0 * SR), int(2.4 * SR))]
    y, removed = eng.assemble(x, rem, SR, p)
    assert len(y) == len(x) - sum(b - a for a, b in rem)
    assert len(removed) == 2


def test_crossfade_has_no_click():
    t = np.arange(SR * 3) / SR
    x = (0.2 * np.sin(2 * np.pi * 220 * t))[:, None].astype(np.float32)
    rem = [(int(1.0 * SR), int(1.5 * SR))]
    y, _ = eng.assemble(x, rem, SR, eng.Params())
    assert np.max(np.abs(np.diff(y[:, 0]))) < 0.2 * 2 * np.pi * 220 / SR * 3   # لا قفزات


def test_video_grid_alignment():
    fps = 30000 / 1001
    p = eng.Params(video_fps=fps)
    runs = _runs((0.5, 1.0), (3.0, 3.5))
    for a, b in eng.build_removals(runs, int(4.5 * SR), SR, p):
        for v in (a, b):
            if 0 < v < int(4.5 * SR):
                k = v / SR * fps
                assert abs(k - round(k)) < 0.01


def test_lufs_calibration():
    t = np.arange(SR * 3) / SR
    l = eng.integrated_lufs(np.sin(2 * np.pi * 997 * t)[:, None], SR)
    assert l == pytest.approx(-3.01, abs=0.15)


def test_no_speech_returns_untouched():
    x = np.zeros((SR * 2, 1), np.float32) + 1e-5 * np.random.default_rng(0).standard_normal((SR * 2, 1)).astype(np.float32)
    a = eng.analyze(x, SR, eng.Params(use_webrtc=False))
    assert a.removals == [] or a.warnings


def test_max_cut_preset_leaves_tiny_pause_and_cuts_more():
    x, sr, truth = eng._synth()
    base_p = eng.params_from_preset(eng.DEFAULT_PRESET)
    max_p = eng.params_from_preset("قص أقصى (وقفة بسيطة جداً)")
    _, r0 = eng.process_audio(x, sr, base_p)
    _, r1 = eng.process_audio(x, sr, max_p)
    assert r1["new_sec"] < r0["new_sec"]
    assert max_p.pause_max_ms <= 120
    for a, b in r1["removed_regions_sec"]:
        for s, e in truth:
            assert min(b, e) - max(a, s) <= 0.001
