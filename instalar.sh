#!/usr/bin/env bash
# Nuvem Cobaia · instalador para Debian 13 (e Ubuntu 24.04+)
# Uso (dentro da pasta do repositório):  sudo ./instalar.sh
set -euo pipefail

APP=/opt/nuvem-cobaia
DADOS=${NUVEM_DADOS:-/var/lib/nuvem-cobaia}
PORTA=${NUVEM_PORTA:-8064}
USUARIO=nuvem
ORIGEM="$(cd "$(dirname "$0")" && pwd)"

verde() { printf "\033[1;32m%s\033[0m\n" "$*"; }
passo() { printf "\n\033[1;37m▸ %s\033[0m\n" "$*"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "Rode com sudo:  sudo ./instalar.sh"; exit 1
fi
case "$(uname -m)" in
  x86_64|aarch64) ;;
  *) echo "Este notebook é $(uname -m). A Nuvem Cobaia precisa de processador 64 bits (x86_64 ou ARM64)."; exit 1 ;;
esac

passo "1/6 · Instalando o que o sistema precisa (Python, ffmpeg)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip ffmpeg qrencode avahi-daemon rsync curl >/dev/null

passo "2/6 · Criando o usuário do serviço e as pastas"
id "$USUARIO" >/dev/null 2>&1 || useradd --system --home "$DADOS" --shell /usr/sbin/nologin "$USUARIO"
mkdir -p "$APP" "$DADOS"
rsync -a --delete --exclude ".git" --exclude ".venv" --exclude "__pycache__" "$ORIGEM"/ "$APP"/
chown -R root:root "$APP"
chown -R "$USUARIO":"$USUARIO" "$DADOS"
chmod 750 "$DADOS"

passo "3/6 · Instalando as bibliotecas (pode levar alguns minutos na primeira vez)"
python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

passo "4/6 · Preparando o compactador (compila o núcleo .cobaia uma vez)"
cd "$APP" && sudo -u "$USUARIO" env NUMBA_CACHE_DIR="$DADOS/.numba" PYTHONPATH="$APP" "$APP/.venv/bin/python" -c "
import numpy as np
from cobaia import nucleo
P = np.zeros((2, 2, 64), np.int32); P[0, 0, 0] = 5; P[1, 1, 1] = -3
Q = np.ones(64, np.int64)
s = nucleo.codificar_planos([(P, Q, 0, 0, 2)], nucleo.contagens_iniciais(), 1000)
v = nucleo.decodificar_planos(s, [((2, 2), Q, 0, 0, 2)], nucleo.contagens_iniciais())
assert (v[0] == P).all()
print('núcleo pronto')
"

passo "5/6 · Criando o serviço (liga sozinho quando o notebook ligar)"
cat > /etc/systemd/system/nuvem-cobaia.service <<EOF
[Unit]
Description=Nuvem Cobaia (fotos e vídeos no seu notebook)
After=network-online.target
Wants=network-online.target

[Service]
User=$USUARIO
Group=$USUARIO
WorkingDirectory=$APP
Environment=NUVEM_DADOS=$DADOS
Environment=NUVEM_PORTA=$PORTA
Environment=NUMBA_CACHE_DIR=$DADOS/.numba
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP/.venv/bin/uvicorn servidor.app:app --host 0.0.0.0 --port $PORTA --workers 1 --timeout-keep-alive 30
Restart=always
RestartSec=3
Nice=5

[Install]
WantedBy=multi-user.target
EOF

cat > /usr/local/bin/nuvem-cobaia <<EOF
#!/usr/bin/env bash
# Ferramentas da Nuvem Cobaia: importar, exportar, senha, endereco
cd "$APP" && exec env NUVEM_DADOS="$DADOS" NUVEM_PORTA="$PORTA" NUMBA_CACHE_DIR="$DADOS/.numba" NUVEM_SEM_FILA=1 \
  "$APP/.venv/bin/python" -m servidor.ferramentas "\$@"
EOF
cat > /usr/local/bin/cobaia <<EOF
#!/usr/bin/env bash
# Compactador .cobaia na linha de comando: compactar, extrair, info, testar
exec env NUMBA_CACHE_DIR="\${HOME}/.cache/cobaia-numba" PYTHONPATH="$APP" "$APP/.venv/bin/python" -m cobaia "\$@"
EOF
chmod +x /usr/local/bin/nuvem-cobaia /usr/local/bin/cobaia

systemctl daemon-reload
systemctl enable --now nuvem-cobaia >/dev/null
systemctl restart nuvem-cobaia

passo "6/6 · Conferindo"
for i in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORTA/api/estado" >/dev/null 2>&1; then break; fi
  sleep 1
done
IP=$(hostname -I | awk '{print $1}')
URL="http://$IP:$PORTA"
echo
verde "✓ Nuvem Cobaia instalada e rodando."
echo
echo "  Abra no celular (mesmo Wi-Fi):  $URL"
echo "  ou:                             http://$(hostname).local:$PORTA"
echo
qrencode -t ansiutf8 "$URL" 2>/dev/null || true
echo
echo "  Fotos e vídeos ficam em: $DADOS"
echo "  Comandos: nuvem-cobaia endereco | importar PASTA --usuario NOME | exportar DESTINO --usuario NOME | senha NOME"
echo "            cobaia testar PASTA   (mostra quanto o .cobaia economiza nos seus arquivos)"
