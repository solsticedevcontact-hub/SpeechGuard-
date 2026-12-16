# -*- coding: utf-8 -*-
"""
حارس الكلام | SpeechGuard — المحرك (Engine) v2.1
================================================
كل منطق معالجة الصوت هنا (من غير أي واجهة)، عشان الواجهة والـ CLI يستخدموه.

خط المعالجة (الترتيب مهم لسلامة الحواف):
    فلتر Rumble -> كشف الكلام (على الصوت الأصلي!) -> وقفات متناسبة -> قص بـ Crossfade حقيقي
    -> تقليل الضوضاء (على الأجزاء المحتفظ بيها فقط وبالتوازي) -> تسوية -> ضغط معتدل
    -> Presence اختياري -> LUFS -> Limiter بدون Clipping

الجديد في v2.1:
    * الكشف على الصوت الأصلي قبل تقليل الضوضاء: الحروف الهوائية الخافتة (ه ف س) مبتضيعش.
    * وقفات متناسبة: الصمت القصير بيتساب زي ما هو، والطويل بيتقلّص لوقفة تتناسب مع طوله.
      كده الكلمات عمرها ما بتلزق في بعض، ومفيش «وقفة روبوتية» ثابتة.
    * Crossfade حقيقي (متساوي القدرة) جوه الصمت بس، بدل الـ fade-out/fade-in اللي كان بيعمل نقرة.
    * الفيديو: قص على حدود الفريمات بمعدل ثابت (CFR) = مفيش فريم بيضيع والصوت والصورة متزامنين،
      وتسريع بكرت الشاشة (NVENC / QSV / AMF) لو موجود.
    * أسرع: تقليل الضوضاء بيتطبّق على الأجزاء المحتفظ بيها بس وبمعالجة متوازية (Threads).
    * ffmpeg متضمّن مع نسخة الـ EXE، وبدون نوافذ CMD بتظهر.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from scipy import signal
from scipy.ndimage import (label, maximum_filter1d, median_filter,
                           minimum_filter1d, uniform_filter1d)

__version__ = "2.2.0"
EPS = 1e-12
AUDIO_EXTS = (".wav", ".mp3", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".wma")
VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v")


def db(x):
    return 10.0 * np.log10(np.asarray(x) + EPS)


class Cancelled(Exception):
    """بيتطلع لما المستخدم يدوس إيقاف."""


def _check(cancel: Optional[threading.Event]):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _noop(*a, **k):
    pass


# ───────────────────────────── ffmpeg ─────────────────────────────
_FFMPEG: Optional[str] = None


def find_ffmpeg() -> Optional[str]:
    """بيدوّر: متغير بيئة -> المتضمّن جوه الـ EXE -> جنب البرنامج -> PATH."""
    global _FFMPEG
    if _FFMPEG:
        return _FFMPEG
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    cands = [os.environ.get("SPEECHGUARD_FFMPEG", "")]
    for base in (getattr(sys, "_MEIPASS", None),
                 os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else None,
                 os.path.dirname(os.path.abspath(__file__))):
        if base:
            cands.append(os.path.join(base, name))
            cands.append(os.path.join(base, "ffmpeg", name))
    cands.append(shutil.which("ffmpeg") or "")
    for c in cands:
        if c and os.path.isfile(c):
            _FFMPEG = c
            return c
    return None


def _need_ffmpeg() -> str:
    f = find_ffmpeg()
    if not f:
        raise RuntimeError("الصيغة دي محتاجة ffmpeg (نسخة الـ EXE الرسمية جاية بيه جاهز). "
                           "لو بتشغّل من الكود: نزّله وحطه في الـ PATH أو استخدم WAV/FLAC.")
    return f


def _sp_kwargs() -> dict:
    """منع ظهور نافذة CMD وإصلاح خطأ stdin في برنامج --noconsole على ويندوز."""
    kw = dict(stdin=subprocess.DEVNULL)
    if os.name == "nt":
        kw["creationflags"] = 0x08000000        # CREATE_NO_WINDOW
    return kw


def _run(cmd: List[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, **{**_sp_kwargs(), **kw})


def _have_ffmpeg() -> bool:
    return find_ffmpeg() is not None


# ───────────────────────────── المعاملات ─────────────────────────────
@dataclass
class Params:
    cut_silence: bool = True                    # False = تنضيف وتسوية من غير قص
    # --- الوقفات المتناسبة ---
    min_silence_ms: float = 300.0               # أقصر صمت يتقصّر. الأقصر منه بيتساب زي ما هو
    pause_min_ms: float = 200.0                 # الوقفة المتروكة لأقصر صمت بيتقصّر
    pause_max_ms: float = 500.0                 # الوقفة المتروكة لأطول صمت
    pause_full_ms: float = 2500.0               # الصمت اللي عنده الوقفة توصل للحد الأقصى
    pad_before_ms: float = 45.0                 # هامش أمان قبل الكلام (ف، ه، ث، همزة)
    pad_after_ms: float = 70.0                  # هامش أمان بعد الكلام (نهايات الكلمات، التنفس)
    crossfade_ms: float = 8.0                   # Crossfade عند كل قصة (جوه الصمت)
    lead_keep_ms: float = 150.0                 # الصمت المتساب في أول الملف
    tail_keep_ms: float = 350.0                 # الصمت المتساب في آخر الملف
    silence_thresh_db: Optional[float] = None   # None = تلقائي
    thresh_offset_db: float = 0.0               # حساسية: سالب = أأمن (الأصوات الخافتة تتحسب كلام)
    noise_reduction_strength: float = 0.4       # 0..1
    highpass_hz: float = 70.0                   # 0 = مقفول (يشيل الرمبل/الهمهمة)
    presence_db: float = 0.0                    # رفعة وضوح خفيفة (0..4)
    do_normalize: bool = True                   # False = من غير تسوية مستوى
    target_db: float = -18.0                    # RMS للكلام الفعلي (dBFS)
    target_lufs: Optional[float] = None         # لو محدد: يستخدم LUFS حقيقي
    comp_threshold_db: float = -26.0
    comp_ratio: float = 2.0
    ceiling_db: float = -1.0
    min_speech_ms: float = 30.0
    use_webrtc: bool = True
    webrtc_aggressiveness: int = 1
    safe_speech_mode: bool = True
    video_fps: Optional[float] = None           # بيتحدد تلقائي في وضع الفيديو (القص على الفريمات)
    workers: int = 0                            # 0 = تلقائي (عدد أنوية المعالج)


PRESETS: Dict[str, Dict] = {
    "متوازن (موصى به)": {},
    "يوتيوب سريع": dict(min_silence_ms=250, pause_min_ms=130, pause_max_ms=300,
                        pad_before_ms=40, pad_after_ms=60, noise_reduction_strength=0.4,
                        target_lufs=-14.0),
    "بودكاست طبيعي": dict(min_silence_ms=450, pause_min_ms=300, pause_max_ms=700,
                          pad_before_ms=50, pad_after_ms=80, noise_reduction_strength=0.3,
                          target_lufs=-16.0, presence_db=1.5),
    "حذر جداً (إلقاء بطيء / تلاوة)": dict(min_silence_ms=600, pause_min_ms=400, pause_max_ms=900,
                                          pad_before_ms=70, pad_after_ms=100,
                                          noise_reduction_strength=0.2, thresh_offset_db=-2.0,
                                          target_lufs=-18.0),
    "قص أقصى (وقفة بسيطة جداً)": dict(min_silence_ms=150, pause_min_ms=100, pause_max_ms=120,
                                      pad_before_ms=35, pad_after_ms=50, lead_keep_ms=60,
                                      tail_keep_ms=150, noise_reduction_strength=0.4,
                                      target_lufs=-16.0),
    "تنضيف فقط (من غير قص)": dict(cut_silence=False, noise_reduction_strength=0.45,
                                  target_lufs=-16.0, presence_db=1.0),
}
DEFAULT_PRESET = "متوازن (موصى به)"


def params_from_preset(name: str, **overrides) -> Params:
    d = dict(PRESETS.get(name, {}))
    d.update(overrides)
    return Params(**d)


def apply_safe_mode(p: Params) -> Params:
    """بيفرض حدود دنيا/قصوى آمنة. لو الوضع مقفول بيرجع المعاملات زي ما هي."""
    if not p.safe_speech_mode:
        return p
    q = dataclasses.replace(p)
    q.min_silence_ms = max(q.min_silence_ms, 150.0)      # صمت أقصر من كده مبيتلمسش أبداً
    q.pause_min_ms = max(q.pause_min_ms, 100.0)          # الكلمات مبتلزقش
    q.pause_max_ms = max(q.pause_max_ms, q.pause_min_ms)
    q.pad_before_ms = max(q.pad_before_ms, 35.0)
    q.pad_after_ms = max(q.pad_after_ms, 50.0)
    q.crossfade_ms = float(np.clip(q.crossfade_ms, 5.0, 12.0))
    q.noise_reduction_strength = float(np.clip(q.noise_reduction_strength, 0.0, 0.6))
    q.min_speech_ms = min(q.min_speech_ms, 40.0)
    q.comp_ratio = float(np.clip(q.comp_ratio, 1.0, 3.0))
    q.ceiling_db = min(q.ceiling_db, -0.5)
    q.highpass_hz = float(np.clip(q.highpass_hz, 0.0, 100.0))
    q.presence_db = float(np.clip(q.presence_db, 0.0, 4.0))
    q.thresh_offset_db = float(np.clip(q.thresh_offset_db, -12.0, 3.0))
    return q


def _workers(p: Params) -> int:
    return p.workers if p.workers > 0 else max(1, min(8, os.cpu_count() or 2))


# ───────────────────────────── القراءة والكتابة ─────────────────────────────
def read_audio(path: str) -> Tuple[np.ndarray, int]:
    """بيرجع (samples[n, ch] float32, sr). بيقبل أي صوت/فيديو لو ffmpeg موجود."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in VIDEO_EXTS:
        try:
            import soundfile as sf
            x, sr = sf.read(path, always_2d=True, dtype="float32")
            return x, sr
        except Exception:
            pass
        if ext == ".wav":
            try:
                from scipy.io import wavfile
                sr, x = wavfile.read(path)
                if x.dtype.kind == "i":
                    x = x.astype(np.float32) / float(np.iinfo(x.dtype).max + 1.0)
                elif x.dtype.kind == "u":
                    x = (x.astype(np.float32) - 128.0) / 128.0
                else:
                    x = x.astype(np.float32)
                return (x[:, None] if x.ndim == 1 else x), sr
            except Exception:
                pass
    ff = _need_ffmpeg()
    with tempfile.TemporaryDirectory() as td:
        tmp = os.path.join(td, "in.wav")
        r = _run([ff, "-y", "-v", "error", "-i", path, "-vn", "-map", "0:a:0", "-c:a", "pcm_f32le", tmp],
                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg مقدرش يقرا الصوت من الملف: " +
                               r.stderr.decode("utf-8", "ignore")[-200:])
        try:
            import soundfile as sf
            x, sr = sf.read(tmp, always_2d=True, dtype="float32")
        except Exception:
            from scipy.io import wavfile
            sr, x = wavfile.read(tmp)
            x = x.astype(np.float32)
            x = x[:, None] if x.ndim == 1 else x
        return x, sr


def _write_wav(path: str, x: np.ndarray, sr: int, bits: int = 24) -> None:
    try:
        import soundfile as sf
        sub = {16: "PCM_16", 24: "PCM_24", 32: "FLOAT"}.get(bits, "PCM_24")
        fmt = "FLAC" if path.lower().endswith(".flac") else None
        if fmt == "FLAC" and bits == 32:
            sub = "PCM_24"
        sf.write(path, x, sr, subtype=sub, format=fmt)
        return
    except ImportError:
        pass
    from scipy.io import wavfile
    if path.lower().endswith(".flac"):
        raise RuntimeError("FLAC محتاج مكتبة soundfile (pip install soundfile).")
    if bits == 32:
        wavfile.write(path, sr, x.astype(np.float32))
    else:
        wavfile.write(path, sr, (x * 32767.0).astype(np.int16))


def write_audio(path: str, x: np.ndarray, sr: int, bits: int = 24, mp3_quality: int = 2) -> None:
    ext = os.path.splitext(path)[1].lower()
    x = np.clip(x, -1.0, 1.0)
    if ext in (".mp3", ".m4a", ".aac", ".ogg", ".opus"):
        ff = _need_ffmpeg()
        with tempfile.TemporaryDirectory() as td:
            tmp = os.path.join(td, "o.wav")
            _write_wav(tmp, x, sr, 24)
            codec = ["-q:a", str(mp3_quality)] if ext == ".mp3" else ["-b:a", "192k"]
            r = _run([ff, "-y", "-v", "error", "-i", tmp, *codec, path],
                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if r.returncode != 0:
                raise RuntimeError("فشل حفظ الصيغة المضغوطة: " + r.stderr.decode("utf-8", "ignore")[-200:])
    else:
        _write_wav(path, x, sr, bits)


# ───────────────────────────── فلاتر مساعدة + LUFS ─────────────────────────────
def highpass(x: np.ndarray, sr: int, hz: float) -> np.ndarray:
    """High-pass صفري الطور (زيرو فيز) عشان ميبوّظش الحواف."""
    if hz <= 0 or hz >= sr / 2.2:
        return x
    sos = signal.butter(2, hz / (sr / 2.0), "high", output="sos")
    return signal.sosfiltfilt(sos, x, axis=0)


def presence_boost(x: np.ndarray, sr: int, gain_db: float) -> np.ndarray:
    """رفعة ناعمة (peaking ~3.5kHz) بتزود وضوح الكلام من غير حدة."""
    if gain_db <= 0.01:
        return x
    f0, Q = 3500.0, 0.8
    if f0 >= sr / 2.2:
        return x
    A = 10 ** (gain_db / 40.0)
    w0 = 2 * np.pi * f0 / sr
    al = np.sin(w0) / (2 * Q)
    cw = np.cos(w0)
    b = np.array([1 + al * A, -2 * cw, 1 - al * A])
    a = np.array([1 + al / A, -2 * cw, 1 - al / A])
    return signal.lfilter(b / a[0], a / a[0], x, axis=0)


# ───────────────────────────── LUFS (BS.1770) ─────────────────────────────
def _k_weight(x: np.ndarray, sr: int) -> np.ndarray:
    def sec(G, Q, fc, kind):
        K = np.tan(np.pi * fc / sr)
        if kind == "shelf":
            Vh = 10 ** (G / 20.0)
            Vb = Vh ** 0.4996667741545416
            a0 = 1 + K / Q + K * K
            b = np.array([(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0,
                          (Vh - Vb * K / Q + K * K) / a0])
        else:
            a0 = 1 + K / Q + K * K
            b = np.array([1.0, -2.0, 1.0]) / a0
        a = np.array([1.0, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0])
        return b, a
    y = x
    for args in ((3.999843853973347, 0.7071752369554196, 1681.9744509555319, "shelf"),
                 (0.0, 0.5003270373253953, 38.13547087613982, "hp")):
        b, a = sec(*args)
        y = signal.lfilter(b, a, y, axis=0)
    return y


def integrated_lufs(x: np.ndarray, sr: int) -> Optional[float]:
    """Integrated loudness (ITU-R BS.1770-4) بنفس طريقة pyloudnorm."""
    blk, step = int(0.400 * sr), int(0.100 * sr)
    if x.shape[0] < blk:
        return None
    y = _k_weight(x, sr)
    sq = (y ** 2)
    cs = np.concatenate([np.zeros((1, sq.shape[1])), np.cumsum(sq, axis=0)])
    starts = np.arange(0, x.shape[0] - blk + 1, step)
    z = ((cs[starts + blk] - cs[starts]) / blk).sum(axis=1)       # قنوات بوزن 1
    l = -0.691 + 10 * np.log10(z + EPS)
    g1 = l > -70.0
    if not g1.any():
        return None
    rel = -0.691 + 10 * np.log10(z[g1].mean() + EPS) - 10.0
    g2 = g1 & (l > rel)
    if not g2.any():
        return None
    return float(-0.691 + 10 * np.log10(z[g2].mean() + EPS))


def gated_level_db(x: np.ndarray, sr: int) -> Optional[float]:
    """مستوى الكلام الفعلي (RMS) بعد تجاهل الصمت."""
    blk = int(0.05 * sr)
    nb = x.shape[0] // blk
    if nb < 1:
        return None
    pw = (x[:nb * blk] ** 2).mean(axis=1).reshape(nb, blk).mean(axis=1)
    l = db(pw)
    g1 = l > -60
    if not g1.any():
        return None
    rel = db(pw[g1].mean()) - 10.0
    g2 = g1 & (l > rel)
    return float(db(pw[g2].mean()))



def _release_smooth(G: np.ndarray, rel: float, C: int = 128) -> np.ndarray:
    """g[t] = max(G[t], g[t-1]*rel)  بدون حلقة بطيئة (محسوبة بالـ cummax على دفعات)."""
    F, T = G.shape
    g = np.empty_like(G)
    k = np.arange(C)
    pw, ipw = rel ** k, rel ** (-k.astype(float))
    carry = np.zeros(F)
    for s in range(0, T, C):
        blk = G[:, s:s + C]
        m = blk.shape[1]
        cm = np.maximum.accumulate(blk * ipw[:m], axis=1)
        cm = np.maximum(cm, (carry * rel)[:, None])
        out = cm * pw[:m]
        g[:, s:s + m] = out
        carry = out[:, -1]
    return g


def _dn_setup(sr: int):
    nper = int(2 ** np.ceil(np.log2(0.032 * sr)))
    return nper, nper // 4


def _quiet_profile(P: np.ndarray):
    """أهدأ 10% فريمات = بروفايل الضوضاء. بيرجع (متوسط الطاقة، الطيف)."""
    fe = P.sum(axis=0)
    k = max(3, int(0.10 * P.shape[1]))
    idx = np.argpartition(fe, min(k, len(fe) - 1))[:k]
    return float(fe[idx].mean()), P[:, idx].mean(axis=1, keepdims=True)



def _hysteresis(lev: np.ndarray, on: float, off: float) -> np.ndarray:
    """أي منطقة فوق عتبة الخروج وفيها نقطة فوق عتبة الدخول = كلام (بدايتها كمان محمية)."""
    lab, n = label(lev > off)
    if n == 0:
        return np.zeros(len(lev), dtype=bool)
    strong = np.unique(lab[lev > on])
    strong = strong[strong > 0]
    return np.isin(lab, strong)


def _webrtc_mask(x: np.ndarray, sr: int, n_frames: int, hop_s: float, aggr: int):
    try:
        import webrtcvad
    except Exception:
        return None
    from math import gcd
    sr16 = 16000
    g = gcd(sr, sr16)
    y = signal.resample_poly(x, sr16 // g, sr // g) if sr != sr16 else x
    pcm = (np.clip(y, -1, 1) * 32767).astype(np.int16)
    vad = webrtcvad.Vad(int(aggr))
    fl = 160
    nf = len(pcm) // fl
    if nf == 0:
        return None
    flags = np.array([vad.is_speech(pcm[i * fl:(i + 1) * fl].tobytes(), sr16) for i in range(nf)])
    idx = np.clip((np.arange(n_frames) * hop_s / 0.010).astype(int), 0, nf - 1)
    return flags[idx]


# ───────────────────────────── 1) تقليل الضوضاء ─────────────────────────────
# بيتطبّق بعد القص وعلى الأجزاء المحتفظ بيها بس، وبالتوازي على دفعات = أسرع بكتير.
def _dn_chunk(seg: np.ndarray, sr: int, N: Optional[np.ndarray], strength: float):
    """بيرجع الطيف لو N=None (مرحلة البروفايل) أو الصوت المنضَّف."""
    nper, hop = _dn_setup(sr)
    _, _, Z = signal.stft(seg, sr, window="hann", nperseg=nper, noverlap=nper - hop)
    P = np.abs(Z) ** 2
    if N is None:
        return _quiet_profile(P)
    over = 1.0 + 1.5 * strength
    floor_gain = 10 ** (-(6.0 + 18.0 * strength) / 20.0)
    G = np.sqrt(np.maximum(1.0 - over * N / (P + EPS), 0.0))
    G = np.maximum(G, floor_gain)
    G = uniform_filter1d(G, size=5, axis=0, mode="nearest")      # تنعيم تردّدي (يقلل musical noise)
    G = uniform_filter1d(G, size=3, axis=1, mode="nearest")      # تنعيم زمني خفيف
    G = maximum_filter1d(G, size=3, axis=1, mode="nearest")      # حماية ما قبل/بعد الإطار
    g = _release_smooth(G, float(np.exp(-(hop / sr) / 0.060)))   # Release 60ms
    _, y = signal.istft(Z * g.astype(np.float32), sr, window="hann", nperseg=nper, noverlap=nper - hop)
    out = np.zeros_like(seg)
    m = min(len(seg), len(y))
    out[:m] = y[:m]
    return out


def noise_profile_from_regions(x: np.ndarray, sr: int, regions: List[Tuple[int, int]],
                               max_frames: int = 4000) -> Optional[np.ndarray]:
    """بروفايل الضوضاء من أماكن الصمت الحقيقية (قبل القص) = أدق من تخمين أهدأ 10%."""
    nper, hop = _dn_setup(sr)
    acc, cnt = None, 0
    for s, e in sorted(regions, key=lambda r: r[0] - r[1])[:300]:       # الأطول أولاً
        if e - s < nper * 2:
            continue
        _, _, Z = signal.stft(x[s:e], sr, window="hann", nperseg=nper, noverlap=nper - hop)
        P = (np.abs(Z) ** 2)[:, 2:-2]                                    # من غير حواف الـ STFT
        if P.shape[1] < 1:
            continue
        acc = P.sum(axis=1) if acc is None else acc + P.sum(axis=1)
        cnt += P.shape[1]
        if cnt >= max_frames:
            break
    if cnt < 12:
        return None
    return (acc / cnt)[:, None].astype(np.float32)


def spectral_denoise(x: np.ndarray, sr: int, strength: float, N: Optional[np.ndarray] = None,
                     cancel: Optional[threading.Event] = None, workers: int = 4) -> np.ndarray:
    """
    Spectral gating بتنعيم زمني: الجين بيطلع فوراً (بداية الكلمة محمية) وبينزل ببطء (~60ms = نهاية محمية).
    على دفعات 30 ثانية (تداخل ثانية) وبالتوازي. لو N=None بيقدّر البروفايل من أهدأ الدفعات.
    """
    if strength <= 0 or len(x) == 0:
        return x
    x = np.ascontiguousarray(x, dtype=np.float32)
    CH, OV = int(30 * sr), int(1.0 * sr)
    n = len(x)
    bounds = [(s, min(n, s + CH)) for s in range(0, n, CH)]
    if N is None:
        if n <= CH + 2 * OV:
            _, N = _dn_chunk(x, sr, None, strength)
        else:
            with ThreadPoolExecutor(workers) as ex:
                profs = list(ex.map(lambda b: _dn_chunk(x[max(0, b[0] - OV):min(n, b[1] + OV)],
                                                        sr, None, strength), bounds))
            profs.sort(key=lambda t: t[0])
            N = np.mean([p_[1] for p_ in profs[:max(1, len(profs) // 4)]], axis=0)
        N = N.astype(np.float32)
    _check(cancel)
    if n <= CH + 2 * OV:
        return _dn_chunk(x, sr, N, strength)

    out = np.empty_like(x)

    def job(b):
        _check(cancel)
        s, e = b
        lo, hi = max(0, s - OV), min(n, e + OV)
        y = _dn_chunk(x[lo:hi], sr, N, strength)
        out[s:e] = y[s - lo:e - lo]

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(job, bounds))
    return out


# ───────────────────────────── 2) كشف الكلام ─────────────────────────────
def _band_levels(mono: np.ndarray, sr: int, win: int, hop: int):
    """مستوى الطاقة (dB) لكل فريم في نطاقين، على دفعات (ذاكرة ثابتة)."""
    n = len(mono)
    nf = n // hop + 1
    w = signal.get_window("hann", win).astype(np.float32)
    wsum = float(w.sum())
    pad = win // 2
    xp = np.concatenate([np.zeros(pad, np.float32), mono.astype(np.float32),
                         np.zeros(win + hop, np.float32)])
    view = np.lib.stride_tricks.sliding_window_view(xp, win)[::hop]
    f = np.fft.rfftfreq(win, 1.0 / sr)
    low = (f >= 80) & (f < 1000)
    high = (f >= 1000) & (f <= min(8000.0, sr / 2.0))
    ll, lh = np.empty(nf), np.empty(nf)
    B = 2048
    for s0 in range(0, nf, B):
        e0 = min(nf, s0 + B)
        P = np.abs(np.fft.rfft(view[s0:e0] * w, axis=1) / wsum) ** 2
        ll[s0:e0] = P[:, low].sum(axis=1)
        lh[s0:e0] = P[:, high].sum(axis=1)
    return db(ll), db(lh)


def detect_speech(mono: np.ndarray, sr: int, p: Params):
    """
    طاقة مُنعَّمة في نطاقين (80-1000Hz للحروف المتحركة / 1000-8000Hz للحروف الهوائية)
    + Hysteresis + WebRTC اختياري بدمج OR (أي واحد يقول "كلام" = كلام).
    بتتطبّق على الصوت الأصلي (قبل تقليل الضوضاء) عشان الحروف الخافتة متضيعش.
    """
    win = int(0.025 * sr)
    hop = int(0.010 * sr)
    lev_l, lev_h = _band_levels(mono, sr, win, hop)

    def smooth(v):
        v = median_filter(v, size=5, mode="nearest")
        return uniform_filter1d(v, size=3, mode="nearest")

    lev_l, lev_h = smooth(lev_l), smooth(lev_h)
    masks, thr_info, floors = [], {}, {}
    for name, lev in (("low", lev_l), ("high", lev_h)):
        floor = float(np.percentile(lev, 10))
        p95 = float(np.percentile(lev, 95))
        floors[name] = (floor, p95)
        if p.silence_thresh_db is None:
            on = min(floor + 8.0, p95 - 12.0) + p.thresh_offset_db
            on = max(on, floor + 2.5)               # عمرها ما تنزل تحت أرضية الضوضاء
        else:
            on = float(p.silence_thresh_db) + p.thresh_offset_db
        off = max(on - 5.5, floor + 1.5)             # عتبة الخروج فوق أرضية الضوضاء دايماً
        thr_info[name] = round(float(on), 1)
        masks.append(_hysteresis(lev, on, off))
    mask = masks[0] | masks[1]

    if p.use_webrtc:
        wm = _webrtc_mask(mono, sr, len(mask), hop / sr, p.webrtc_aggressiveness)
        if wm is not None:
            mask = mask | wm
            thr_info["webrtc"] = True
    mask = maximum_filter1d(mask.astype(np.uint8), size=3, mode="nearest").astype(bool)
    snr = max(floors["low"][1] - floors["low"][0], floors["high"][1] - floors["high"][0])
    thr_info["snr_db"] = round(float(snr), 1)
    return mask, win, hop, thr_info


def noise_regions_from_mask(mask, hop: int, n: int, guard_ms: float, sr: int) -> List[Tuple[int, int]]:
    """أماكن الصمت الحقيقي (بعيدة عن الكلام بـ guard) لتقدير بروفايل الضوضاء."""
    g = max(1, int(guard_ms / 10.0))
    quiet = ~maximum_filter1d(mask.astype(np.uint8), size=2 * g + 1, mode="nearest").astype(bool)
    d = np.diff(np.concatenate([[0], quiet.astype(np.int8), [0]]))
    st, en = np.where(d == 1)[0], np.where(d == -1)[0]
    return [(int(a * hop), int(min(n, b * hop))) for a, b in zip(st, en) if (b - a) >= 8]


# ───────────────────────────── 3) الوقفات المتناسبة + القص ─────────────────────────────
def speech_runs(mask, win, hop, n, sr, p: Params) -> List[List[int]]:
    ms = lambda v: int(round(v * sr / 1000.0))
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    starts, ends = np.where(d == 1)[0], np.where(d == -1)[0] - 1
    runs = []
    for i0, i1 in zip(starts, ends):
        s = max(0, i0 * hop - win // 2)
        e = min(n, i1 * hop + win // 2)
        if (e - s) >= ms(p.min_speech_ms):
            if runs and s <= runs[-1][1]:
                runs[-1][1] = max(runs[-1][1], e)
            else:
                runs.append([s, e])
    return runs


def target_pause_ms(gap_ms: float, p: Params) -> float:
    """الوقفة المتروكة لصمت طوله gap_ms: بتبدأ pause_min وتكبر تدريجياً لحد pause_max."""
    span = max(p.pause_full_ms - p.min_silence_ms, 1.0)
    t = float(np.clip((gap_ms - p.min_silence_ms) / span, 0.0, 1.0))
    return p.pause_min_ms + (p.pause_max_ms - p.pause_min_ms) * (1.0 - (1.0 - t) ** 2)


def build_removals(runs, n: int, sr: int, p: Params) -> List[Tuple[int, int]]:
    """
    بيحسب المقاطع اللي هتتشال [r0, r1) من جوه الصمت بس. القواعد:
      * صمت أقصر من min_silence_ms: ما بيتلمسش (الكلمات والجمل المتصلة سليمة).
      * الصمت الأطول بيتقلّص لوقفة proportional ومش أقل من الهوامش.
      * لو الوفر أقل من الحد الأدنى: مفيش قص (مش بيستاهل).
      * في وضع الفيديو: حدود القص على الفريمات (r0 لفوق، r1 لتحت: الهامش بس بيزيد).
    """
    if not runs:
        return []
    ms = lambda v: int(round(v * sr / 1000.0))
    cf = ms(min(p.crossfade_ms, p.pad_before_ms, p.pad_after_ms))
    min_removal = max(ms(60.0), 2 * cf + ms(10.0))
    out: List[Tuple[int, int]] = []

    def add(r0, r1, edge_start=False, edge_end=False):
        if p.video_fps:
            fr = sr / p.video_fps
            if not edge_start:
                r0 = int(round(np.ceil(r0 / fr - 1e-9) * fr))
            if not edge_end:
                r1 = int(round(np.floor(r1 / fr + 1e-9) * fr))
        if r1 - r0 >= min_removal:
            out.append((int(r0), int(r1)))

    s0 = runs[0][0]                                           # أول الملف
    lead = max(ms(p.pad_before_ms), ms(p.lead_keep_ms))
    if s0 - lead > 0:
        add(0, s0 - lead, edge_start=True)
    for (_, e), (s, _) in zip(runs[:-1], runs[1:]):           # بين الكلام
        g = s - e
        gms = g * 1000.0 / sr
        if gms < p.min_silence_ms:
            continue
        pause = min(target_pause_ms(gms, p), gms - 60.0)
        keep_a = max(ms(p.pad_after_ms), int(ms(pause) * 0.55))
        keep_b = max(ms(p.pad_before_ms), int(ms(pause) * 0.45))
        add(e + keep_a, s - keep_b)
    tail = max(ms(p.pad_after_ms), ms(p.tail_keep_ms))        # آخر الملف
    if n - (runs[-1][1] + tail) > 0:
        add(runs[-1][1] + tail, n, edge_end=True)
    return out


def kept_from_removals(removals, n: int) -> List[Tuple[int, int]]:
    segs, prev = [], 0
    for a, b in removals:
        if a > prev:
            segs.append((prev, a))
        prev = b
    if prev < n:
        segs.append((prev, n))
    return segs


def assemble(x: np.ndarray, removals, sr: int, p: Params):
    """
    بيشيل المقاطع من جوه الصمت ويوصّل الباقي بـ Crossfade حقيقي (متساوي القدرة).
    الدمج بيحصل جوه الصمت (الهامش) فمفيش أي حاجة من الكلام بتتأثر، وطول الصوت = الفريمات بالظبط.
    """
    n = x.shape[0]
    cf = int(min(p.crossfade_ms, p.pad_before_ms, p.pad_after_ms) * sr / 1000.0)
    segs = kept_from_removals(removals, n)
    if not removals:
        return x, []
    parts: List[np.ndarray] = []
    if cf > 1:
        t = np.linspace(0.0, np.pi / 2, cf, dtype=np.float32)
        fo, fi = np.cos(t)[:, None], np.sin(t)[:, None]
    for k, (a, b) in enumerate(segs):
        join = k > 0 and a > 0 and segs[k - 1][1] < n and cf > 1
        if join and parts and len(parts[-1]) >= cf and a - cf >= 0:
            prev = parts[-1]
            mix = prev[-cf:] * fo + x[a - cf:a] * fi
            parts[-1] = prev[:-cf]
            parts.append(mix.astype(x.dtype, copy=False))
        parts.append(x[a:b])
    y = np.concatenate(parts, axis=0)
    return y, [(a / sr, b / sr) for a, b in removals]


# ───────────────────────────── الديناميكيات ─────────────────────────────
def compress(x: np.ndarray, sr: int, thr_db: float, ratio: float,
             knee_db: float = 6.0, attack_ms: float = 8.0, release_ms: float = 150.0):
    """ضغط معتدل soft-knee وإطلاق بطيء (يمنع الـ Pumping)، والقنوات مربوطة."""
    if ratio <= 1.0:
        return x
    n = x.shape[0]
    blk = max(1, int(0.005 * sr))
    nb = n // blk + 1
    src = np.max(np.abs(x), axis=1).astype(np.float64) ** 2
    src = np.pad(src, (0, nb * blk - n)).reshape(nb, blk).mean(axis=1)
    over = db(src) - thr_db
    slope = 1.0 / ratio - 1.0
    gdb = np.where(over < -knee_db / 2, 0.0,
                   np.where(over > knee_db / 2, slope * over,
                            slope * (over + knee_db / 2) ** 2 / (2 * knee_db))).tolist()
    a_att = float(np.exp(-(blk / sr) / (attack_ms / 1000.0)))
    a_rel = float(np.exp(-(blk / sr) / (release_ms / 1000.0)))
    g = [0.0] * nb
    cur = 0.0
    for i in range(nb):
        v = gdb[i]
        c = a_att if v < cur else a_rel
        cur = c * cur + (1 - c) * v
        g[i] = cur
    gs = np.interp(np.arange(n), (np.arange(nb) + 0.5) * blk, np.asarray(g))
    return (x * (10 ** (gs / 20.0)).astype(np.float32)[:, None]).astype(np.float32)


def normalize(x: np.ndarray, sr: int, p: Params) -> np.ndarray:
    if not p.do_normalize:
        return x
    gain_db = None
    if p.target_lufs is not None:
        lufs = integrated_lufs(x, sr)
        if lufs is not None and np.isfinite(lufs):
            gain_db = p.target_lufs - lufs
    if gain_db is None:
        lvl = gated_level_db(x, sr)
        if lvl is None:
            return x
        gain_db = p.target_db - lvl
    gain_db = float(np.clip(gain_db, -30.0, 30.0))
    return x * (10 ** (gain_db / 20.0))


def limiter(x: np.ndarray, sr: int, ceiling_db: float, lookahead_ms: float = 6.0):
    """Look-ahead limiter: min-filter + تنعيم بنفس العرض = مفيش Clipping ومفيش قفزات."""
    ceil = 10 ** (ceiling_db / 20.0)
    L = max(1, int(lookahead_ms * sr / 1000.0))
    peak = np.max(np.abs(x), axis=1)
    g = np.minimum(1.0, ceil / (peak + EPS))
    g = minimum_filter1d(g, size=2 * L + 1, mode="nearest")
    g = uniform_filter1d(g, size=2 * L + 1, mode="nearest")
    y = x * g[:, None]
    return np.clip(y, -ceil, ceil)


# ───────────────────────────── التحليل ثم التنفيذ ─────────────────────────────
@dataclass
class Analysis:
    sr: int
    n: int
    params: Params
    xd: np.ndarray                      # الصوت بعد فلتر الرمبل بس (قبل القص والتنضيف)
    removals: List[Tuple[int, int]]     # المقاطع اللي هتتشال (عينات)
    thresholds: Dict
    warnings: List[str] = field(default_factory=list)
    noise_regions: List[Tuple[int, int]] = field(default_factory=list)

    @property
    def segs(self) -> List[Tuple[int, int]]:
        return kept_from_removals(self.removals, self.n)

    @property
    def kept_sec(self) -> List[Tuple[float, float]]:
        return [(a / self.sr, b / self.sr) for a, b in self.segs]

    @property
    def removed_sec(self) -> List[Tuple[float, float]]:
        return [(a / self.sr, b / self.sr) for a, b in self.removals]


def analyze(x: np.ndarray, sr: int, p: Params, log: Callable[[str], None] = _noop,
            progress: Callable[[float, str], None] = _noop,
            cancel: Optional[threading.Event] = None) -> Analysis:
    """تحليل سريع (من غير تنضيف): الكشف على الصوت الأصلي + حساب الأماكن المحذوفة."""
    p = apply_safe_mode(p)
    x = np.asarray(x, dtype=np.float32)
    n = x.shape[0]
    warnings: List[str] = []
    log(f"المدة الأصلية: {n / sr:.2f}s | Safe Speech Mode: {'ON' if p.safe_speech_mode else 'OFF'}")
    if float(np.max(np.abs(x))) >= 0.999:
        warnings.append("الملف الأصلي فيه قمم واصلة 0 dBFS (احتمال Clipping من التسجيل نفسه).")

    progress(0.03, "فلتر الترددات المنخفضة")
    xd = highpass(x, sr, p.highpass_hz).astype(np.float32) if p.highpass_hz > 0 else x
    mono = xd.mean(axis=1)
    _check(cancel)

    noise_regions: List[Tuple[int, int]] = []
    if not p.cut_silence:
        removals, info = [], {"cut": "off"}
    else:
        progress(0.10, "كشف الكلام على الصوت الأصلي")
        log("1) كشف الكلام على الصوت الأصلي (طاقة مُنعَّمة + Hysteresis"
            + (" + WebRTC" if p.use_webrtc else "") + ") ...")
        mask, win, hop, info = detect_speech(mono, sr, p)
        log(f"   العتبات: {info}")
        _check(cancel)
        runs = speech_runs(mask, win, hop, n, sr, p)
        noise_regions = noise_regions_from_mask(mask, hop, n, 80.0, sr)
        removals = build_removals(runs, n, sr, p)
        if info.get("snr_db", 99) < 12:
            warnings.append(f"الضوضاء عالية (فرق الكلام عن الخلفية ~{info['snr_db']}dB فقط): "
                            "جرّب تزود تقليل الضوضاء أو تقلل الحساسية.")
        if not runs:
            warnings.append("مفيش كلام متكشف، الصوت اترجّع من غير قص. جرّب تنزّل الحساسية.")
        else:
            kept = 1.0 - sum(b - a for a, b in removals) / n
            if kept < 0.30:
                warnings.append(f"الكلام المحتفظ بيه {kept * 100:.0f}% بس من الملف، راجع القصات في المعاينة.")
    progress(0.35, "تحليل خلص")
    return Analysis(sr, n, p, xd, removals, info, warnings, noise_regions)


def _denoise_multi(y: np.ndarray, a: Analysis, log, progress, cancel) -> np.ndarray:
    p, sr = a.params, a.sr
    if p.noise_reduction_strength <= 0:
        return y
    w = _workers(p)
    chans = []
    for c in range(y.shape[1]):
        N = noise_profile_from_regions(a.xd[:, c], sr, a.noise_regions) if a.noise_regions else None
        if c == 0:
            log(f"2) تقليل الضوضاء (strength={p.noise_reduction_strength:.2f}) على الأجزاء المحتفظ بيها بس | "
                f"{w} threads | بروفايل: {'من الصمت الحقيقي' if N is not None else 'تقدير تلقائي'}")
        progress(0.40 + 0.30 * c / y.shape[1], "تقليل الضوضاء")
        chans.append(spectral_denoise(y[:, c], sr, p.noise_reduction_strength, N, cancel, w))
        _check(cancel)
    return np.stack(chans, axis=1)


def render(a: Analysis, log: Callable[[str], None] = _noop,
           progress: Callable[[float, str], None] = _noop,
           cancel: Optional[threading.Event] = None):
    """القص + التنضيف + الديناميكيات. بيرجع (الصوت النهائي، التقرير)."""
    p, sr, n = a.params, a.sr, a.n
    progress(0.38, "القص والتجميع")
    y, removed = assemble(a.xd, a.removals, sr, p)
    log(f"3) عدد القصات: {len(removed)} | الوقت المحذوف: {sum(b - c for c, b in removed):.2f}s")
    _check(cancel)

    y = _denoise_multi(y, a, log, progress, cancel)
    _check(cancel)

    progress(0.75, "ضغط معتدل")
    if p.do_normalize:                                   # ضبط مبدئي عشان الضاغط يشتغل على مستوى ثابت
        lvl = gated_level_db(y, sr)
        if lvl is not None:
            y = y * np.float32(10 ** (float(np.clip(-20.0 - lvl, -30, 30)) / 20.0))
    y = compress(y, sr, p.comp_threshold_db, p.comp_ratio)
    _check(cancel)
    y = presence_boost(y, sr, p.presence_db).astype(np.float32)
    progress(0.88, "تسوية مستوى الصوت")
    y = normalize(y, sr, p)
    y = limiter(y, sr, p.ceiling_db).astype(np.float32)
    progress(0.95, "Limiter")
    log(f"المدة الجديدة: {y.shape[0] / sr:.2f}s")

    saved = n / sr - y.shape[0] / sr
    lufs_out = integrated_lufs(y, sr)
    report = {
        "original_sec": round(n / sr, 3), "new_sec": round(y.shape[0] / sr, 3),
        "saved_sec": round(saved, 3), "saved_pct": round(100 * saved / max(n / sr, EPS), 1),
        "cuts": len(removed),
        "removed_regions_sec": [(round(s, 4), round(e, 4)) for s, e in removed],
        "kept_segments_sec": [(round(s, 4), round(e, 4)) for s, e in a.kept_sec],
        "peak_dbfs": round(float(db(np.max(np.abs(y)) ** 2)), 2),
        "lufs_out": None if lufs_out is None else round(lufs_out, 1),
        "thresholds": a.thresholds, "warnings": a.warnings,
        "params_used": dataclasses.asdict(p),
    }
    return y, report


def process_audio(x: np.ndarray, sr: int, p: Params, log: Callable[[str], None] = _noop,
                  progress: Callable[[float, str], None] = _noop,
                  cancel: Optional[threading.Event] = None):
    a = analyze(x, sr, p, log, progress, cancel)
    for w in a.warnings:
        log("⚠️ " + w)
    return render(a, log, progress, cancel)


# ───────────────────────────── ملفات ─────────────────────────────
def write_labels(path: str, removed) -> None:
    """ملف Labels لـ Audacity (File > Import > Labels)."""
    with open(path, "w", encoding="utf-8") as fh:
        for s, e in removed:
            fh.write(f"{s:.4f}\t{e:.4f}\tremoved\n")


def default_output_path(inp: str, folder: Optional[str] = None, ext: str = ".wav") -> str:
    base = os.path.splitext(os.path.basename(inp))[0] + "_clean" + ext
    return os.path.join(folder or os.path.dirname(os.path.abspath(inp)), base)


def process_file(inp: str, out: Optional[str], p: Params, log: Callable[[str], None] = print,
                 labels: Optional[str] = None, report_path: Optional[str] = None,
                 dry_run: bool = False, bits: int = 24,
                 progress: Callable[[float, str], None] = _noop,
                 cancel: Optional[threading.Event] = None, video_out: Optional[str] = None,
                 gpu: bool = True):
    x, sr = read_audio(inp)
    fps = None
    if video_out:                                   # القص على حدود الفريمات
        fps = probe_fps(inp)
        if fps:
            p = dataclasses.replace(p, video_fps=fps)
        else:
            log("⚠️ مقدرتش أعرف معدل فريمات الفيديو، هيتقص بدون محاذاة دقيقة.")
    sub = (lambda f, m: progress(f * 0.5, m)) if (video_out and not dry_run) else progress
    y, rep = process_audio(x, sr, p, log, sub, cancel)
    if labels:
        write_labels(labels, rep["removed_regions_sec"])
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=2)
    if not dry_run:
        if out:
            write_audio(out, y, sr, bits)
            log(f"✅ اتحفظ: {out}")
        if video_out:
            cut_video(inp, rep["removed_regions_sec"], y, sr, video_out, fps, log, cancel,
                      lambda f, m: progress(0.5 + 0.5 * f, m), gpu)
    progress(1.0, "تمام")
    return rep


# ───────────────────────────── فيديو (ffmpeg) ─────────────────────────────
_NTSC = {23.976: 24000 / 1001, 29.97: 30000 / 1001, 47.952: 48000 / 1001,
         59.94: 60000 / 1001, 119.88: 120000 / 1001}
_NTSC_EXPR = {23.976: "24000/1001", 29.97: "30000/1001", 47.952: "48000/1001",
              59.94: "60000/1001", 119.88: "120000/1001"}


def probe_fps(path: str) -> Optional[float]:
    """معدل الفريمات (بيصحّح NTSC لـ 30000/1001 وأخواتها)."""
    ff = find_ffmpeg()
    if not ff:
        return None
    try:
        r = _run([ff, "-hide_banner", "-i", path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        txt = r.stderr.decode("utf-8", "ignore")
        m = re.search(r"Video:.*?[,\s]([\d.]+)\s*fps", txt) or re.search(r"Video:.*?[,\s]([\d.]+)\s*tbr", txt)
        v = float(m.group(1)) if m else None
        if not v or not (1 <= v <= 240):
            return None
        for k, exact in _NTSC.items():
            if abs(v - k) < 0.012:
                return exact
        return v
    except Exception:
        return None


def _fps_expr(fps: float) -> str:
    for k, exact in _NTSC.items():
        if abs(fps - exact) < 1e-6:
            return _NTSC_EXPR[k]
    return str(int(round(fps))) if abs(fps - round(fps)) < 1e-6 else f"{fps:.6f}"


_ENC_CACHE: Dict[str, List[List[str]]] = {}


def video_encoders(use_gpu: bool = True) -> List[Tuple[str, List[str], List[str]]]:
    """[(الاسم، معاملات فك الترميز، معاملات الترميز)] بالترتيب: GPU متاح ثم x264 احتياطي."""
    ff = _need_ffmpeg()
    cpu = ("x264 (CPU)", [], ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "0"])
    if not use_gpu:
        return [cpu]
    cands = [
        ("NVIDIA NVENC", ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0"]),
        ("Intel QuickSync", ["-c:v", "h264_qsv", "-global_quality", "20", "-preset", "fast"]),
        ("AMD AMF", ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "20", "-qp_p", "22"]),
    ]
    good = []
    for name, args in cands:
        key = ff + name
        if key not in _ENC_CACHE:
            try:
                r = _run([ff, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=0.2:r=30",
                          *args, "-pix_fmt", "yuv420p", "-f", "null", "-"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
                _ENC_CACHE[key] = [args] if r.returncode == 0 else []
            except Exception:
                _ENC_CACHE[key] = []
        if _ENC_CACHE[key]:
            good.append((name, [], _ENC_CACHE[key][0]))
    return good[:1] + [cpu]


def _select_chain(removed_frames: List[Tuple[int, int]], fps: float, per: int = 80) -> str:
    """select بالوقت (t) بدل رقم الفريم (n) عشان السلسلة تفضل صح، وبنص فريم إزاحة عشان مفيش التباس على الحدود."""
    h = 0.5 / fps
    parts = []
    for i in range(0, len(removed_frames), per):
        terms = "+".join(f"between(t,{(k0 / fps - h):.6f},{(k1 / fps - h):.6f})"
                         for k0, k1 in removed_frames[i:i + per])
        parts.append(f"select='not({terms})'")
    return ",".join(parts)


def _valid_video(ff: str, path: str, expect_sec: float) -> bool:
    """بيتأكد إن الملف فيه صورة وصوت ومدته معقولة (مش ملف فاضي/تالف)."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) < 2048:
            return False
        r = _run([ff, "-hide_banner", "-i", path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
        txt = r.stderr.decode("utf-8", "ignore")
        if not re.search(r"Stream #\S+.*Video:", txt) or not re.search(r"Stream #\S+.*Audio:", txt):
            return False
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
        if m:
            dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            if dur < 0.5 * expect_sec:
                return False
        # فك أول فريمات فعلياً عشان نتأكد إن الصورة بتتقرا
        r = _run([ff, "-v", "error", "-i", path, "-map", "0:v:0", "-frames:v", "5", "-f", "null", "-"],
                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
        return r.returncode == 0 and not r.stderr.strip()
    except Exception:
        return False


def cut_video(inp: str, removed_sec, y: np.ndarray, sr: int, out: str, fps: Optional[float] = None,
              log: Callable[[str], None] = _noop, cancel: Optional[threading.Event] = None,
              progress: Callable[[float, str], None] = _noop, gpu: bool = True):
    """
    بيقص الفيديو على حدود الفريمات بمعدل ثابت (CFR) في نفس أماكن الصوت: مفيش فريم بيضيع ولا بيتكرر،
    والصورة والصوت متزامنين لآخر الفيديو. بيستخدم كارت الشاشة (NVENC/QSV/AMF) لو متاح.
    """
    ff = _need_ffmpeg()
    fps = fps or probe_fps(inp)
    if not fps:
        raise RuntimeError("مقدرتش أحدد معدل الفريمات للفيديو.")
    rem = []
    for a, b in removed_sec:
        k0, k1 = int(round(a * fps)), int(round(b * fps))
        if k1 > k0:
            rem.append((k0, k1))
    fe = _fps_expr(fps)
    chain = f"fps={fe}"
    if rem:
        chain += "," + _select_chain(rem, fps)
    chain += f",setpts=N/(({fe})*TB),format=yuv420p"
    total = len(y) / sr
    tmp_out = os.path.splitext(out)[0] + ".part.mp4"       # بنكتب في ملف مؤقت ونسمّيه بعد ما نتأكد إنه سليم

    def _rm(f):
        try:
            os.remove(f)
        except OSError:
            pass
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "a.wav")
        _write_wav(wav, np.clip(y, -1, 1), sr, 24)
        script = os.path.join(td, "f.txt")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(f"[0:v]{chain}[outv]")
        err = ""
        for name, dec, enc in video_encoders(gpu):
            log(f"🎬 قص الفيديو ({len(rem)} قصة) بـ {name} ...")
            for new_syntax in (True, False):            # ffmpeg 7+ بيستخدم -/filter_complex
                fopt = ["-/filter_complex", script] if new_syntax else ["-filter_complex_script", script]
                cmd = [ff, "-y", "-v", "error", "-progress", "pipe:1", "-nostats", *dec, "-i", inp, "-i", wav,
                       *fopt, "-map", "[outv]", "-map", "1:a", *enc, "-r", fe,
                       "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", tmp_out]
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="ignore", **_sp_kwargs())
                tail: List[str] = []
                for line in proc.stdout:
                    if cancel is not None and cancel.is_set():
                        proc.kill()
                        raise Cancelled()
                    if line.startswith(("out_time_us=", "out_time_ms=")):
                        try:
                            progress(min(0.99, int(line.split("=")[1]) / 1e6 / max(total, 1e-6)), "قص الفيديو")
                        except ValueError:
                            pass
                    elif "=" not in line[:20]:
                        tail.append(line.strip())
                        tail = tail[-6:]
                proc.wait()
                if proc.returncode == 0:
                    if _valid_video(ff, tmp_out, total):
                        os.replace(tmp_out, out)
                        log(f"✅ فيديو اتحفظ: {out}")
                        return
                    err = f"الملف الناتج من {name} طلع تالف (من غير صورة/صوت)"
                    log(f"⚠️ {err} — بجرّب طريقة تانية ...")
                    _rm(tmp_out)
                    break                                   # جرّب الـ encoder اللي بعده (x264 CPU)
                _rm(tmp_out)
                err = "\n".join(tail)
                if new_syntax and re.search(r"Unrecognized option|Option not found|Unknown option", err, re.I):
                    continue                                # جرّب الصيغة القديمة
                break                                       # جرّب الـ encoder اللي بعده
        _rm(tmp_out)
        raise RuntimeError("ffmpeg فشل في قص الفيديو: " + err[-300:])


# ───────────────────────────── مساعدات للواجهة ─────────────────────────────
def waveform_envelope(x: np.ndarray, bins: int) -> Tuple[np.ndarray, np.ndarray]:
    """(min, max) لكل عمود في الرسم."""
    m = x.mean(axis=1) if x.ndim > 1 else x
    bins = max(1, min(bins, len(m)))
    edges = np.linspace(0, len(m), bins + 1).astype(int)
    mn = np.array([m[a:b].min() if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])])
    mx = np.array([m[a:b].max() if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])])
    return mn, mx



# ───────────────────────────── اختبار ذاتي ─────────────────────────────
def _synth(sr=44100):
    """صوت تجريبي: كلمات + حرف هوائي ضعيف + إغلاق انفجاري + همهمة وضوضاء."""
    rng = np.random.default_rng(0)
    parts, truth, t = [], [], 0.0

    def add(sig, speech):
        nonlocal t
        d = len(sig) / sr
        if speech:
            truth.append((t, t + d))
        parts.append(sig)
        t += d

    def voiced(d, f0=140, amp=0.3):
        tt = np.arange(int(d * sr)) / sr
        s = sum(np.sin(2 * np.pi * f0 * k * tt) / k for k in range(1, 8))
        env = np.minimum(1, np.minimum(tt, d - tt) / 0.02)
        return amp * s / 3 * env

    def fric(d, amp=0.02):
        n_ = int(d * sr)
        b, a = signal.butter(4, 4000 / (sr / 2), "high")
        return amp * signal.lfilter(b, a, rng.standard_normal(n_)) * np.hanning(n_) ** 0.5

    z = lambda d: np.zeros(int(d * sr))
    add(z(0.5), False)
    add(fric(0.12), True); add(voiced(0.4), True)
    add(z(0.6), False)
    add(voiced(0.15), True); add(z(0.08), True); add(voiced(0.15), True)
    add(fric(0.10, 0.015), True)
    add(z(0.7), False)
    add(voiced(0.3, 180, 0.15), True)
    add(z(0.5), False)
    x = np.concatenate(parts)
    tt = np.arange(len(x)) / sr
    x = x + 0.004 * np.sin(2 * np.pi * 50 * tt) + 0.003 * rng.standard_normal(len(x))
    return x[:, None].astype(np.float32), sr, truth


def _selftest_video(fails_ref: List[int]) -> None:
    """فيديو تجريبي: بنتأكد إن عدد الفريمات = المتوقع بالظبط والصوت = الصورة."""
    ff = find_ffmpeg()
    if not ff:
        print("⏭️  اختبار الفيديو اتخطّى (ffmpeg مش موجود)")
        return
    x, sr, truth = _synth()
    with tempfile.TemporaryDirectory() as td:
        wav, src, out = (os.path.join(td, n) for n in ("a.wav", "src.mp4", "out.mp4"))
        _write_wav(wav, x, sr, 16)
        for fps_s in ("30000/1001", "25"):
            _run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s=320x180:r={fps_s}:d=3.6",
                  "-i", wav, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", src],
                 stdout=subprocess.DEVNULL)
            fps = probe_fps(src)
            p = dataclasses.replace(Params(), video_fps=fps)
            y, rep = process_audio(x, sr, p)
            cut_video(src, rep["removed_regions_sec"], y, sr, out, fps, gpu=False)
            r = _run([ff, "-i", out, "-map", "0:v", "-f", "null", "-"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            m = re.findall(r"frame=\s*(\d+)", r.stderr.decode("utf-8", "ignore"))
            got = int(m[-1]) if m else -1
            total_f = int(round(3.6 * fps))
            exp = total_f - sum(int(round(b * fps)) - int(round(a * fps)) for a, b in rep["removed_regions_sec"])
            drift_ms = abs(got / fps - rep["new_sec"]) * 1000
            ok = abs(got - exp) <= 1 and drift_ms < 1000 / fps + 1
            fails_ref[0] += 0 if ok else 1
            print(f"{'✅' if ok else '❌'} فيديو {fps:.3f}fps: فريمات={got} (المتوقع {exp}) | فرق الصوت/الصورة={drift_ms:.0f}ms")


def selftest() -> int:
    import time
    x, sr, truth = _synth()
    fails = [0]

    def check(name, p, x_=x):
        y, rep = process_audio(x_, sr, p)
        bad = 0
        for a, b in rep["removed_regions_sec"]:
            for s, e in truth:
                if min(b, e) - max(a, s) > 0.001:
                    bad += 1
                    print(f"   ❌ قص جزء من الكلام: removed=({a:.3f},{b:.3f}) speech=({s:.3f},{e:.3f})")
        # الصمت القصير (80ms بين حرفين جوه الكلمة، عند ~1.77s) لازم يفضل من غير قص
        gaps_ok = not any(1.70 < a < 1.90 for a, _ in rep["removed_regions_sec"])
        peak = float(np.max(np.abs(y)))
        ok = bad == 0 and gaps_ok and peak <= 10 ** (p.ceiling_db / 20) + 1e-6
        fails[0] += 0 if ok else 1
        print(f"{'✅' if ok else '❌'} {name}: {rep['original_sec']}s -> {rep['new_sec']}s | "
              f"قصات={rep['cuts']} | قمة={rep['peak_dbfs']}dBFS | LUFS={rep['lufs_out']}")
        return rep

    for name in PRESETS:
        if PRESETS[name].get("cut_silence") is False:
            continue
        check(f"preset «{name}»", params_from_preset(name))
    check("ستيريو", Params(), np.hstack([x, x * 0.8]))

    # وقفة محفوظة: الصمت 0.6s لازم يفضل منه على الأقل pause_min
    rep = process_audio(x, sr, Params())[1]
    kept_gap = 0.6 - sum(b - a for a, b in rep["removed_regions_sec"] if 1.0 < a < 1.7)
    ok = kept_gap >= Params().pause_min_ms / 1000.0 - 0.01
    fails[0] += 0 if ok else 1
    print(f"{'✅' if ok else '❌'} الوقفة المتساب من صمت 0.6s = {kept_gap:.2f}s (الحد الأدنى {Params().pause_min_ms / 1000:.2f}s)")

    # LUFS: سين 1kHz بأقصى مستوى لازم يطلع قريب من -3.01 LUFS
    t = np.arange(sr * 3) / sr
    l = integrated_lufs(np.sin(2 * np.pi * 997 * t)[:, None], sr)
    ok = l is not None and abs(l + 3.01) < 0.15
    fails[0] += 0 if ok else 1
    print(f"{'✅' if ok else '❌'} معايرة LUFS: {l:.2f} (المتوقع ≈ -3.01)")

    _selftest_video(fails)

    # سرعة: 10 دقايق
    big = np.tile(x, (int(600 / (len(x) / sr)), 1))
    t0 = time.time()
    process_audio(big, sr, Params())
    dt = time.time() - t0
    print(f"⏱️ معالجة {len(big) / sr / 60:.0f} دقايق صوت خدت {dt:.1f}s")
    print("✅ نجح الاختبار الذاتي" if fails[0] == 0 else f"❌ فشل {fails[0]} اختبار")
    return 0 if fails[0] == 0 else 1
