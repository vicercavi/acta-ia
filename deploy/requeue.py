"""Vuelve a poner en cola las reuniones con error (se procesan al reiniciar el servidor)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import store  # noqa: E402

ALL = "all" in sys.argv
for m in store.list_meetings():
    if m.get("status") == "error" or (ALL and m.get("source") == "upload"):
        tr = store.get_transcript(m["id"]) or {}
        only_sum = bool(tr.get("segments")) and not tr.get("partial") and not ALL
        store.update_meta(m["id"], status="summarizing" if only_sum else "queued", error=None, stage="En cola")
        print("requeued", m["id"], "(solo resumen)" if only_sum else "(completo)")
