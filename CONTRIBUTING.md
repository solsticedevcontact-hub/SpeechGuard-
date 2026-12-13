# المساهمة في حارس الكلام

شكراً لاهتمامك! القاعدة الذهبية للمشروع: **لا يُقصّ حرف من الكلام.** أي تغيير في القص لازم يحافظ عليها.

## البداية
```bash
git clone https://github.com/solsticedevcontact-hub/SpeechGuard- && cd SpeechGuard
pip install -r requirements-dev.txt
python -m pytest -q
python speechguard.py --selftest
python speechguard.py          # الواجهة
```

## هيكل الكود
| الملف | الدور |
|---|---|
| `sg_engine.py` | المحرك: كشف، وقفات، قص، تنضيف، LUFS، فيديو (بدون واجهة) |
| `sg_gui.py` | واجهة Tkinter |
| `speechguard.py` | نقطة التشغيل + CLI |
| `docs/` | الموقع (GitHub Pages) |
| `.github/workflows/` | CI، بناء الـ EXE، نشر الموقع |

## قبل الـ Pull Request
- أضف اختباراً في `tests/` (خصوصاً لو غيّرت القص).
- حدّث `CHANGELOG.md`.
- لو غيّرت قواعد الوقفات: حدّث جدول الأنماط في `README.md` و`docs/index.html`.

## الإبلاغ عن مشكلة
افتح Issue وارفق: النمط المستخدم، توقيت المشكلة في التسجيل، وتقرير JSON (تبويب الإخراج). **لا ترفع تسجيلات خاصة.**

## إصدار جديد
حدّث `__version__` في `sg_engine.py` ثم `git tag vX.Y.Z && git push --tags`.
