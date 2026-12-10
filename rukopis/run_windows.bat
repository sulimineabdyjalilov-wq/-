@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (echo Установите Python 3.10+ с python.org ^(галочка "Add to PATH"^) & pause & exit /b)
if not exist ".venv" (
  echo Первый запуск: устанавливаю библиотеки...
  python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
start "" ".venv\Scripts\pythonw.exe" main.py
