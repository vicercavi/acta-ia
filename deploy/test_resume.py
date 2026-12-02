"""Prueba 'continuar grabación': graba, finaliza, sigue grabando en la misma reunión y vuelve a finalizar.
Incluye el caso de bloques que llegan mientras se procesa la parte anterior."""
import glob
import os
import subprocess
import sys
import time

import httpx

B = "http://localhost:8077"
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
env = dict(l.strip().split("=", 1) for l in open(f"{R}/.env") if "=" in l)
c = httpx.Client(base_url=B, timeout=60)
c.post("/api/login", json={"username": "admin", "password": env["APP_PASSWORD"]}).raise_for_status()

src = sorted(glob.glob(f"{R}/data/meetings/m-*/audio.*"))[0]
pcm = subprocess.run([os.environ.get("FFMPEG", "ffmpeg"), "-loglevel", "error", "-ss", "300", "-t", "80", "-i", src,
                      "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
CH = 16000 * 2 * 10
chunks = [pcm[i:i + CH] for i in range(0, len(pcm), CH)]  # 8 bloques
sid = f"live-resume-{int(time.time())}"


def meta():
    return c.get(f"/api/meetings/{sid}").json()


def wait(states=("ready", "error", "waiting_llm"), t=600):
    t0 = time.time()
    while time.time() - t0 < t:
        m = meta()
        if m["status"] in states:
            return m
        time.sleep(3)
    return meta()


def put(i):
    return c.put(f"/api/live/{sid}/chunk/{i}", content=chunks[i]).json()


def show(tag):
    m = meta()
    tr = c.get(f"/api/meetings/{sid}/transcript").json()
    sg = tr.get("segments", [])
    print(f"[{tag}] status={m['status']} dur={m.get('duration'):.1f} parts={m.get('parts')} "
          f"assembled_seq={m.get('assembled_seq')} segs={len(sg)} ultimo={sg[-1]['end'] if sg else None:.1f}"
          if sg else f"[{tag}] status={m['status']} dur={m.get('duration')} segs=0")


c.post(f"/api/live/{sid}/start", json={"title": "Prueba continuar"}).raise_for_status()
for i in range(3):
    put(i)
print("finish 1:", c.post(f"/api/live/{sid}/finish", json={"last_seq": 2}).json())
wait(); show("parte 1 lista")

# --- continuar después de detener
for i in range(3, 5):
    print("chunk", i, put(i))
time.sleep(1)
print("status tras reabrir:", meta()["status"], "| stage:", meta().get("stage"))
time.sleep(12); show("transcribiendo en vivo parte 2")
print("finish 2:", c.post(f"/api/live/{sid}/finish", json={"last_seq": 4}).json())

# --- bloques que llegan mientras se procesa la parte 2
time.sleep(1)
print("chunk 5 durante proceso:", put(5))
print("finish 3 durante proceso:", c.post(f"/api/live/{sid}/finish", json={"last_seq": 5}).json())
wait(); show("parte 2 lista")
print("finish 3 reintento:", c.post(f"/api/live/{sid}/finish", json={"last_seq": 5}).json())
time.sleep(2); wait(); show("parte 3 lista")

# --- finish duplicado no reprocesa
print("finish duplicado:", c.post(f"/api/live/{sid}/finish", json={"last_seq": 5}).json(), "->", meta()["status"])
st = c.get(f"/api/live/{sid}/status").json()
print("status endpoint: next_seq", st["next_seq"], "seconds", round(st["seconds"], 1))
if "--keep" not in sys.argv:
    print("borrar:", c.delete(f"/api/meetings/{sid}").status_code)
