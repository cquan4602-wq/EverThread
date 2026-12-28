@echo off
cd /d "%~dp0"
echo Connect EverThread to local Codex and DeepSeek Harness?
echo Matched questions and replies will be saved locally and recalled across both clients.
choice /C YN
if errorlevel 2 exit /b 0
python connect.py on
pause
