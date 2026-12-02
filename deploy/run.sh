#!/usr/bin/env bash
# Arranca Ollama (si no está corriendo) + la API (uvicorn) en segundo plano.
# Uso: bash deploy/run.sh        (desde cualquier carpeta)
# Configuración: archivo .env en la raíz del proyecto (ver .env.example).
set -uo pipefail
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$R"
source venv/bin/activate
[ -f "$R/.env" ] && set -a && source "$R/.env" && set +a

# --- librerías CUDA 12 (cuBLAS / cuDNN 9) para faster-whisper / CTranslate2
NV=$(python -c "import nvidia; print(list(nvidia.__path__)[0])" 2>/dev/null || true)
if [ -n "$NV" ] && [ -d "$NV/cublas/lib" ]; then
  export LD_LIBRARY_PATH=$NV/cublas/lib:$NV/cudnn/lib:${LD_LIBRARY_PATH:-}
elif [ -n "${CUDA_LIBS:-}" ]; then
  export LD_LIBRARY_PATH=$CUDA_LIBS:${LD_LIBRARY_PATH:-}
else  # instalación original en ws1 (libs tomadas de un entorno conda)
  T=$HOME/miniconda3/envs/train_cae/lib/python3.10/site-packages/nvidia
  [ -d "$T" ] && export LD_LIBRARY_PATH=$T/cublas/lib:$T/cudnn/lib:${LD_LIBRARY_PATH:-}
fi

# --- modelos y binarios (se pueden sobrescribir en .env)
[ -z "${WHISPER_MODEL:-}" ] && [ -d "$R/models/faster-whisper-large-v3" ] && export WHISPER_MODEL=$R/models/faster-whisper-large-v3
export WHISPER_MODEL=${WHISPER_MODEL:-large-v3}
if [ -z "${FFMPEG:-}" ]; then
  if [ -x "$HOME/miniconda3/envs/s2dr4/bin/ffmpeg" ]; then export FFMPEG=$HOME/miniconda3/envs/s2dr4/bin/ffmpeg; else export FFMPEG=ffmpeg; fi
fi
export LLM_MODEL=${LLM_MODEL:-qwen3:30b-a3b-instruct-2507-q4_K_M}
OLLAMA_BIN=${OLLAMA_BIN:-$(command -v ollama || echo "$HOME/ollama/bin/ollama")}

# --- Ollama (solo en localhost)
if ! curl -s -m 2 localhost:11434/api/version >/dev/null; then
  OLLAMA_HOST=127.0.0.1:11434 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_KEEP_ALIVE=60m \
  OLLAMA_NUM_PARALLEL=2 OLLAMA_MAX_LOADED_MODELS=1 \
  setsid "$OLLAMA_BIN" serve >"$R/ollama.log" 2>&1 < /dev/null &
  sleep 3
fi

# --- API
pkill -f "uvicorn app.main:ap[p]" 2>/dev/null; sleep 1
if [ "${FOREGROUND:-0}" = "1" ]; then   # para systemd
  exec uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8077}" --timeout-keep-alive 75
fi
setsid uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8077}" --timeout-keep-alive 75 >>"$R/server.log" 2>&1 < /dev/null &
sleep 4
curl -s -m 5 "localhost:${PORT:-8077}/api/health"; echo
