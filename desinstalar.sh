#!/usr/bin/env bash
# Remove o programa. Fotos e vídeos ficam em /var/lib/nuvem-cobaia, a não ser que você passe --apagar-dados.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Rode com sudo"; exit 1; }
systemctl disable --now nuvem-cobaia 2>/dev/null || true
rm -f /etc/systemd/system/nuvem-cobaia.service /usr/local/bin/nuvem-cobaia /usr/local/bin/cobaia
systemctl daemon-reload
rm -rf /opt/nuvem-cobaia
if [ "${1:-}" = "--apagar-dados" ]; then
  read -r -p "Apagar TODAS as fotos e vídeos guardados? Digite APAGAR: " c
  [ "$c" = "APAGAR" ] && rm -rf /var/lib/nuvem-cobaia && echo "Dados apagados."
fi
echo "Nuvem Cobaia removida."
