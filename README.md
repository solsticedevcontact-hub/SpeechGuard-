<p align="center"><img src="logo.png" width="140" alt="SpeechGuard"></p>

<h1 align="center">حارس الكلام | SpeechGuard</h1>
<p align="center"><b>اقصّر الصمت. لا تقطع الكلام.</b><br>برنامج مجاني لويندوز يحذف الفراغات الزائدة من تسجيلاتك الصوتية والمرئية ويحسّن جودة الصوت، مع الإبقاء على وقفات طبيعية بين الجمل. مصمم بعناية للغة العربية.</p>

<p align="center">
  <a href="https://github.com/solsticedevcontact-hub/SpeechGuard-/releases/latest/download/SpeechGuard.exe"><img src="https://img.shields.io/badge/⬇_تحميل-SpeechGuard.exe-22d3ee?style=for-the-badge" alt="download"></a>
  <a href="https://OWNER.github.io/SpeechGuard/"><img src="https://img.shields.io/badge/الموقع-GitHub_Pages-0e7490?style=for-the-badge" alt="site"></a>
</p>
<p align="center">
  <a href="https://github.com/solsticedevcontact-hub/SpeechGuard-/actions/workflows/ci.yml"><img src="https://github.com/solsticedevcontact-hub/SpeechGuard-/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-blue" alt="windows">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT">
</p>

---

## التحميل والتشغيل
1. من صفحة [Releases](https://github.com/solsticedevcontact-hub/SpeechGuard-/releases/latest) حمّل **`SpeechGuard.exe`** (ويندوز 10/11، بدون تثبيت، ffmpeg متضمّن بداخله).
2. شغّله واسحب ملفاتك للنافذة.
3. لو ظهرت «Windows protected your PC»: **More info ← Run anyway** (البرنامج غير موقَّع رقمياً). تقدر تتحقق من الملف بـ `SHA256.txt` المنشور جنبه.

## الجديد في v2.1 — إصلاح التقطيع وتسريع المعالجة
| المشكلة | السبب | الحل |
|---|---|---|
| **الصوت بيتقطع منه أجزاء** | كان الكشف بيتم بعد تقليل الضوضاء، فالحروف الخافتة (ه ف س ث) كانت بتتحسب صمت | الكشف دلوقتي على **الصوت الأصلي**، وتقليل الضوضاء بعد القص |
| **الكلام بيدخل في بعض** | أي صمت ≥ 100ms كان بيتقص لنفس الطول تقريباً | **وقفات متناسبة**: الصمت الأقصر من الحد بيتساب كما هو، والأطول بيتقلّص لوقفة تكبر مع طوله ومش بتنزل عن حد أدنى |
| **نقرات عند القص** | fade-out ثم fade-in | **Crossfade حقيقي متساوي القدرة** جوه الصمت بس |
| **الفيديو بيضيع منه فريمات / يفقد التزامن** | `trim/concat` لكل مقطع بمعدل متغيّر | قص على **حدود الفريمات** + إعادة ترقيم بمعدل ثابت (CFR): عدد الفريمات = المتوقع بالظبط |
| **بطء** | تنضيف الملف كله بما فيه الأجزاء المحذوفة | التنضيف على **الأجزاء المحتفظ بيها فقط** وبمعالجة **متوازية**، + تسريع **NVENC / QuickSync / AMF** للفيديو |

على جهاز اختبار عادي: معالجة 10 دقايق صوت نزلت من **8.0 ثانية إلى 4.8 ثانية**، والتحليل/المعاينة بقى أسرع لأنه مابيعملش تنضيف.

## الأنماط الجاهزة
| النمط | أنسب لـ | أقصر صمت يُقصَّر | الوقفة المتروكة |
|---|---|---|---|
| متوازن (موصى به) | معظم الاستخدامات | 0.3 ث | 0.2 – 0.5 ث |
| يوتيوب سريع | مقاطع سريعة الإيقاع | 0.25 ث | 0.13 – 0.3 ث |
| بودكاست طبيعي | حوارات بإيقاع مريح | 0.45 ث | 0.3 – 0.7 ث |
| حذر جداً | إلقاء بطيء أو تلاوة | 0.6 ث | 0.4 – 0.9 ث |
| **قص أقصى** | أقصى اختصار، وقفة صغيرة جداً | 0.15 ث | 0.10 – 0.12 ث |
| تنضيف فقط | تحسين الصوت بلا قص | — | — |

## كيف يعمل (خط المعالجة)
1. فلتر Rumble (زيرو فيز) ←
2. **كشف الكلام على الصوت الأصلي** (نطاقين 80–1000 / 1000–8000Hz + Hysteresis + WebRTC اختياري) ←
3. **وقفات متناسبة** + هوامش أمان قبل/بعد الكلام ←
4. **قص بـ Crossfade** جوه الصمت فقط ←
5. تقليل ضوضاء (بروفايل من الصمت الحقيقي، موازي) ←
6. ضغط معتدل ← 7. Presence اختياري ← 8. تسوية **LUFS** حقيقية (BS.1770) ← 9. Limiter بدون Clipping

**Safe Speech Mode** (مفعّل افتراضياً) يفرض حدوداً تمنع الإعدادات اللي بتقص أطراف الكلمات.

## تشغيل من الكود
```bash
pip install -r requirements.txt
python speechguard.py                              # الواجهة
python speechguard.py in.wav -o out.wav            # ملف واحد
python speechguard.py a.mp3 b.wav --outdir out --labels auto --report auto
python speechguard.py in.mp4                       # فيديو يدخل = فيديو MP4 يطلع (GPU تلقائي، --no-gpu لإيقافه)
python speechguard.py in.mp4 --max-cut            # قص أقصى بوقفة بسيطة جداً
python speechguard.py in.mp4 --no-video / --keep-audio
python speechguard.py in.wav --preset "بودكاست طبيعي" --pause-min-ms 250
python speechguard.py in.wav --dry-run             # تحليل بس
python speechguard.py --selftest                   # اختبار ذاتي (بما فيه تزامن الفيديو)
```
لـ MP3/M4A/الفيديو لازم `ffmpeg` في الـ PATH (أو ضع `ffmpeg.exe` جنب البرنامج / عيّن `SPEECHGUARD_FFMPEG`).

## المعاملات الأساسية
| المعامل | الافتراضي | المعنى |
|---|---|---|
| `min_silence_ms` | 300 | أقصر صمت يتقصّر. الأقصر منه لا يُمسّ |
| `pause_min_ms` / `pause_max_ms` | 200 / 500 | الوقفة المتروكة لأقصر / أطول صمت |
| `pad_before_ms` / `pad_after_ms` | 45 / 70 | هوامش أمان حوالين الكلام |
| `crossfade_ms` | 8 | طول الدمج جوه الصمت |
| `thresh_offset_db` | 0 | الحساسية: سالب = أأمن |
| `noise_reduction_strength` | 0.4 | أقصى 0.6 في Safe Mode |
| `target_lufs` | حسب النمط | -14 يوتيوب / -16 بودكاست |

## بناء الـ EXE
- **تلقائياً:** ادفع tag جديد → GitHub Actions يبني ويختبر وينشر الـ EXE:
  ```bash
  git tag v2.1.0 && git push --tags
  ```
- **يدوياً على ويندوز:** شغّل `build_exe.bat`.

## نشر الموقع على GitHub Pages
`Settings ← Pages ← Source: GitHub Actions`، ثم أي push يغيّر `docs/` ينشر الموقع. روابط التحميل في الموقع تتضبط تلقائياً على مستودعك. (ولو فتحت `docs/index.html` محلياً: `python scripts/set_repo.py اسم_حسابك`).

## المساهمة والدعم
[CONTRIBUTING.md](CONTRIBUTING.md) · [Issues](https://github.com/solsticedevcontact-hub/SpeechGuard-/issues) · [SECURITY.md](SECURITY.md)

## الترخيص
MIT — راجع [LICENSE](LICENSE). إشعارات المكتبات الخارجية (ومنها ffmpeg) في [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
