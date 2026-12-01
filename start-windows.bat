@echo off
chcp 65001 >nul
cd /d "%~dp0"
title C2Panel

where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo Не найден Python. Установите Python 3.9+ с https://www.python.org/downloads/
  echo При установке отметьте галочку "Add python.exe to PATH".
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Первый запуск: готовлю окружение, это займёт минуту...
  %PY% -m venv .venv || (pause & exit /b 1)
  ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
)
rem новые версии программы могут требовать новых библиотек - доставляем, когда меняется requirements.txt
fc /b requirements.txt ".venv\requirements.txt" >nul 2>nul
if errorlevel 1 (
  echo Устанавливаю библиотеки...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || (pause & exit /b 1)
  copy /y requirements.txt ".venv\requirements.txt" >nul
)

".venv\Scripts\python.exe" app.py
pause
