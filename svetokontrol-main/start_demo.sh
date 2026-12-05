#!/usr/bin/env bash
# macOS / Linux: запуск «Светоконтроля» — FastAPI + дашборд на http://127.0.0.1:8000
# Закрытый контур: всё работает локально, внешние API не нужны.
# Данные: распакуйте for_teammate_data.zip в папку data/ (svetokontrol.db + evidence/).
set -e
cd "$(dirname "$0")"
if [ ! -f data/svetokontrol.db ] && [ -f for_teammate_data.zip ]; then mkdir -p data && (cd data && unzip -qo ../for_teammate_data.zip); fi
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q "fastapi>=0.115,<0.116" "uvicorn[standard]" python-multipart python-docx openpyxl \
    opencv-python-headless numpy pillow astral httpx torch torchvision transformers ultralytics rapidocr-onnxruntime
fi
# Пересобираем дашборд, если его нет или исходники новее сборки
if command -v npm >/dev/null && { [ ! -d frontend/dist ] || [ -n "$(find frontend/src -newer frontend/dist/index.html -print -quit)" ]; }; then
  (cd frontend && { [ -d node_modules ] || npm ci; } && npm run build)
fi
export HF_HUB_DISABLE_XET=1
( sleep 3; open "http://127.0.0.1:8000" 2>/dev/null || xdg-open "http://127.0.0.1:8000" 2>/dev/null || true ) &
exec .venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
