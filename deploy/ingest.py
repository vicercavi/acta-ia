"""Registra audios existentes como reuniones en cola (se procesan al arrancar el servidor)."""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import store  # noqa: E402

src, title = sys.argv[1], sys.argv[2]
ctx = sys.argv[3] if len(sys.argv) > 3 else ""
ext = os.path.splitext(src)[1].lower()
mid = store.new_id("m")
store.create(mid, title=title, source="upload", original_name=os.path.basename(src), context=ctx,
             auto_title=True, status="queued", stage="En cola", audio=f"audio{ext}", size=os.path.getsize(src))
shutil.copy(src, store.mdir(mid) / f"audio{ext}")
print(mid)
