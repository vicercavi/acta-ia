#!/usr/bin/env bash
# Instalación en Ubuntu 22.04/24.04 (servidor o WSL) con GPU NVIDIA.
# Uso:  bash deploy/install.sh            (desde la raíz del proyecto clonado)
# Variables opcionales: LLM_MODEL, SKIP_OLLAMA=1, SKIP_MODELS=1
set -euo pipefail
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$R"
LLM_MODEL=${LLM_MODEL:-qwen3:30b-a3b-instruct-2507-q4_K_M}

echo "==> 1/6 Paquetes del sistema (ffmpeg, fuentes para PDF, python venv)"
if command -v apt-get >/dev/null; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq ffmpeg fonts-dejavu-core python3-venv python3-pip curl zstd
fi

echo "==> 2/6 GPU"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader || echo "AVISO: no se detecta GPU NVIDIA (funcionará en CPU, muy lento)"

echo "==> 3/6 Entorno Python (venv) y dependencias"
[ -d venv ] || python3 -m venv venv
source venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt
# cuBLAS 12 + cuDNN 9 que necesita CTranslate2 (faster-whisper) — sin instalar CUDA en el sistema
pip install -q "nvidia-cublas-cu12" "nvidia-cudnn-cu12==9.*"

echo "==> 4/6 Configuración (.env)"
if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s/^APP_PASSWORD=.*/APP_PASSWORD=$(python -c 'import secrets;print(secrets.token_urlsafe(9))')/" .env
  sed -i "s/^APP_SECRET=.*/APP_SECRET=$(python -c 'import secrets;print(secrets.token_hex(32))')/" .env
  echo "    .env creado. Contraseña inicial del usuario 'admin':"; grep '^APP_PASSWORD' .env
fi

if [ "${SKIP_OLLAMA:-0}" != "1" ]; then
  echo "==> 5/6 Ollama"
  command -v ollama >/dev/null || curl -fsSL https://ollama.com/install.sh | sh
  # el instalador oficial crea un servicio que escucha solo en localhost; si no hay systemd, se arranca a mano
  curl -s -m 2 localhost:11434/api/version >/dev/null || { (OLLAMA_HOST=127.0.0.1:11434 setsid ollama serve >ollama.log 2>&1 < /dev/null &); sleep 4; }
  [ "${SKIP_MODELS:-0}" = "1" ] || ollama pull "$LLM_MODEL"
fi

if [ "${SKIP_MODELS:-0}" != "1" ]; then
  echo "==> 6/6 Modelo Whisper large-v3 (~3 GB)"
  python - <<'EOF'
from huggingface_hub import snapshot_download
p = snapshot_download("Systran/faster-whisper-large-v3", local_dir="models/faster-whisper-large-v3")
print("    Whisper en", p)
EOF
  python - <<'EOF'
import os, ctranslate2
print("    GPUs visibles para CTranslate2:", ctranslate2.get_cuda_device_count())
EOF
fi

echo
echo "Listo. Arrancar con:  bash deploy/run.sh   → http://localhost:8077  (usuario: admin)"
