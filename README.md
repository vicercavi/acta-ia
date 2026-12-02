# Acta IA — Asistente de reuniones con modelos open-weights

Graba o sube reuniones, las transcribe, redacta un acta ejecutiva y responde preguntas citando el minuto exacto, con reproducción del audio.
Todo corre en tu propio servidor con GPU: **ningún audio ni texto se envía a servicios externos de IA**.

| Componente | Modelo / tecnología |
|---|---|
| Transcripción | **Whisper large-v3** (faster-whisper / CTranslate2, fp16, VAD, inferencia por lotes) |
| Resumen y preguntas | **Qwen3-30B-A3B-Instruct-2507** (Q4_K_M) servido con **Ollama** |
| API | FastAPI + uvicorn (`app/`) |
| Frontend | SPA en JavaScript sin dependencias, responsiva y con soporte sin conexión (`app/static/`) |
| Exportación | PDF (reportlab) y Word (python-docx) |

**➡ Instalación y despliegue: [docs/IMPLEMENTACION.md](docs/IMPLEMENTACION.md)**

```bash
git clone https://github.com/<usuario>/acta-ia.git && cd acta-ia
bash deploy/install.sh && bash deploy/run.sh     # http://localhost:8077  (usuario: admin)
```

## Funciones

1. **Grabar en vivo (local-first)**
   - El navegador captura PCM a 16 kHz y lo guarda en el dispositivo (IndexedDB) en bloques de 10 s.
   - Con conexión, los bloques se envían y se transcriben en vivo (~15 s de retraso). Sin conexión se sigue grabando y lo pendiente se envía al volver internet.
   - **Continuar grabación**: si se cierra la página, se cae el celular o detuviste la grabación, puedes seguir grabando en la misma reunión; el acta se regenera con todo.
   - Modo «Sala» (sin supresión de ruido ni cancelación de eco) y remuestreo con filtro anti-aliasing para captar voces lejanas sin pitidos.
2. **Subir grabación**: m4a, mp3, wav, ogg, webm, mp4…, subida por partes sin límite de tamaño, con contexto o vocabulario opcional.
3. **Acta ejecutiva breve** (se lee en 1–2 minutos): TL;DR, resumen, participantes, decisiones, plan de acción (responsable, plazo, prioridad), agenda con minutos, datos clave, riesgos, pendientes, citas y próximos pasos. Cada elemento tiene su marca de tiempo clicable.
4. **Transcripción editable**: búsqueda, seguimiento del audio frase a frase, edición en línea y regeneración del resumen.
5. **Pregúntale a la reunión**: chat en streaming que cita `[mm:ss]`; cada cita reproduce ese momento.
6. **Exportar**: acta, transcripción o ambas en **PDF** y **Word**, además de Markdown y SRT.
7. **Usuarios y publicación**: cuentas con contraseña (cada usuario ve sus reuniones), enlaces públicos con token, vencimiento y revocación, y envío por correo (SMTP opcional).

## Cómo se genera el acta

La transcripción se divide en bloques de ~15 min. Por cada bloque, el LLM extrae notas estructuradas (JSON con esquema); una pasada final las fusiona en el acta. Luego, un posprocesado determinista deduplica, verifica que las citas existan textualmente en la transcripción, completa la agenda y compacta el texto.

## Estructura

```
app/
  main.py      API (auth, reuniones, subida, vivo, exportación, enlaces)
  asr.py       Whisper + mejora de audio (ffmpeg)
  live.py      grabación en vivo: chunks, transcripción incremental, ensamblado, continuación
  llm.py       resumen map-reduce y preguntas (Ollama)
  jobs.py      cola de trabajos en GPU
  export.py    PDF y Word
  auth.py      usuarios, sesiones, enlaces públicos
  mailer.py    correo SMTP
  store.py     almacenamiento en archivos (data/)
  static/      interfaz web (SPA, grabador, service worker)
deploy/        install.sh, run.sh, tunnel.sh, status.sh, acta-ia.service, scripts de prueba
docs/          guía de implementación
```
