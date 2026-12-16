@echo off
chcp 65001 >nul
echo === بناء SpeechGuard.exe ===
python -m pip install -r requirements.txt pyinstaller || goto :err
if not exist ffmpeg.exe (
  echo تحميل ffmpeg ...
  powershell -NoProfile -Command "Invoke-WebRequest https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip -OutFile ffmpeg.zip; Expand-Archive ffmpeg.zip ffmpeg_tmp -Force; Copy-Item (Get-ChildItem ffmpeg_tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1).FullName ffmpeg.exe; Remove-Item ffmpeg.zip,ffmpeg_tmp -Recurse -Force" || goto :err
)
pyinstaller --noconsole --onefile --name SpeechGuard --icon logo.ico --add-data "logo.png;." --add-binary "ffmpeg.exe;." --collect-all tkinterdnd2 --exclude-module matplotlib --exclude-module pandas --exclude-module PIL speechguard.py || goto :err
echo.
echo الملف جاهز في dist\SpeechGuard.exe
pause
exit /b 0
:err
echo حصل خطأ في البناء.
pause
exit /b 1
