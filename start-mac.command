#!/bin/bash
# Двойной клик в Finder запускает C2Panel (при первом запуске: правый клик → Открыть).
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Не найден python3. Установите Python 3.9+ с https://www.python.org/downloads/"
  read -r -p "Нажмите Enter, чтобы закрыть"
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "Первый запуск: готовлю окружение, это займёт минуту..."
  python3 -m venv .venv || exit 1
  .venv/bin/python -m pip install --upgrade pip >/dev/null
fi
# новые версии программы могут требовать новых библиотек — доставляем, когда меняется requirements.txt
if ! cmp -s requirements.txt .venv/requirements.txt; then
  echo "Устанавливаю библиотеки..."
  .venv/bin/python -m pip install -r requirements.txt || exit 1
  cp requirements.txt .venv/requirements.txt
fi

exec .venv/bin/python app.py
