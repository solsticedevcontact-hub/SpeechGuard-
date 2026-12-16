#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
حارس الكلام | SpeechGuard  v2.1
===============================
قص فترات الصمت وتحسين جودة الصوت من غير ما يتقطع حرف واحد.

    python speechguard.py                              <- الواجهة
    python speechguard.py in.wav -o out.wav            <- ملف واحد
    python speechguard.py a.mp3 b.wav c.mp4            <- عدة ملفات (Batch)
    python speechguard.py in.wav --preset "يوتيوب سريع" --labels cuts.txt --report r.json
    python speechguard.py in.mp4 --video               <- يقص الفيديو كمان بنفس الأماكن
    python speechguard.py --list-presets
    python speechguard.py --selftest

الكود مقسوم على:  sg_engine.py (المحرك)  |  sg_gui.py (الواجهة)  |  speechguard.py (نقطة التشغيل)
"""
from __future__ import annotations

import argparse
import dataclasses
import os
import sys

import sg_engine as eng


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="SpeechGuard: قص صمت آمن + تحسين صوت")
    ap.add_argument("inputs", nargs="*", help="ملف أو أكتر (صوت/فيديو)")
    ap.add_argument("-o", "--output", help="ملف الإخراج (لملف واحد بس)")
    ap.add_argument("--outdir", help="مجلد الإخراج (للـ Batch)")
    ap.add_argument("--preset", default=eng.DEFAULT_PRESET, help="اسم الـ preset (شوف --list-presets)")
    ap.add_argument("--list-presets", action="store_true")
    d = eng.Params()
    ap.add_argument("--min-silence-ms", type=float, help="أقصر صمت يتقصّر (الأقصر منه بيتساب)")
    ap.add_argument("--pause-max-ms", type=float, help="أقصى وقفة بتتساب من الصمت الطويل")
    ap.add_argument("--pad-before-ms", type=float)
    ap.add_argument("--pad-after-ms", type=float)
    ap.add_argument("--crossfade-ms", type=float)
    ap.add_argument("--pause-min-ms", type=float, help="أقصر وقفة بتتساب")
    ap.add_argument("--silence-thresh-db", type=float)
    ap.add_argument("--sensitivity", type=float, dest="thresh_offset_db",
                    help="سالب = أأمن (مثلاً -2)، موجب = قص أكتر")
    ap.add_argument("--noise-reduction", type=float, dest="noise_reduction_strength")
    ap.add_argument("--highpass", type=float, dest="highpass_hz", help="Hz (0 = قفل)")
    ap.add_argument("--presence", type=float, dest="presence_db", help="0..4 dB")
    ap.add_argument("--target-db", type=float)
    ap.add_argument("--target-lufs", type=float)
    ap.add_argument("--no-normalize", action="store_true")
    ap.add_argument("--no-cut", action="store_true", help="تنضيف وتسوية من غير قص")
    ap.add_argument("--no-safe", action="store_true", help="قفل Safe Speech Mode (مش مُوصى بيه)")
    ap.add_argument("--no-webrtc", action="store_true")
    ap.add_argument("--bits", type=int, choices=(16, 24, 32), default=24)
    ap.add_argument("--labels", help="ملف Labels لـ Audacity (لملف واحد) أو 'auto' للـ Batch")
    ap.add_argument("--report", help="تقرير JSON (لملف واحد) أو 'auto' للـ Batch")
    ap.add_argument("--video", action="store_true", help="(افتراضي دلوقتي) لو المدخل فيديو يطلع فيديو MP4")
    ap.add_argument("--no-video", action="store_true", help="لو المدخل فيديو: اطلع صوت بس (WAV) بدل الفيديو")
    ap.add_argument("--keep-audio", action="store_true", help="لو المدخل فيديو: احفظ ملف الصوت المعالج كمان")
    ap.add_argument("--max-cut", action="store_true", help="اختصار لنمط «قص أقصى (وقفة بسيطة جداً)»")
    ap.add_argument("--no-gpu", action="store_true", help="تعطيل تسريع كرت الشاشة في قص الفيديو")
    ap.add_argument("--dry-run", action="store_true", help="تحليل بس من غير حفظ")
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    return ap


def _force_utf8() -> None:
    """ويندوز (والـ CI) أحياناً بيستخدم cp1252 فالإيموجي والعربي يعملوا UnicodeEncodeError."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None) -> int:
    _force_utf8()
    a = build_parser().parse_args(argv)

    if a.list_presets:
        for name, vals in eng.PRESETS.items():
            print(f"- {name}: {vals or 'الافتراضي'}")
        return 0
    if a.selftest:
        return eng.selftest()
    if a.gui or not a.inputs:
        from sg_gui import run_gui
        run_gui()
        return 0

    if a.max_cut:
        a.preset = "قص أقصى (وقفة بسيطة جداً)"
    if a.preset not in eng.PRESETS:
        print(f"preset مش معروف: {a.preset}\nالمتاح: {', '.join(eng.PRESETS)}", file=sys.stderr)
        return 2
    over = {k: getattr(a, k) for k in (
        "min_silence_ms", "pause_max_ms", "pad_before_ms", "pad_after_ms", "crossfade_ms", "pause_min_ms",
        "silence_thresh_db", "thresh_offset_db", "noise_reduction_strength", "highpass_hz",
        "presence_db", "target_db", "target_lufs") if getattr(a, k) is not None}
    if a.no_normalize:
        over["do_normalize"] = False
    if a.no_cut:
        over["cut_silence"] = False
    if a.no_safe:
        over["safe_speech_mode"] = False
    if a.no_webrtc:
        over["use_webrtc"] = False
    p = eng.params_from_preset(a.preset, **over)

    multi = len(a.inputs) > 1
    if multi and a.output:
        print("-o بيشتغل مع ملف واحد بس، استخدم --outdir للـ Batch.", file=sys.stderr)
        return 2
    rc = 0
    for i, inp in enumerate(a.inputs, 1):
        print(f"━━ [{i}/{len(a.inputs)}] {inp}")
        base_dir = a.outdir or os.path.dirname(os.path.abspath(inp))
        is_vid = inp.lower().endswith(eng.VIDEO_EXTS) and not a.no_video
        if is_vid:                                   # فيديو دخل -> فيديو يطلع
            video_out = a.output or eng.default_output_path(inp, base_dir, ".mp4")
            stem = os.path.splitext(video_out)[0]
            out = (stem + ".wav") if a.keep_audio else None
        else:
            video_out = None
            out = a.output or eng.default_output_path(inp, base_dir, ".wav")
            stem = os.path.splitext(out)[0]
        labels = (stem + "_removed_labels.txt") if a.labels == "auto" else a.labels
        report = (stem + "_report.json") if a.report == "auto" else a.report
        try:
            if a.outdir:
                os.makedirs(a.outdir, exist_ok=True)
            rep = eng.process_file(inp, out, p, labels=labels, report_path=report,
                                   dry_run=a.dry_run, bits=a.bits, video_out=video_out,
                                   gpu=not a.no_gpu)
            print(f"📊 {rep['original_sec']}s -> {rep['new_sec']}s (وفّرت {rep['saved_pct']}%) | قصات: {rep['cuts']}")
        except Exception as e:
            print(f"❌ {inp}: {e}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
