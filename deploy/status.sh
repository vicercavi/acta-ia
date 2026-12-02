#!/usr/bin/env bash
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "--- server.log"; tail -${1:-8} $R/server.log
echo "--- reuniones"
for f in $R/data/meetings/*/meta.json; do
  python3 -c "import json,sys;m=json.load(open(sys.argv[1]));print(m['id'],'|',m.get('status'),'|',round(m.get('progress') or 0,3),'|',m.get('stage'),'|',m.get('duration'),'|',m.get('title'),'|',m.get('error') or '')" "$f"
done
echo "--- gpu"; nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader
[ -f $R/public_url.txt ] && echo "URL $(cat $R/public_url.txt)"
