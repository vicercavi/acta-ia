#!/usr/bin/env bash
# URL pública temporal (Cloudflare quick tunnel, HTTPS)
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pkill -f "cloudflared tunnel" 2>/dev/null; sleep 1
CF=${CLOUDFLARED:-$(command -v cloudflared || echo $HOME/.local/bin/cloudflared)}
setsid "$CF" tunnel --no-autoupdate --url http://localhost:${PORT:-8077} >$R/tunnel.log 2>&1 < /dev/null &
U=""
for i in $(seq 1 40); do
  sleep 1
  U=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' $R/tunnel.log | head -1)
  [ -n "$U" ] && break
done
echo "URL=$U"; echo "$U" > $R/public_url.txt
