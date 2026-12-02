"""Aplica la plantilla breve a las actas ya generadas (sin volver a llamar al LLM)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import llm, store  # noqa: E402

for m in store.list_meetings():
    s = store.get_summary(m["id"])
    if s and s.get("tldr"):
        store.save_summary(m["id"], llm.compact(s))
        print("compactada", m["id"])
