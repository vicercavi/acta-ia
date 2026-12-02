#!/usr/bin/env bash
# Prueba de 'continuar grabación' contra la API local (requiere el servidor corriendo).
cd "$(dirname "${BASH_SOURCE[0]}")/.." && source venv/bin/activate && [ -f .env ] && set -a && source .env && set +a
python deploy/test_resume.py "$@" 2>&1 | tail -30
