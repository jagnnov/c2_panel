@echo off
rem Сборка C2Panel.exe (не нужен Python на целевом компьютере). Запускать на Windows.
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv || python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
".venv\Scripts\python.exe" -m pip install pyinstaller
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --onefile --name C2Panel --add-data "static;static" app.py
echo.
echo Готово: dist\C2Panel.exe  (данные будут храниться в папке data рядом с exe)
pause
