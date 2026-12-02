"""Simula un navegador grabando en vivo: envía chunks PCM de 10 s (fuera de orden y con un reintento)."""
import os
import subprocess
import sys
import time

import httpx

B = "http://localhost:8077"
env = dict(l.strip().split("=", 1) for l in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")) if "=" in l)
c = httpx.Client(base_url=B, timeout=60)
c.post("/api/login", json={"password": env["APP_PASSWORD"]}).raise_for_status()

src = sys.argv[1]
secs = int(sys.argv[2]) if len(sys.argv) > 2 else 90
pcm = subprocess.run([os.environ.get("FFMPEG", "ffmpeg"), "-loglevel", "error", "-ss", "120", "-t", str(secs), "-i", src,
                      "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
sid = f"live-test-{int(time.time())}"
print(c.post(f"/api/live/{sid}/start", json={"title": "Prueba en vivo"}).json()["status"])
CH = 16000 * 2 * 10
chunks = [pcm[i:i + CH] for i in range(0, len(pcm), CH)]
order = list(range(len(chunks)))
order[2], order[3] = order[3], order[2]  # llegan desordenados
for k, i in enumerate(order):
    if i == 5:
        continue  # simulamos chunk perdido (sin conexión)
    c.put(f"/api/live/{sid}/chunk/{i}", content=chunks[i]).raise_for_status()
    time.sleep(1.5)
    if k % 3 == 2:
        tr = c.get(f"/api/meetings/{sid}/transcript").json()
        print(f"t={k*10}s committed={len(tr.get('segments', []))} tail={[s['text'][:40] for s in tr.get('tail', [])]}")
r = c.post(f"/api/live/{sid}/finish", json={"last_seq": len(chunks) - 1}).json()
print("finish (falta el 5):", r)
c.put(f"/api/live/{sid}/chunk/5", content=chunks[5]).raise_for_status()
print("finish:", c.post(f"/api/live/{sid}/finish", json={"last_seq": len(chunks) - 1}).json())
for _ in range(60):
    m = c.get(f"/api/meetings/{sid}").json()
    if m["status"] in ("waiting_llm", "ready", "error"):
        break
    time.sleep(2)
print("estado final:", m["status"], m.get("audio"), round(m.get("duration") or 0, 1), m.get("error"))
tr = c.get(f"/api/meetings/{sid}/transcript").json()
for s in tr["segments"][:8]:
    print(f"  [{s['start']:.1f}] {s['text']}")
print("SID", sid)
