@echo off
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw budget.py) || (start "" pythonw budget.py)
