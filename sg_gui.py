# -*- coding: utf-8 -*-
"""
حارس الكلام | SpeechGuard — الواجهة
===================================
واجهة داكنة حديثة: طابور ملفات (Batch) + سحب وإفلات (لو tkinterdnd2 مثبتة)
+ رسم الموجة مع الأماكن المحذوفة + أرقام قبل/بعد + سماع الأصلي والناتج.
"""
from __future__ import annotations

import dataclasses
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Dict, List, Optional

import numpy as np

import sg_engine as eng

try:                                    # اختياري: سحب وإفلات
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:                       # pragma: no cover
    DND_FILES, TkinterDnD = None, None

APP_NAME = "حارس الكلام | SpeechGuard"
VERSION = eng.__version__.rsplit(".",1)[0]
SETTINGS_PATH = os.path.join(os.path.expanduser("~"), ".speechguard.json")

BG, PANEL, CARD, BORDER = "#0b1020", "#111830", "#18213a", "#26324f"
FG, MUTED, ACC, ACC_DK = "#e8eef9", "#8a97b2", "#22d3ee", "#0e7490"
WARN, OK, BAD = "#fbbf24", "#34d399", "#f87171"

LOUD_CHOICES = {
    "-14 LUFS — يوتيوب / سوشيال": ("lufs", -14.0),
    "-16 LUFS — بودكاست": ("lufs", -16.0),
    "-18 LUFS — هادي ومريح": ("lufs", -18.0),
    "RMS -18 dB — كلاسيكي": ("rms", -18.0),
    "من غير تسوية": ("off", 0.0),
}
FORMATS = {
    "WAV 24-bit": (".wav", 24), "WAV 16-bit": (".wav", 16), "WAV 32-bit float": (".wav", 32),
    "FLAC": (".flac", 24), "MP3 (محتاج ffmpeg)": (".mp3", 24),
}
STATUS_ICON = {"wait": "⏳", "run": "⚙️", "ok": "✅", "err": "❌", "stop": "⏹", "ana": "🔍"}


def fmt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    m, s = divmod(sec, 60)
    h, m = divmod(int(m), 60)
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m:02d}:{s:04.1f}"


def open_path(path: str) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)                                # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def resource(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class App:
    # ───────────────────────── البناء ─────────────────────────
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(f"{APP_NAME}  v{VERSION}")
        root.configure(bg=BG)
        root.geometry("1180x780")
        root.minsize(1020, 700)
        try:
            root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
        except Exception:
            pass

        fams = set(tkfont.families())
        self.ff = next((f for f in ("Segoe UI", "Tahoma", "Noto Sans Arabic", "DejaVu Sans") if f in fams), "TkDefaultFont")
        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.paths: List[str] = []
        self.status: Dict[str, str] = {}
        self.cur: Optional[dict] = None          # {path, mono, sr, dur}
        self.analysis: Optional[eng.Analysis] = None
        self.cache: Dict = {}
        self.last_out = None                     # (y, sr)
        self.last_out_dir: Optional[str] = None
        self._proc = None
        self._env_cache = None

        self._style()
        self._vars()
        self._build()
        if not self._load_settings():
            self.on_preset()
        self._pump()
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.bind("<Control-o>", lambda e: self.add_files())

    # ───────────────────────── الستايل ─────────────────────────
    def _style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        f = (self.ff, 10)
        st.configure(".", background=BG, foreground=FG, font=f, borderwidth=0, focuscolor=BG)
        st.configure("TFrame", background=BG)
        st.configure("Panel.TFrame", background=PANEL)
        st.configure("Card.TFrame", background=CARD)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("Card.TLabel", background=CARD, foreground=FG)
        st.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=(self.ff, 9))
        st.configure("Title.TLabel", background=BG, foreground=ACC, font=(self.ff, 20, "bold"))
        st.configure("Sub.TLabel", background=BG, foreground=MUTED, font=(self.ff, 10))
        st.configure("Stat.TLabel", background=CARD, foreground=FG, font=(self.ff, 15, "bold"))
        st.configure("StatCap.TLabel", background=CARD, foreground=MUTED, font=(self.ff, 9))
        st.configure("Warn.TLabel", background=BG, foreground=WARN, font=(self.ff, 9))
        st.configure("TButton", background=CARD, foreground=FG, padding=(12, 7), relief="flat")
        st.map("TButton", background=[("active", BORDER), ("disabled", PANEL)],
               foreground=[("disabled", MUTED)])
        st.configure("Accent.TButton", background=ACC, foreground="#001018",
                     font=(self.ff, 11, "bold"), padding=(18, 9))
        st.map("Accent.TButton", background=[("active", "#67e8f9"), ("disabled", ACC_DK)],
               foreground=[("disabled", "#031a22")])
        st.configure("Danger.TButton", background="#7f1d1d", foreground="#fee2e2")
        st.map("Danger.TButton", background=[("active", "#b91c1c"), ("disabled", PANEL)])
        st.configure("TCheckbutton", background=CARD, foreground=FG)
        st.map("TCheckbutton", background=[("active", CARD)])
        st.configure("TRadiobutton", background=CARD, foreground=FG)
        st.map("TRadiobutton", background=[("active", CARD)])
        st.configure("TEntry", fieldbackground=BG, foreground=FG, insertcolor=FG, padding=4)
        st.configure("TCombobox", fieldbackground=BG, background=CARD, foreground=FG,
                     arrowcolor=ACC, padding=4)
        st.map("TCombobox", fieldbackground=[("readonly", BG)], foreground=[("readonly", FG)])
        self.root.option_add("*TCombobox*Listbox.background", CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACC_DK)
        st.configure("Horizontal.TScale", background=CARD, troughcolor=BG)
        st.configure("Horizontal.TProgressbar", troughcolor=PANEL, background=ACC, thickness=8)
        st.configure("TNotebook", background=BG, tabmargins=(0, 0, 0, 0))
        st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 7))
        st.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", ACC)])

    def _vars(self):
        d = eng.Params()
        self.preset = tk.StringVar(value=eng.DEFAULT_PRESET)
        self.cut = tk.BooleanVar(value=True)
        self.sens = tk.DoubleVar(value=0.0)
        self.nr = tk.DoubleVar(value=d.noise_reduction_strength)
        self.pause = tk.DoubleVar(value=d.pause_min_ms)
        self.loud = tk.StringVar(value=list(LOUD_CHOICES)[3])
        self.presence = tk.BooleanVar(value=False)
        self.safe = tk.BooleanVar(value=True)
        self.fmt = tk.StringVar(value="WAV 24-bit")
        self.outmode = tk.StringVar(value="same")
        self.outdir = tk.StringVar(value="")
        self.want_labels = tk.BooleanVar(value=True)
        self.want_report = tk.BooleanVar(value=False)
        self.want_video = tk.BooleanVar(value=True)
        self.want_audio_too = tk.BooleanVar(value=False)
        self.want_gpu = tk.BooleanVar(value=True)
        self.adv: Dict[str, tk.StringVar] = {
            k: tk.StringVar(value=str(v)) for k, v in dict(
                min_silence_ms=d.min_silence_ms, pad_before_ms=d.pad_before_ms,
                pad_after_ms=d.pad_after_ms, crossfade_ms=d.crossfade_ms,
                highpass_hz=d.highpass_hz, comp_threshold_db=d.comp_threshold_db,
                comp_ratio=d.comp_ratio, ceiling_db=d.ceiling_db, silence_thresh_db="").items()}
        self.adv["silence_thresh_db"].set("")

    # ───────────────────────── مكونات صغيرة ─────────────────────────
    def card(self, parent, title: Optional[str] = None, **pk):
        fr = ttk.Frame(parent, style="Card.TFrame")
        fr.pack(fill=pk.pop("fill", "x"), pady=pk.pop("pady", 6), **pk)
        if title:
            ttk.Label(fr, text=title, style="Card.TLabel", font=(self.ff, 10, "bold"),
                      foreground=ACC).pack(anchor="e", padx=12, pady=(10, 2))
        return fr

    def slider(self, parent, label, var, lo, hi, fmt, hint=""):
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", padx=12, pady=5)
        top = ttk.Frame(row, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text=label, style="Card.TLabel").pack(side="right")
        val = ttk.Label(top, text="", style="Card.TLabel", foreground=ACC, font=(self.ff, 10, "bold"))
        val.pack(side="left")
        ttk.Scale(row, from_=lo, to=hi, variable=var, orient="horizontal").pack(fill="x", pady=(2, 0))
        if hint:
            ttk.Label(row, text=hint, style="Muted.TLabel").pack(anchor="e")
        var.trace_add("write", lambda *a: val.config(text=fmt(var.get())))
        val.config(text=fmt(var.get()))

    def combo(self, parent, label, var, values, width=26):
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", padx=12, pady=5)
        ttk.Label(row, text=label, style="Card.TLabel").pack(side="right")
        cb = ttk.Combobox(row, textvariable=var, values=list(values), state="readonly",
                          width=width, justify="right")
        cb.pack(side="left")
        return cb

    # ───────────────────────── الواجهة ─────────────────────────
    def _build(self):
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        head = ttk.Frame(root)
        head.grid(row=0, column=0, columnspan=2, sticky="ew", padx=18, pady=(12, 4))
        logo = resource("logo.png")
        if os.path.exists(logo):
            try:
                img = tk.PhotoImage(file=logo)
                root.iconphoto(True, img)
                small = img.subsample(max(1, img.width() // 56))
                lb = ttk.Label(head, image=small)
                lb.image = small
                lb.pack(side="right", padx=(10, 0))
            except Exception:
                pass
        tb = ttk.Frame(head)
        tb.pack(side="right")
        ttk.Label(tb, text="حارس الكلام", style="Title.TLabel").pack(anchor="e")
        ttk.Label(tb, text="قص الصمت وتحسين الصوت من غير ما يتقطع حرف واحد", style="Sub.TLabel").pack(anchor="e")

        # ----- العمود الأيمن: الإعدادات -----
        side = ttk.Frame(root, width=410)
        side.grid(row=1, column=1, sticky="ns", padx=(0, 18), pady=(0, 12))
        side.grid_propagate(False)
        nb = ttk.Notebook(side)
        nb.pack(fill="both", expand=True)
        t1, t2, t3 = (ttk.Frame(nb, style="Card.TFrame") for _ in range(3))
        nb.add(t1, text="  الإعدادات  ")
        nb.add(t2, text="  متقدم  ")
        nb.add(t3, text="  الإخراج  ")
        self._tab_basic(t1)
        self._tab_adv(t2)
        self._tab_out(t3)

        # ----- العمود الأيسر: المحتوى -----
        main = ttk.Frame(root)
        main.grid(row=1, column=0, sticky="nsew", padx=(18, 12), pady=(0, 12))
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)

        # الملفات
        fc = ttk.Frame(main, style="Card.TFrame")
        fc.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        bar = ttk.Frame(fc, style="Card.TFrame")
        bar.pack(fill="x", padx=10, pady=(8, 4))
        ttk.Button(bar, text="➕ إضافة ملفات", command=self.add_files).pack(side="right", padx=3)
        ttk.Button(bar, text="🗑 مسح الكل", command=self.clear_files).pack(side="right", padx=3)
        ttk.Button(bar, text="✖ حذف المحدد", command=self.remove_selected).pack(side="right", padx=3)
        self.drop_hint = ttk.Label(bar, text="(أو اسحب الملفات هنا)" if DND_FILES else "", style="Muted.TLabel")
        self.drop_hint.pack(side="left")
        self.lb = tk.Listbox(fc, height=4, bg=BG, fg=FG, selectbackground=ACC_DK, selectforeground=FG,
                             relief="flat", highlightthickness=0, activestyle="none",
                             font=(self.ff, 10), selectmode="browse")
        self.lb.pack(fill="x", padx=10, pady=(0, 10))
        self.lb.bind("<<ListboxSelect>>", lambda e: self.on_select())
        if DND_FILES:
            try:
                self.lb.drop_target_register(DND_FILES)
                self.lb.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

        # أرقام
        sc = ttk.Frame(main, style="Card.TFrame")
        sc.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.stat: Dict[str, ttk.Label] = {}
        for i, (k, cap) in enumerate((("orig", "المدة الأصلية"), ("new", "المدة بعد القص"),
                                      ("saved", "الوقت الموفَّر"), ("cuts", "عدد القصات"))):
            sc.columnconfigure(i, weight=1)
            cell = ttk.Frame(sc, style="Card.TFrame")
            cell.grid(row=0, column=3 - i, sticky="ew", padx=6, pady=8)
            lab = ttk.Label(cell, text="—", style="Stat.TLabel")
            lab.pack()
            ttk.Label(cell, text=cap, style="StatCap.TLabel").pack()
            self.stat[k] = lab

        # الموجة + اللوج
        mid = ttk.Frame(main, style="Card.TFrame")
        mid.grid(row=2, column=0, sticky="nsew")
        mid.rowconfigure(1, weight=1)
        mid.columnconfigure(0, weight=1)
        legend = ttk.Frame(mid, style="Card.TFrame")
        legend.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 0))
        ttk.Label(legend, text="■ كلام محتفَظ بيه", style="Card.TLabel", foreground=ACC).pack(side="right", padx=8)
        ttk.Label(legend, text="■ صمت هيتشال", style="Card.TLabel", foreground=BAD).pack(side="right", padx=8)
        self.canvas = tk.Canvas(mid, bg=BG, height=200, highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=10, pady=8)
        self.canvas.bind("<Configure>", lambda e: self.draw_wave())
        self.warn = ttk.Label(mid, text="", style="Warn.TLabel", wraplength=640, justify="right")
        self.warn.grid(row=2, column=0, sticky="e", padx=12)
        self.logbox = tk.Text(mid, height=6, bg=BG, fg=MUTED, relief="flat", font=("Consolas", 9),
                              highlightthickness=0, wrap="word")
        self.logbox.grid(row=3, column=0, sticky="ew", padx=10, pady=(4, 10))
        mid.rowconfigure(3, weight=0)

        # الأزرار والتقدم
        act = ttk.Frame(main)
        act.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.btn_run = ttk.Button(act, text="▶  ابدأ المعالجة", style="Accent.TButton",
                                  command=lambda: self.start("process"))
        self.btn_run.pack(side="right", padx=3)
        self.btn_ana = ttk.Button(act, text="🔍 تحليل ومعاينة", command=lambda: self.start("analyze"))
        self.btn_ana.pack(side="right", padx=3)
        self.btn_stop = ttk.Button(act, text="⏹ إيقاف", style="Danger.TButton", command=self.stop, state="disabled")
        self.btn_stop.pack(side="right", padx=3)
        ttk.Button(act, text="📂 فتح المجلد", command=self.open_out).pack(side="left", padx=3)
        ttk.Button(act, text="🎧 الناتج", command=self.play_result).pack(side="left", padx=3)
        ttk.Button(act, text="🎧 الأصلي", command=self.play_original).pack(side="left", padx=3)
        ttk.Button(act, text="🔇", width=3, command=self.stop_play).pack(side="left", padx=3)

        self.prog = ttk.Progressbar(main, mode="determinate", maximum=100)
        self.prog.grid(row=4, column=0, sticky="ew", pady=(10, 2))
        self.status_lbl = ttk.Label(main, text="جاهز", style="Sub.TLabel")
        self.status_lbl.grid(row=5, column=0, sticky="e")

    def _tab_basic(self, t):
        c = self.card(t, "الاستايل الجاهز")
        self.combo(c, "Preset", self.preset, eng.PRESETS.keys(), 30).bind(
            "<<ComboboxSelected>>", lambda e: self.on_preset())
        ttk.Label(c, text="اختار نمط وبعدها عدّل بالسلايدرز تحت لو حبيت.", style="Muted.TLabel").pack(anchor="e", padx=12, pady=(0, 8))

        c = self.card(t, "القص")
        ttk.Checkbutton(c, text="قص فترات الصمت", variable=self.cut).pack(anchor="e", padx=12, pady=4)
        self.slider(c, "الحساسية", self.sens, -8, 3, lambda v: f"{v:+.1f} dB",
                    "أقل = أأمن (أي صوت خافت يتحسب كلام) · أعلى = قص أكتر")
        self.slider(c, "أقصر وقفة بتتساب", self.pause, 100, 600, lambda v: f"{v:.0f} ms",
                    "الصمت الطويل بيتقلّص لوقفة تتناسب مع طوله (مش أقل من كده)")

        c = self.card(t, "الصوت")
        self.slider(c, "تقليل الضوضاء", self.nr, 0, 0.9, lambda v: f"{v * 100:.0f}%",
                    "العالي ممكن يأثر على س/ش/ف/ه — الأقصى 60% في Safe Mode")
        self.combo(c, "مستوى الصوت", self.loud, LOUD_CHOICES.keys(), 26)
        ttk.Checkbutton(c, text="وضوح الصوت (Presence خفيف)", variable=self.presence).pack(anchor="e", padx=12, pady=(4, 8))

        c = self.card(t, "الحماية")
        ttk.Checkbutton(c, text="🛡️ Safe Speech Mode — مُوصى بيه", variable=self.safe).pack(anchor="e", padx=12, pady=(6, 2))
        ttk.Label(c, text="بيفرض حدود آمنة تمنع قص بداية/نهاية الكلمات.", style="Muted.TLabel").pack(anchor="e", padx=12, pady=(0, 8))

    def _tab_adv(self, t):
        c = self.card(t, "معاملات يدوية")
        labels = dict(min_silence_ms="أقصر صمت يتقصّر (ms)", pad_before_ms="هامش قبل الكلام (ms)",
                      pad_after_ms="هامش بعد الكلام (ms)", crossfade_ms="Micro-Fade (ms)",
                      highpass_hz="فلتر الرمبل Hz (0 = قفل)", comp_threshold_db="عتبة الضغط (dB)",
                      comp_ratio="نسبة الضغط", ceiling_db="سقف الـ Limiter (dB)",
                      silence_thresh_db="عتبة الصمت dB (فاضي = تلقائي)")
        for k, lab in labels.items():
            row = ttk.Frame(c, style="Card.TFrame")
            row.pack(fill="x", padx=12, pady=3)
            ttk.Label(row, text=lab, style="Card.TLabel").pack(side="right")
            ttk.Entry(row, textvariable=self.adv[k], width=9, justify="center").pack(side="left")
        ttk.Label(c, text="Safe Mode بيعدّل أي قيمة خطرة تلقائياً.", style="Muted.TLabel").pack(anchor="e", padx=12, pady=(6, 10))

    def _tab_out(self, t):
        c = self.card(t, "صيغة الحفظ")
        self.combo(c, "الصيغة", self.fmt, FORMATS.keys(), 22)
        r = ttk.Frame(c, style="Card.TFrame")
        r.pack(fill="x", padx=12, pady=(6, 10))
        ttk.Radiobutton(r, text="جنب الملف الأصلي", variable=self.outmode, value="same").pack(anchor="e")
        rr = ttk.Frame(r, style="Card.TFrame")
        rr.pack(fill="x", pady=2)
        ttk.Radiobutton(rr, text="في مجلد:", variable=self.outmode, value="custom").pack(side="right")
        ttk.Button(rr, text="اختيار", command=self.pick_outdir).pack(side="left")
        ttk.Entry(rr, textvariable=self.outdir, width=20).pack(side="left", padx=4)

        c = self.card(t, "ملفات إضافية")
        ttk.Checkbutton(c, text="ملف Labels لـ Audacity (أماكن القص)", variable=self.want_labels).pack(anchor="e", padx=12, pady=3)
        ttk.Checkbutton(c, text="تقرير JSON مفصّل", variable=self.want_report).pack(anchor="e", padx=12, pady=3)
        ttk.Checkbutton(c, text="🎬 لو الملف فيديو: اطلع فيديو MP4 مقصوص (بدل ملف صوت)", variable=self.want_video).pack(anchor="e", padx=12, pady=(3, 3))
        ttk.Checkbutton(c, text="🎧 احفظ ملف الصوت المعالج كمان مع الفيديو", variable=self.want_audio_too).pack(anchor="e", padx=12, pady=(3, 10))
        ttk.Checkbutton(c, text="⚡ تسريع بكرت الشاشة لو متاح (NVIDIA / Intel / AMD)", variable=self.want_gpu).pack(anchor="e", padx=12, pady=3)
        ttk.Label(c, text="الفيديو بيتقص على حدود الفريمات: مفيش فريم بيضيع والصوت متزامن.", style="Muted.TLabel").pack(anchor="e", padx=12, pady=(0, 8))

    # ───────────────────────── الإعدادات ─────────────────────────
    def on_preset(self):
        d = eng.params_from_preset(self.preset.get())
        self.cut.set(d.cut_silence)
        self.sens.set(d.thresh_offset_db)
        self.nr.set(d.noise_reduction_strength)
        self.pause.set(d.pause_min_ms)
        self.presence.set(d.presence_db > 0)
        if d.target_lufs is not None:
            key = {-14.0: 0, -16.0: 1, -18.0: 2}.get(float(d.target_lufs), 2)
            self.loud.set(list(LOUD_CHOICES)[key])
        else:
            self.loud.set(list(LOUD_CHOICES)[3])
        for k in ("min_silence_ms", "pad_before_ms", "pad_after_ms", "crossfade_ms", "highpass_hz",
                  "comp_threshold_db", "comp_ratio", "ceiling_db"):
            self.adv[k].set(str(getattr(d, k)))
        self.adv["silence_thresh_db"].set("")

    def get_params(self) -> eng.Params:
        def f(k, allow_empty=False):
            s = self.adv[k].get().strip()
            if s == "" and allow_empty:
                return None
            return float(s)
        mode, val = LOUD_CHOICES.get(self.loud.get(), ("rms", -18.0))
        pmin = float(self.pause.get())
        base = eng.params_from_preset(self.preset.get())
        pmax = base.pause_max_ms if abs(pmin - base.pause_min_ms) < 1.0 else max(pmin, round(pmin * 2.4))
        return eng.Params(
            cut_silence=self.cut.get(), min_silence_ms=f("min_silence_ms"),
            pad_before_ms=f("pad_before_ms"), pad_after_ms=f("pad_after_ms"),
            crossfade_ms=f("crossfade_ms"), pause_min_ms=pmin, pause_max_ms=pmax,
            silence_thresh_db=f("silence_thresh_db", True), thresh_offset_db=float(self.sens.get()),
            noise_reduction_strength=float(self.nr.get()), highpass_hz=f("highpass_hz"),
            presence_db=1.5 if self.presence.get() else 0.0,
            do_normalize=(mode != "off"), target_db=val if mode == "rms" else -18.0,
            target_lufs=val if mode == "lufs" else None,
            comp_threshold_db=f("comp_threshold_db"), comp_ratio=f("comp_ratio"),
            ceiling_db=f("ceiling_db"), safe_speech_mode=self.safe.get(),
            lead_keep_ms=base.lead_keep_ms, tail_keep_ms=base.tail_keep_ms,
            pause_full_ms=base.pause_full_ms)

    def _load_settings(self) -> bool:
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
                s = json.load(fh)
        except Exception:
            return False
        simple = dict(preset=self.preset, cut=self.cut, sens=self.sens, nr=self.nr, pause=self.pause,
                      loud=self.loud, presence=self.presence, safe=self.safe, fmt=self.fmt,
                      outmode=self.outmode, outdir=self.outdir, want_labels=self.want_labels,
                      want_report=self.want_report, want_video=self.want_video, want_gpu=self.want_gpu,
                      want_audio_too=self.want_audio_too)
        if s.get("v", 1) < 2:                 # إعدادات قديمة: خيار الفيديو كان مقفول افتراضياً، نتجاهله
            simple.pop("want_video", None)
        for k, v in simple.items():
            if k in s:
                try:
                    v.set(s[k])
                except Exception:
                    pass
        for k, v in s.get("adv", {}).items():
            if k in self.adv:
                self.adv[k].set(str(v))
        return True

    def _save_settings(self):
        try:
            data = {k: getattr(self, k).get() for k in (
                "preset", "cut", "sens", "nr", "pause", "loud", "presence", "safe", "fmt",
                "outmode", "outdir", "want_labels", "want_report", "want_video", "want_gpu", "want_audio_too")}
            data["v"] = 2
            data["adv"] = {k: v.get() for k, v in self.adv.items()}
            with open(SETTINGS_PATH, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def _close(self):
        self.cancel.set()
        self.stop_play()
        self._save_settings()
        self.root.destroy()

    # ───────────────────────── الملفات ─────────────────────────
    def _refresh_list(self):
        sel = self.lb.curselection()
        self.lb.delete(0, "end")
        for p in self.paths:
            self.lb.insert("end", f"{STATUS_ICON.get(self.status.get(p, 'wait'), '⏳')}  {os.path.basename(p)}")
        if sel and sel[0] < len(self.paths):
            self.lb.selection_set(sel[0])

    def add_paths(self, paths):
        ok = tuple(eng.AUDIO_EXTS + eng.VIDEO_EXTS)
        for p in paths:
            if os.path.isdir(p):
                self.add_paths([os.path.join(p, n) for n in sorted(os.listdir(p))])
            elif p.lower().endswith(ok) and p not in self.paths:
                self.paths.append(p)
                self.status[p] = "wait"
        self._refresh_list()
        if self.paths and not self.lb.curselection():
            self.lb.selection_set(0)
            self.on_select()

    def add_files(self):
        fs = filedialog.askopenfilenames(
            filetypes=[("Audio / Video", " ".join("*" + e for e in eng.AUDIO_EXTS + eng.VIDEO_EXTS)), ("All", "*.*")])
        if fs:
            self.add_paths(list(fs))

    def _on_drop(self, event):
        self.add_paths(list(self.root.tk.splitlist(event.data)))

    def remove_selected(self):
        sel = self.lb.curselection()
        if sel and not self.busy:
            self.paths.pop(sel[0])
            self._refresh_list()
            self.cur = None
            self.analysis = None
            self.draw_wave()

    def clear_files(self):
        if self.busy:
            return
        self.paths.clear()
        self.status.clear()
        self.cur = self.analysis = None
        self._refresh_list()
        self.draw_wave()
        self.set_stats()

    def selected_path(self) -> Optional[str]:
        sel = self.lb.curselection()
        if sel and sel[0] < len(self.paths):
            return self.paths[sel[0]]
        return self.paths[0] if self.paths else None

    def on_select(self):
        p = self.selected_path()
        if not p or (self.cur and self.cur["path"] == p):
            return
        self.cur = None
        self.analysis = None
        self.set_stats()
        self.warn.config(text="")
        self.draw_wave()
        threading.Thread(target=self._load_wave, args=(p,), daemon=True).start()

    def _load_wave(self, path):
        try:
            x, sr = eng.read_audio(path)
            self.q.put(("wave", path, x, sr))
        except Exception as e:
            self.q.put(("log", f"❌ مقدرتش أقرا {os.path.basename(path)}: {e}"))

    def pick_outdir(self):
        d = filedialog.askdirectory()
        if d:
            self.outdir.set(d)
            self.outmode.set("custom")

    # ───────────────────────── الرسم ─────────────────────────
    def draw_wave(self):
        c = self.canvas
        c.delete("all")
        W, H = max(c.winfo_width(), 100), max(c.winfo_height(), 60)
        if not self.cur:
            c.create_text(W // 2, H // 2, fill=MUTED, font=(self.ff, 12),
                          text="ضيف ملف صوت أو فيديو عشان تشوف الموجة هنا")
            return
        dur = self.cur["dur"]
        removed = self.analysis.removed_sec if self.analysis else []
        col_removed = np.zeros(W, dtype=bool)
        for a, b in removed:
            i0, i1 = int(a / dur * W), max(int(a / dur * W) + 1, int(np.ceil(b / dur * W)))
            col_removed[max(0, i0):min(W, i1)] = True
            c.create_rectangle(i0, 0, i1, H, fill="#3b1220", outline="")
        key = (self.cur["path"], W)
        if not self._env_cache or self._env_cache[0] != key:
            self._env_cache = (key, eng.waveform_envelope(self.cur["mono"], W))
        mn, mx = self._env_cache[1]
        peak = max(float(np.max(np.abs(mn))), float(np.max(np.abs(mx))), 1e-4)
        mid, k = H / 2, (H / 2 - 14) / peak
        for i in range(len(mn)):
            c.create_line(i, mid - mx[i] * k - 0.5, i, mid - mn[i] * k + 0.5,
                          fill=BAD if col_removed[i] else ACC)
        c.create_line(0, mid, W, mid, fill=BORDER)
        for frac in (0, 0.25, 0.5, 0.75, 1.0):
            x = min(W - 2, max(2, int(frac * W)))
            anchor = "w" if frac == 0 else ("e" if frac == 1 else "center")
            c.create_text(x, H - 7, text=fmt_time(frac * dur), fill=MUTED, font=(self.ff, 8), anchor=anchor)

    def set_stats(self, orig=None, new=None, cuts=None):
        if orig is None:
            for l in self.stat.values():
                l.config(text="—", foreground=FG)
            return
        saved = orig - new
        self.stat["orig"].config(text=fmt_time(orig))
        self.stat["new"].config(text=fmt_time(new))
        self.stat["saved"].config(text=f"{fmt_time(saved)}  ({100 * saved / max(orig, 1e-9):.0f}%)", foreground=OK)
        self.stat["cuts"].config(text=str(cuts))

    def log(self, msg):
        self.logbox.insert("end", msg + "\n")
        self.logbox.see("end")

    # ───────────────────────── التشغيل ─────────────────────────
    def start(self, mode):
        if self.busy:
            return
        if not self.paths:
            messagebox.showinfo("حارس الكلام", "ضيف ملف واحد على الأقل الأول.")
            return
        try:
            p = self.get_params()
        except ValueError:
            messagebox.showerror("خطأ", "تأكد إن القيم في تبويب «متقدم» أرقام صحيحة.")
            return
        paths = [self.selected_path()] if mode == "analyze" else list(self.paths)
        ext, bits = FORMATS.get(self.fmt.get(), (".wav", 24))
        opts = dict(ext=ext, bits=bits, mode_dir=self.outmode.get(), dir=self.outdir.get().strip(),
                    labels=self.want_labels.get(), report=self.want_report.get(), video=self.want_video.get(), audio_too=self.want_audio_too.get(), gpu=self.want_gpu.get())
        if opts["mode_dir"] == "custom" and not os.path.isdir(opts["dir"]):
            messagebox.showwarning("تنبيه", "اختار مجلد حفظ صحيح الأول.")
            return
        self.busy = True
        self.cancel.clear()
        for b in (self.btn_run, self.btn_ana):
            b.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.warn.config(text="")
        self.prog["value"] = 0
        threading.Thread(target=self._work, args=(mode, paths, p, opts), daemon=True).start()

    def stop(self):
        self.cancel.set()
        self.status_lbl.config(text="بوقف...")

    def _work(self, mode, paths, p, opts):
        q, N = self.q, len(paths)
        try:
            q.put(("log", f"SpeechGuard v{eng.__version__} | فيديو→فيديو: {'ON' if opts['video'] else 'OFF'} | GPU: {'ON' if opts['gpu'] else 'OFF'}"))
            for i, path in enumerate(paths):
                if self.cancel.is_set():
                    raise eng.Cancelled()
                name = os.path.basename(path)
                q.put(("fstatus", path, "run" if mode == "process" else "ana"))
                q.put(("log", f"━━ [{i + 1}/{N}] {name}"))
                scale = lambda f, m, i=i: q.put(("prog", (i + f) / N, f"{name} — {m}"))
                try:
                    if not os.path.isfile(path):
                        raise FileNotFoundError("الملف مش موجود (اتمسح أو اتنقل). شيله من القايمة وضيفه تاني.")
                    is_video = path.lower().endswith(eng.VIDEO_EXTS)
                    pe = p
                    if is_video and opts["video"] and mode == "process":
                        fps = eng.probe_fps(path)
                        if fps:
                            pe = dataclasses.replace(p, video_fps=fps)
                    key = (path, os.path.getmtime(path), json.dumps(dataclasses.asdict(pe), sort_keys=True, default=str))
                    if self.cache.get("key") == key:
                        x, sr, a = self.cache["x"], self.cache["sr"], self.cache["a"]
                        q.put(("log", "(استخدمت التحليل المحفوظ)"))
                    else:
                        x, sr = (self.cur["x"], self.cur["sr"]) if (self.cur and self.cur["path"] == path and "x" in self.cur) \
                            else eng.read_audio(path)
                        a = eng.analyze(x, sr, pe, lambda m: q.put(("log", m)), scale, self.cancel)
                        self.cache = dict(key=key, x=x, sr=sr, a=a)
                    q.put(("analysis", path, a))
                    for w in a.warnings:
                        q.put(("log", "⚠️ " + w))
                    if mode == "analyze":
                        q.put(("fstatus", path, "wait"))
                        continue
                    y, rep = eng.render(a, lambda m: q.put(("log", m)), scale, self.cancel)
                    out_dir = opts["dir"] if opts["mode_dir"] == "custom" else os.path.dirname(os.path.abspath(path))
                    as_video = is_video and opts["video"]
                    out = eng.default_output_path(path, out_dir, ".mp4" if as_video else opts["ext"])
                    base = os.path.splitext(out)[0]
                    if not as_video:
                        eng.write_audio(out, y, sr, opts["bits"])
                        q.put(("log", f"✅ اتحفظ: {out}"))
                    elif opts["audio_too"]:
                        eng.write_audio(base + opts["ext"], y, sr, opts["bits"])
                        q.put(("log", f"✅ صوت اتحفظ: {base + opts['ext']}"))
                    if opts["labels"]:
                        eng.write_labels(base + "_removed_labels.txt", rep["removed_regions_sec"])
                    if opts["report"]:
                        with open(base + "_report.json", "w", encoding="utf-8") as fh:
                            json.dump(rep, fh, ensure_ascii=False, indent=2)
                    if is_video and opts["video"]:
                        vscale = lambda f, m, i=i: q.put(("prog", (i + 0.5 + 0.5 * f) / N, f"{name} — {m}"))
                        eng.cut_video(path, rep["removed_regions_sec"], y, sr, base + ".mp4", pe.video_fps,
                                      lambda m: q.put(("log", m)), self.cancel, vscale, opts["gpu"])
                    q.put(("result", path, y, sr, rep, os.path.dirname(out)))
                    q.put(("fstatus", path, "ok"))
                except eng.Cancelled:
                    q.put(("fstatus", path, "stop"))
                    raise
                except Exception as e:
                    q.put(("fstatus", path, "err"))
                    q.put(("log", f"❌ {name}: {e}"))
            q.put(("prog", 1.0, "خلص ✔"))
        except eng.Cancelled:
            q.put(("log", "⏹ اتوقفت."))
            q.put(("prog", 0.0, "اتوقفت"))
        finally:
            q.put(("end",))

    def _pump(self):
        try:
            while True:
                m = self.q.get_nowait()
                k = m[0]
                if k == "log":
                    self.log(m[1])
                elif k == "prog":
                    self.prog["value"] = m[1] * 100
                    self.status_lbl.config(text=m[2])
                elif k == "fstatus":
                    self.status[m[1]] = m[2]
                    self._refresh_list()
                elif k == "wave":
                    _, path, x, sr = m
                    if self.selected_path() == path:
                        self.cur = dict(path=path, x=x, sr=sr, mono=x.mean(axis=1).astype(np.float32),
                                        dur=len(x) / sr)
                        self._env_cache = None
                        self.set_stats(self.cur["dur"], self.cur["dur"], 0)
                        self.draw_wave()
                elif k == "analysis":
                    _, path, a = m
                    if self.cur and self.cur["path"] == path:
                        self.analysis = a
                        kept = sum(b - c for c, b in a.kept_sec)
                        self.set_stats(a.n / a.sr, kept, len(a.removed_sec))
                        self.warn.config(text="\n".join("⚠️ " + w for w in a.warnings))
                        self.draw_wave()
                elif k == "result":
                    _, path, y, sr, rep, outdir = m
                    self.last_out, self.last_out_dir = (y, sr), outdir
                    if self.cur and self.cur["path"] == path:
                        self.set_stats(rep["original_sec"], rep["new_sec"], rep["cuts"])
                    self.log(f"📊 وفّرت {rep['saved_sec']}s ({rep['saved_pct']}%) | قمة {rep['peak_dbfs']} dBFS"
                             + (f" | {rep['lufs_out']} LUFS" if rep.get("lufs_out") is not None else ""))
                elif k == "end":
                    self.busy = False
                    for b in (self.btn_run, self.btn_ana):
                        b.config(state="normal")
                    self.btn_stop.config(state="disabled")
        except queue.Empty:
            pass
        self.root.after(80, self._pump)

    # ───────────────────────── سماع / فتح ─────────────────────────
    def stop_play(self):
        try:
            if sys.platform.startswith("win"):
                import winsound
                winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def _play(self, arr, sr):
        self.stop_play()
        try:
            from scipy.io import wavfile
            a = np.clip(arr, -1, 1)
            if a.ndim > 1 and a.shape[1] > 2:
                a = a[:, :2]
            path = os.path.join(tempfile.gettempdir(), "speechguard_preview.wav")
            wavfile.write(path, int(sr), (a * 32767).astype(np.int16))
            if sys.platform.startswith("win"):
                import winsound
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            else:
                cmd = (["afplay", path] if sys.platform == "darwin" else ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path])
                self._proc = subprocess.Popen(cmd)
        except Exception as e:
            self.log(f"❌ مقدرتش أشغّل الصوت: {e}")

    def play_original(self):
        if self.cur and "x" in self.cur:
            self._play(self.cur["x"], self.cur["sr"])

    def play_result(self):
        if self.last_out:
            self._play(*self.last_out)
        else:
            messagebox.showinfo("حارس الكلام", "شغّل المعالجة الأول وبعدها اسمع الناتج.")

    def open_out(self):
        d = self.last_out_dir or (os.path.dirname(self.paths[0]) if self.paths else None)
        if d:
            open_path(d)


def run_gui() -> None:
    try:                                 # وضوح أعلى على شاشات Windows
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # type: ignore[attr-defined]
    except Exception:
        pass
    root = TkinterDnD.Tk() if TkinterDnD else tk.Tk()
    App(root)
    root.mainloop()
