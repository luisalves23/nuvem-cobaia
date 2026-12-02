"""Teste de ponta a ponta do servidor: sobe a nuvem numa pasta temporária e faz o caminho do usuário.

Uso: python testes/teste_servidor.py <foto.jpg> [video.mp4]
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from http.cookiejar import CookieJar

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTA = 8065
cj = CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def req(metodo, caminho, corpo=None, json_=None):
    dados = json.dumps(json_).encode() if json_ is not None else corpo
    r = urllib.request.Request(f"http://127.0.0.1:{PORTA}{caminho}", data=dados, method=metodo,
                               headers={"Content-Type": "application/json"} if json_ is not None else {})
    with op.open(r, timeout=600) as resp:
        b = resp.read()
        return resp.status, dict(resp.headers), b


def enviar(caminho, modo):
    d = open(caminho, "rb").read()
    _, _, b = req("POST", "/api/envios", json_={"nome": os.path.basename(caminho), "tamanho": len(d), "modo": modo})
    e = json.loads(b)
    pos = 0
    while pos < len(d):
        _, _, b = req("PUT", f"/api/envios/{e['id']}?offset={pos}", corpo=d[pos:pos + e["bloco"]])
        pos = json.loads(b)["recebido"]
    _, _, b = req("POST", f"/api/envios/{e['id']}/concluir")
    return json.loads(b), d


def main():
    foto = sys.argv[1]
    video = sys.argv[2] if len(sys.argv) > 2 else None
    dados = tempfile.mkdtemp(prefix="nuvem-teste-", dir=os.path.join(RAIZ, ".."))
    env = dict(os.environ, NUVEM_DADOS=dados)
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "servidor.app:app", "--port", str(PORTA)], cwd=RAIZ,
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok = True
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", PORTA), 0.3).close()
                break
            except OSError:
                time.sleep(0.2)
        _, _, b = req("GET", "/api/estado")
        assert json.loads(b)["configurado"] is False
        req("POST", "/api/conta", json_={"nome": "luis", "senha": "teste123"})
        itens = []
        a, d = enviar(foto, "fiel")
        itens.append(("foto fiel", a["id"], d))
        a2, _ = enviar(foto, "fiel")
        itens.append(("duplicata", a2["id"], d))
        a3, d3 = enviar(foto, "maximo")
        itens.append(("foto máximo", a3["id"], d3))
        if video:
            a4, d4 = enviar(video, "maximo")
            itens.append(("vídeo máximo", a4["id"], d4))
            a5, d5 = enviar(video, "fiel")
            itens.append(("vídeo fiel", a5["id"], d5))
        t0 = time.time()
        while time.time() - t0 < 900:
            _, _, b = req("GET", "/api/resumo")
            if json.loads(b)["fila"] == 0:
                break
            time.sleep(1)
        for rot, ident, orig in itens:
            _, _, b = req("GET", f"/api/arquivos/{ident}")
            a = json.loads(b)
            st, cab, baixado = req("GET", f"/api/arquivos/{ident}/baixar")
            identico = hashlib.sha256(baixado).hexdigest() == hashlib.sha256(orig).hexdigest()
            st_m = req("GET", f"/api/arquivos/{ident}/miniatura")[0]
            st_v = req("GET", f"/api/arquivos/{ident}/ver")[0]
            print(f"{rot:13s} status={a['status']:8s} {a['original'] / 1e6:6.2f} MB -> {a['guardado'] / 1e6:6.2f} MB "
                  f"(−{a['economia']}%) {a['metodo'][:42]:42s} baixado={'IDÊNTICO' if identico else 'versão compacta'} "
                  f"miniatura={st_m} ver={st_v}")
            if a["modo"] == "fiel" and not identico:
                ok = False
        _, _, b = req("GET", "/api/resumo")
        print("resumo:", json.loads(b))
    finally:
        srv.terminate()
        srv.wait()
        shutil.rmtree(dados, ignore_errors=True)
    print("RESULTADO:", "tudo certo" if ok else "FALHOU")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
