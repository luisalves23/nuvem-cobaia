"""Ferramentas de linha de comando da nuvem (rodar no notebook).

  sudo nuvem-cobaia importar PASTA --usuario luis [--modo fiel|maximo]   pendrive/pasta -> nuvem
  sudo nuvem-cobaia exportar DESTINO --usuario luis                      nuvem -> pasta (originais idênticos)
  sudo nuvem-cobaia senha luis                                           troca a senha
  sudo nuvem-cobaia endereco                                             mostra o endereço para abrir no celular
"""
import argparse
import getpass
import hashlib
import os
import shutil
import sys
import time
import uuid

os.environ.setdefault("NUVEM_SEM_FILA", "1")

from cobaia import formato  # noqa: E402

from . import midia  # noqa: E402
from .app import DADOS, _ip, banco  # noqa: E402
from .banco import hash_senha  # noqa: E402


def _dono(caminho):
    """Rodando como root (sudo), os arquivos novos passam a ser do usuário do serviço."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            import pwd
            p = pwd.getpwnam(os.environ.get("NUVEM_USUARIO_SISTEMA", "nuvem"))
            os.chown(caminho, p.pw_uid, p.pw_gid)
        except (KeyError, ImportError):
            pass


def _usuario(nome):
    u = banco.um("SELECT * FROM usuarios WHERE nome=?", nome)
    if not u:
        sys.exit(f"Usuário '{nome}' não existe. Crie a conta pelo celular primeiro.")
    return u


def importar(a):
    u = _usuario(a.usuario)
    n = 0
    for raiz, _, nomes in os.walk(a.pasta):
        for nome in sorted(nomes):
            f = os.path.join(raiz, nome)
            tipo = midia.tipo_de(nome, open(f, "rb").read(64))
            if tipo == "outro" and not a.todos:
                continue
            ident = uuid.uuid4().hex
            h = hashlib.sha256()
            with open(f, "rb") as x:
                for b in iter(lambda: x.read(1 << 20), b""):
                    h.update(b)
            if banco.um("SELECT 1 FROM arquivos WHERE usuario=? AND sha256=? AND modo=?", u["id"], h.hexdigest(), a.modo):
                print(f"=  {nome}: já está na nuvem")
                continue
            shutil.copy2(f, os.path.join(DADOS, "recebidos", ident))
            _dono(os.path.join(DADOS, "recebidos", ident))
            banco.x("""INSERT INTO arquivos (id, usuario, nome, tipo, modo, status, progresso, original, sha256, data, enviado)
                       VALUES (?,?,?,?,?,'na_fila',0,?,?,?,?)""", ident, u["id"], nome, tipo, a.modo, os.path.getsize(f),
                    h.hexdigest(), os.path.getmtime(f) * 1000, time.time() * 1000)
            n += 1
            print(f"+  {nome}")
    print(f"{n} arquivos na fila. A nuvem compacta em segundo plano; acompanhe pelo celular.")


def exportar(a):
    u = _usuario(a.usuario)
    os.makedirs(a.destino, exist_ok=True)
    for r in banco.q("SELECT * FROM arquivos WHERE usuario=? AND status='pronto'", u["id"]):
        obj = os.path.join(DADOS, "objetos", r["objeto"])
        nome = r["nome"] if r["modo"] == "fiel" else os.path.splitext(r["nome"])[0] + "." + (r["ext_guardado"] or "bin")
        out = os.path.join(a.destino, nome)
        if os.path.exists(out):
            out = os.path.join(a.destino, f"{os.path.splitext(nome)[0]}-{r['id'][:6]}{os.path.splitext(nome)[1]}")
        if obj.endswith(".cobaia"):
            open(out, "wb").write(formato.desempacotar(open(obj, "rb").read()))
        else:
            shutil.copy2(obj, out)
        print(f"↓  {nome}")


def senha(a):
    u = _usuario(a.usuario)
    s1 = getpass.getpass("Nova senha: ")
    if s1 != getpass.getpass("Repita: ") or len(s1) < 4:
        sys.exit("As senhas não conferem (ou têm menos de 4 caracteres).")
    banco.x("UPDATE usuarios SET senha=? WHERE id=?", hash_senha(s1), u["id"])
    banco.x("DELETE FROM sessoes WHERE usuario=?", u["id"])
    print("Senha trocada.")


def endereco(_):
    porta = os.environ.get("NUVEM_PORTA", "8064")
    print(f"Abra no celular (mesmo Wi-Fi): http://{_ip()}:{porta}")


def main():
    ap = argparse.ArgumentParser(prog="nuvem-cobaia")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("importar")
    i.add_argument("pasta")
    i.add_argument("--usuario", required=True)
    i.add_argument("--modo", choices=["fiel", "maximo"], default="fiel")
    i.add_argument("--todos", action="store_true", help="importa também arquivos que não são foto/vídeo")
    e = sub.add_parser("exportar")
    e.add_argument("destino")
    e.add_argument("--usuario", required=True)
    s = sub.add_parser("senha")
    s.add_argument("usuario")
    sub.add_parser("endereco")
    a = ap.parse_args()
    {"importar": importar, "exportar": exportar, "senha": senha, "endereco": endereco}[a.cmd](a)


if __name__ == "__main__":
    main()
