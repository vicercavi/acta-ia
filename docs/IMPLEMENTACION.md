# Guía de implementación — Acta IA

Cómo instalar, configurar, publicar y mantener **Acta IA** en un servidor propio. Todo funciona con modelos open-weights que corren en tu servidor: el audio y las transcripciones no se envían a servicios externos de IA.

---

## 1. Arquitectura

```
 Navegador / celular                         Servidor (Linux o WSL2 + GPU NVIDIA)
┌─────────────────────────┐   HTTPS   ┌──────────────────────────────────────────────┐
│ SPA (app/static)        │ ───────▶ │ FastAPI + uvicorn (app/main.py) :8077          │
│ · Grabación PCM 16 kHz  │  chunks  │  ├─ live.py   transcripción incremental        │
│   en IndexedDB (offline)│  de 10 s │  ├─ jobs.py   cola: transcribir → resumir      │
│ · Subida por partes     │          │  ├─ asr.py    Whisper large-v3 (faster-whisper)│
│ · Acta, transcripción,  │          │  ├─ llm.py    Qwen3-30B-A3B vía Ollama :11434  │
│   chat, exportación     │          │  ├─ export.py PDF / Word                       │
└─────────────────────────┘          │  └─ auth.py   usuarios, sesiones, enlaces      │
                                      │ data/  (reuniones, usuarios, enlaces) — JSON   │
                                      └──────────────────────────────────────────────┘
```

- **Transcripción**: Whisper large-v3 con faster-whisper (CTranslate2, fp16, VAD, marcas de tiempo por palabra).
- **Resumen y preguntas**: Qwen3-30B-A3B-Instruct-2507 (Q4_K_M) servido por Ollama, con salida JSON restringida por esquema y en modo map-reduce para reuniones largas.
- **Almacenamiento**: archivos en `data/meetings/<id>/` (`meta.json`, audio, `transcript.json`, `summary.json`). No necesita base de datos.

---

## 2. Requisitos

| | Mínimo | Recomendado (configuración original) |
|---|---|---|
| GPU | NVIDIA de 16 GB de VRAM (con modelos más pequeños, ver §10) | **24–32 GB** (p. ej. RTX 4090, RTX 5000 Ada, A5000) |
| Driver NVIDIA | ≥ 550 (CUDA 12) | el más reciente |
| RAM | 32 GB | 64 GB |
| Disco | 40 GB libres (modelos ~22 GB + audios) | SSD |
| SO | Ubuntu 22.04/24.04, o Windows 10/11 con **WSL2** + Ubuntu | |

> Las GPU antiguas (Kepler/Maxwell, p. ej. Tesla K80) **no sirven**: Ollama y CTranslate2 actuales no las soportan. En CPU funciona, pero cada reunión tarda varias veces su duración.

Referencia (RTX 5000 Ada 32 GB): 1 h de audio se transcribe en ~1–2 min y el acta se genera en ~1–2 min.

---

## 3. Instalación rápida

```bash
git clone https://github.com/<usuario>/acta-ia.git
cd acta-ia
bash deploy/install.sh      # paquetes, venv, CUDA libs, .env, Ollama + Qwen3, Whisper (~22 GB de descarga)
bash deploy/run.sh          # arranca Ollama y la API
```

Abre `http://localhost:8077` e ingresa con el usuario **admin** y la contraseña que mostró el instalador (está en `.env`, `APP_PASSWORD`).

Opciones del instalador: `SKIP_MODELS=1` (no descarga modelos), `SKIP_OLLAMA=1` (ya tienes Ollama), `LLM_MODEL=...` (otro modelo).

---

## 4. Instalación paso a paso (manual)

```bash
# 1. Sistema
sudo apt-get update && sudo apt-get install -y ffmpeg fonts-dejavu-core python3-venv curl zstd
nvidia-smi                                   # debe mostrar la GPU

# 2. Python
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"   # libs que necesita CTranslate2

# 3. Configuración
cp .env.example .env && nano .env            # define APP_PASSWORD y APP_SECRET

# 4. LLM
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M

# 5. Whisper (opcional: si no, se descarga solo en el primer uso)
python -c "from huggingface_hub import snapshot_download as d; d('Systran/faster-whisper-large-v3', local_dir='models/faster-whisper-large-v3')"

# 6. Arrancar
bash deploy/run.sh
```

`deploy/run.sh` carga `.env`, agrega al `LD_LIBRARY_PATH` las librerías cuBLAS/cuDNN del venv, arranca Ollama si no está corriendo (solo en `127.0.0.1`) y lanza uvicorn en segundo plano (log en `server.log`).

---

## 5. Configuración (`.env`)

| Variable | Para qué | Valor por defecto |
|---|---|---|
| `APP_PASSWORD` | Contraseña inicial del usuario `admin` (solo al crearlo) | aleatoria (se imprime en el log) |
| `APP_SECRET` | Firma de las sesiones. Si cambia, se cierran todas | aleatoria en `data/.secret` |
| `PORT`, `HOST` | Puerto e interfaz de la API | `8077`, `0.0.0.0` |
| `DATA_DIR` | Carpeta de datos | `./data` |
| `LLM_MODEL` | Modelo de Ollama | `qwen3:30b-a3b-instruct-2507-q4_K_M` |
| `OLLAMA_URL` | Dirección de Ollama | `http://127.0.0.1:11434` |
| `WHISPER_MODEL` | Nombre o ruta del modelo Whisper | `large-v3` (o `models/faster-whisper-large-v3` si existe) |
| `WHISPER_LANG` | Idioma de las reuniones | `es` |
| `AUDIO_ENHANCE` | Filtro ffmpeg previo a Whisper (sube voces lejanas). `0` lo desactiva | highpass + afftdn + dynaudnorm |
| `FFMPEG`, `FONT_DIR` | Rutas de ffmpeg y de las fuentes DejaVu (PDF) | `ffmpeg`, `/usr/share/fonts/truetype/dejavu` |
| `SMTP_*` | Envío de actas por correo desde el servidor (ver §8) | desactivado |

Reiniciar después de cambiar: `bash deploy/run.sh`.

---

## 6. Acceso desde otros equipos y celulares (HTTPS)

Los navegadores **solo permiten usar el micrófono en HTTPS** (o en `localhost`). Para grabar desde otro equipo o celular necesitas HTTPS. Opciones:

**a) URL temporal con Cloudflare (pruebas, 1 minuto)**
```bash
curl -L -o /tmp/cf.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo dpkg -i /tmp/cf.deb
bash deploy/tunnel.sh        # imprime https://xxxx.trycloudflare.com
```
La URL cambia cada vez que se reinicia el túnel.

**b) URL fija con Cloudflare Tunnel** (requiere una cuenta gratuita de Cloudflare y un dominio administrado en Cloudflare)
```bash
cloudflared tunnel login
cloudflared tunnel create acta-ia
cloudflared tunnel route dns acta-ia actas.tudominio.org
cloudflared tunnel run --url http://localhost:8077 acta-ia
# como servicio: sudo cloudflared service install
```

**c) Red interna con dominio y certificado propio**: nginx como proxy inverso a `127.0.0.1:8077` con un certificado (Let's Encrypt o el de la institución). Ajustes necesarios en nginx:
```nginx
client_max_body_size 20m;          # las subidas van en partes de 8 MB
proxy_read_timeout 300s;           # respuestas del chat en streaming
proxy_buffering off;
```

**d) Tailscale** (`tailscale serve` / `tailscale funnel`): HTTPS sin abrir puertos.

---

## 7. Arranque automático

**Linux con systemd**
```bash
# edita USUARIO y rutas en el archivo
sudo cp deploy/acta-ia.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now acta-ia
```

**Windows + WSL2**
1. Activa systemd en WSL: agrega en `/etc/wsl.conf`:
   ```ini
   [boot]
   systemd=true
   ```
   Luego, en Windows: `wsl --shutdown`. Después instala el servicio como en Linux.
2. Para que WSL se inicie al encender Windows, crea una tarea en el Programador de tareas, «Al iniciar el sistema», con la acción:
   `wsl.exe -d Ubuntu-24.04 -- bash -lc "bash ~/acta-ia/deploy/run.sh; bash ~/acta-ia/deploy/tunnel.sh"`

> Sin esto, si el equipo o WSL se reinicia, la aplicación queda apagada hasta que alguien ejecute `deploy/run.sh`.

---

## 8. Usuarios, publicación y correo

- **Usuarios**: el admin los crea en *menú de usuario → Usuarios*. Cada usuario ve solo sus reuniones; el admin ve todas. Las contraseñas se guardan con PBKDF2-SHA256.
- **Publicar**: *↗ Publicar y enviar* crea un enlace `/s/<token>` con vencimiento, opción de incluir audio o transcripción, contador de vistas y revocación.
- **Correo**: sin SMTP, el botón abre la app de correo del usuario con el texto listo. Para enviar desde el servidor, completa `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS` y `SMTP_FROM` en `.env` y reinicia. Con Office 365 o Gmail suele hacer falta una «contraseña de aplicación».

---

## 9. Operación

| Tarea | Comando |
|---|---|
| Estado (reuniones, cola, GPU, URL) | `bash deploy/status.sh` |
| Logs | `tail -f server.log` · `ollama.log` · `tunnel.log` |
| Reiniciar | `bash deploy/run.sh` |
| Actualizar a la última versión | `git pull && source venv/bin/activate && pip install -r requirements.txt && bash deploy/run.sh` |
| Procesar audios en lote | `python deploy/ingest.py audio.m4a "Título" "contexto"`, y luego reiniciar |
| Volver a encolar trabajos fallidos | `python deploy/requeue.py`, y luego reiniciar |
| Prueba de grabación en vivo / continuar | `python deploy/test_live.py audio.m4a` · `bash deploy/run_test_resume.sh` |

**Respaldo**: basta con copiar la carpeta `data/` (y `.env`). Ejemplo diario con cron:
`0 2 * * * tar czf /respaldos/acta-ia-$(date +\%F).tgz -C /home/USUARIO/acta-ia data .env`

---

## 10. Equipos con menos GPU

| VRAM | Whisper | LLM (`LLM_MODEL`) |
|---|---|---|
| 24–32 GB | `large-v3` | `qwen3:30b-a3b-instruct-2507-q4_K_M` (por defecto) |
| 16 GB | `large-v3` o `large-v3-turbo` | `qwen3:14b` |
| 8–12 GB | `large-v3-turbo` | `qwen3:8b` |
| Solo CPU | `large-v3-turbo` (lento) | `qwen3:30b-a3b-instruct-2507-q4_K_M` (≈3B activos, utilizable pero lento) |

Para `large-v3-turbo`: `WHISPER_MODEL=deepdml/faster-whisper-large-v3-turbo-ct2`. Los modelos más pequeños producen actas menos precisas.

---

## 11. Solución de problemas

| Síntoma | Causa y solución |
|---|---|
| «No se pudo grabar: no se detecta ningún micrófono» | El equipo no tiene micrófono. En **Escritorio remoto** el micrófono no llega a la sesión salvo que actives *Opciones → Recursos locales → Audio remoto → Grabar desde este equipo*. Mejor abre la URL en tu laptop o celular. |
| «el permiso del micrófono está bloqueado» | Permite el micrófono en el candado de la barra de direcciones. Si entraste por `http://IP:8077` desde otro equipo, el navegador lo bloquea siempre: usa HTTPS (§6). |
| `libcublas.so.12` / `libcudnn` no encontrado | Instala `nvidia-cublas-cu12` y `nvidia-cudnn-cu12==9.*` en el venv. `run.sh` agrega sus rutas automáticamente. |
| El acta queda en «Esperando LLM» | Ollama no responde: `curl localhost:11434/api/version` y revisa `ollama.log`. Cuando vuelve, el acta se genera sola en ≤30 s. |
| `CUDA out of memory` | Otro proceso usa la GPU (`nvidia-smi`), o hace falta un modelo más pequeño (§10). |
| PDF con letras raras o error de fuente | `sudo apt install fonts-dejavu-core`, o define `FONT_DIR`. |
| Pitidos o voces bajas en grabaciones de sala | Usa el modo «Sala» y un micrófono omnidireccional al centro de la mesa. El servidor aplica `AUDIO_ENHANCE`. |
| Se cerró la página mientras grababa | El audio queda guardado en el dispositivo. Al volver a abrir aparece «Grabación interrumpida → ▶ Continuar / ■ Finalizar». |

---

## 12. Seguridad

- No subas nunca `.env` ni `data/` al repositorio (ya están en `.gitignore`).
- Ollama escucha solo en `127.0.0.1`: no lo expongas a la red.
- Cambia la contraseña de `admin` después del primer ingreso (*menú de usuario → Cambiar contraseña*).
- Los enlaces públicos usan tokens aleatorios de 144 bits: usa vencimiento y revócalos cuando ya no se necesiten.
- Para una URL permanente prefiere un túnel con nombre o un proxy con certificado institucional, en vez de la URL temporal de `trycloudflare.com`.

---

## 13. API (resumen)

| Método y ruta | Uso |
|---|---|
| `POST /api/login` `{username,password}` · `POST /api/logout` · `GET /api/me` | Sesión |
| `GET /api/meetings` · `GET/PATCH/DELETE /api/meetings/{id}` | Reuniones |
| `POST /api/uploads` · `PUT /api/uploads/{id}/{n}` · `POST /api/uploads/{id}/complete` | Subir grabación por partes |
| `POST /api/live/{sid}/start` · `PUT /api/live/{sid}/chunk/{n}` · `POST /api/live/{sid}/finish` · `GET /api/live/{sid}/status` | Grabación en vivo y continuación |
| `GET /api/meetings/{id}/transcript` · `PUT ...` | Transcripción y edición |
| `POST /api/meetings/{id}/ask` (streaming) | Preguntas sobre la reunión |
| `GET /api/meetings/{id}/export.{pdf,docx,md,srt}?parts=acta\|transcripcion\|completo` | Exportar |
| `GET/POST /api/meetings/{id}/shares` · `DELETE /api/shares/{tok}` · `GET /s/{tok}` | Enlaces públicos |
| `GET /api/health` | Estado de la API, del LLM, de la cola y del SMTP |
