#!/usr/bin/env bash
# Atualiza a Nuvem Cobaia mantendo fotos, vídeos e contas.  Uso: sudo ./atualizar.sh
set -euo pipefail
cd "$(dirname "$0")"
git pull --ff-only || true
exec ./instalar.sh
