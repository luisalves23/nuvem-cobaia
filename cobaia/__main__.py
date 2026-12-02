"""Linha de comando do .cobaia.

  python -m cobaia compactar FOTOS...          cria FOTO.jpg.cobaia (100% fiel, confere bit a bit)
  python -m cobaia compactar --maximo FOTOS... cria a versão máxima (.avif / .mp4), perda de até ~30%
  python -m cobaia extrair ARQUIVO.cobaia...   devolve o original idêntico
  python -m cobaia info ARQUIVO.cobaia         mostra método, tamanhos e SHA-256
  python -m cobaia testar PASTA                compacta e extrai tudo da pasta em memória e mostra a tabela
"""
import argparse
import hashlib
import os
import sys
import time

from . import formato, maximo


def _arquivos(caminhos):
    for c in caminhos:
        if os.path.isdir(c):
            for raiz, _, nomes in os.walk(c):
                for n in sorted(nomes):
                    yield os.path.join(raiz, n)
        else:
            yield c


def _tam(n):
    return f"{n / 1e6:.2f} MB" if n >= 1e6 else f"{n / 1e3:.1f} KB"


def compactar(args):
    for f in _arquivos(args.caminhos):
        d = open(f, "rb").read()
        destino_dir = args.saida or os.path.dirname(os.path.abspath(f))
        os.makedirs(destino_dir, exist_ok=True)
        t = time.time()
        if args.maximo:
            if f.lower().endswith(tuple(maximo_ext_video())):
                out = os.path.join(destino_dir, os.path.splitext(os.path.basename(f))[0] + ".maximo.mp4")
                r = maximo.video(f, out)
                if not r:
                    print(f"=  {os.path.basename(f)}: a versão máxima não ficou menor; nada criado")
                    continue
                novo = os.path.getsize(out)
            else:
                dados, r = maximo.foto(d)
                if dados is None:
                    print(f"=  {os.path.basename(f)}: {r}")
                    continue
                out = os.path.join(destino_dir, os.path.splitext(os.path.basename(f))[0] + ".maximo.avif")
                open(out, "wb").write(dados)
                novo = len(dados)
        else:
            corpo, r = formato.empacotar(d)
            out = os.path.join(destino_dir, os.path.basename(f) + ".cobaia")
            open(out, "wb").write(corpo)
            novo = len(corpo)
        print(f"✓  {os.path.basename(f)}: {_tam(len(d))} → {_tam(novo)} (−{100 * (1 - novo / len(d)):.1f}%) "
              f"[{time.time() - t:.1f}s] → {out}")


def maximo_ext_video():
    return [".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".webm", ".avi"]


def extrair(args):
    for f in _arquivos(args.caminhos):
        if not f.endswith(".cobaia"):
            continue
        c = open(f, "rb").read()
        d = formato.desempacotar(c)
        destino_dir = args.saida or os.path.dirname(os.path.abspath(f))
        os.makedirs(destino_dir, exist_ok=True)
        out = os.path.join(destino_dir, os.path.basename(f)[:-len(".cobaia")])
        if os.path.exists(out) and not args.sobrescrever:
            out += ".restaurado"
        open(out, "wb").write(d)
        print(f"✓  {os.path.basename(out)}: {_tam(len(d))} · SHA-256 confere com o original → {out}")


def info(args):
    for f in args.caminhos:
        h = formato.ler_cabecalho(open(f, "rb").read(48))
        print(f"{os.path.basename(f)}: formato v{h['versao']} · {h['nome_metodo']} · original {_tam(h['original'])} "
              f"· guardado {_tam(os.path.getsize(f))} (−{100 * (1 - os.path.getsize(f) / h['original']):.1f}%)\n"
              f"  SHA-256 do original: {h['sha256']}")


def testar(args):
    tot = [0, 0]
    print(f"{'arquivo':40s} {'original':>10s} {'.cobaia':>10s} {'economia':>9s}  volta")
    for f in _arquivos(args.caminhos):
        d = open(f, "rb").read()
        c, r = formato.empacotar(d)
        ok = hashlib.sha256(formato.desempacotar(c)).digest() == hashlib.sha256(d).digest()
        tot[0] += len(d)
        tot[1] += len(c)
        print(f"{os.path.basename(f)[:40]:40s} {_tam(len(d)):>10s} {_tam(len(c)):>10s} {100 * (1 - len(c) / len(d)):8.1f}%"
              f"  {'idêntica' if ok else 'ERRO'}  ({r['nome_metodo']})")
    if tot[0]:
        print(f"{'TOTAL':40s} {_tam(tot[0]):>10s} {_tam(tot[1]):>10s} {100 * (1 - tot[1] / tot[0]):8.1f}%")


def main():
    ap = argparse.ArgumentParser(prog="cobaia", description="Formato .cobaia: fotos menores sem perder nenhum bit.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compactar")
    c.add_argument("caminhos", nargs="+")
    c.add_argument("--maximo", action="store_true", help="versão máxima (perda de até ~30%%)")
    c.add_argument("-o", "--saida")
    e = sub.add_parser("extrair")
    e.add_argument("caminhos", nargs="+")
    e.add_argument("-o", "--saida")
    e.add_argument("--sobrescrever", action="store_true")
    i = sub.add_parser("info")
    i.add_argument("caminhos", nargs="+")
    t = sub.add_parser("testar")
    t.add_argument("caminhos", nargs="+")
    a = ap.parse_args()
    {"compactar": compactar, "extrair": extrair, "info": info, "testar": testar}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
