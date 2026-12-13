@echo off
chcp 65001 >nul
title EditKaro - video editor
cd /d "%~dp0"
echo.
echo   ===== EditKaro =====
echo.
set PY=
python -c "import sys" >nul 2>nul && set PY=python
if not defined PY py -3 -c "import sys" >nul 2>nul && set PY=py -3
if not defined PY goto nopython

rem ---- ffmpeg: pehle EditKaro ke apne folder mein dekho, phir system mein
if exist "%~dp0ffmpeg\bin\ffmpeg.exe" set "PATH=%~dp0ffmpeg\bin;%PATH%"
where ffmpeg >nul 2>nul || goto getffmpeg

:run
%PY% -c "import numpy" >nul 2>nul || %PY% -m pip install --user --quiet numpy
echo   Browser mein khul raha hai: http://localhost:8765
echo   Band karna ho to ye window close kar do.
echo.
%PY% server.py
pause
exit /b

:getffmpeg
echo   ffmpeg - free video engine - download ho raha hai, ek hi baar, lagbhag 90 MB...
if exist "%~dp0ffmpeg_tmp" rmdir /s /q "%~dp0ffmpeg_tmp"
mkdir "%~dp0ffmpeg_tmp"
curl.exe -L --fail --retry 3 -o "%~dp0ffmpeg_tmp\ff.zip" "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
if errorlevel 1 curl.exe -L --fail --retry 3 -o "%~dp0ffmpeg_tmp\ff.zip" "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
if not exist "%~dp0ffmpeg_tmp\ff.zip" goto ffail
echo   Extract kar raha hoon...
tar -xf "%~dp0ffmpeg_tmp\ff.zip" -C "%~dp0ffmpeg_tmp"
if errorlevel 1 powershell -NoProfile -Command "Expand-Archive -Force '%~dp0ffmpeg_tmp\ff.zip' '%~dp0ffmpeg_tmp'"
if not exist "%~dp0ffmpeg\bin" mkdir "%~dp0ffmpeg\bin"
for /r "%~dp0ffmpeg_tmp" %%F in (ffmpeg*.exe ffprobe*.exe) do copy /y "%%F" "%~dp0ffmpeg\bin\" >nul 2>nul
rmdir /s /q "%~dp0ffmpeg_tmp"
if not exist "%~dp0ffmpeg\bin\ffmpeg.exe" goto ffail
set "PATH=%~dp0ffmpeg\bin;%PATH%"
echo   ffmpeg ready!
echo.
goto run

:ffail
echo.
echo   ffmpeg download nahi hua. Internet check karo aur start.bat dobara chalao.
pause
exit /b

:nopython
echo   Python nahi mila. Ek baar install kar raha hoon, 2-3 minute lagenge...
winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
echo.
echo   Ho gaya. Ye window band karo aur start.bat DOBARA chalao.
pause
exit /b
