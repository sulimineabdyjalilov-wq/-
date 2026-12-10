@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv" call "run_windows.bat"
".venv\Scripts\python.exe" -m pip install pyinstaller
".venv\Scripts\pyinstaller.exe" --noconfirm --windowed --onefile --name Rukopis main.py
echo.
echo Готово: dist\Rukopis.exe
pause
