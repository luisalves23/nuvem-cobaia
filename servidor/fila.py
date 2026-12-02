"""Fila de trabalho: compacta cada arquivo recebido, confere bit a bit e gera a miniatura."""
import hashlib
import os
import shutil
import threading
import time
import traceback

from cobaia import formato, maximo

from . import midia


class Fila:
    def __init__(self, banco, dados):
        self.b = banco
        self.dados = dados
        self.ev = threading.Event()
        for st in ("compactando",):
            self.b.x("UPDATE arquivos SET status='na_fila', progresso=0 WHERE status=?", st)
        threading.Thread(target=self._loop, daemon=True, name="fila").start()

    def acorda(self):
        self.ev.set()

    def caminho(self, *p):
        return os.path.join(self.dados, *p)

    def _loop(self):
        while True:
            a = self.b.um("SELECT * FROM arquivos WHERE status='na_fila' AND duplicata_de IS NULL ORDER BY enviado LIMIT 1")
            if not a:
                self.ev.wait(30)
                self.ev.clear()
                continue
            try:
                self._processa(a)
            except Exception as e:  # o original continua na fila/recebidos; registra o erro
                traceback.print_exc()
                self.b.x("UPDATE arquivos SET status='erro', erro=? WHERE id=? OR duplicata_de=?", str(e)[:300], a["id"],
                         a["id"])

    def _progresso(self, ident, p):
        self.b.x("UPDATE arquivos SET progresso=? WHERE id=? OR duplicata_de=?", int(p), ident, ident)

    def _processa(self, a):
        ident = a["id"]
        entrada = self.caminho("recebidos", ident)
        self.b.x("UPDATE arquivos SET status='compactando', progresso=1 WHERE id=? OR duplicata_de=?", ident, ident)
        os.makedirs(self.caminho("objetos"), exist_ok=True)
        os.makedirs(self.caminho("miniaturas"), exist_ok=True)
        info = {}
        mini = None
        if a["tipo"] == "foto":
            dados = open(entrada, "rb").read()
            try:
                info = midia.info_foto(dados)
                mini = midia.miniatura_foto(dados)
            except Exception:
                pass
        elif a["tipo"] == "video":
            info = midia.info_video(entrada)
            mini = midia.miniatura_video(entrada)
        if mini:
            open(self.caminho("miniaturas", ident + ".webp"), "wb").write(mini)
        self._progresso(ident, 10)

        if a["modo"] == "maximo" and a["tipo"] in ("foto", "video"):
            feito = self._maximo(a, entrada)
            if feito:
                return self._fim(a, entrada, info, *feito)
        # modo fiel (ou o máximo não ficou menor): .cobaia para foto; vídeo/outros como estão
        if a["tipo"] == "foto":
            dados = open(entrada, "rb").read()
            corpo, r = formato.empacotar(dados)
            obj = ident + ".cobaia"
            with open(self.caminho("objetos", obj + ".tmp"), "wb") as f:
                f.write(corpo)
                f.flush()
                os.fsync(f.fileno())
            os.replace(self.caminho("objetos", obj + ".tmp"), self.caminho("objetos", obj))
            return self._fim(a, entrada, info, obj, len(corpo), r["nome_metodo"], True, None,
                             hashlib.sha256(corpo).hexdigest(), modo="fiel")
        obj = ident + ".orig"
        shutil.move(entrada, self.caminho("objetos", obj))
        tam = os.path.getsize(self.caminho("objetos", obj))
        metodo = "guardado como está (vídeo já vem comprimido no limite)" if a["tipo"] == "video" else "guardado como está"
        return self._fim(a, None, info, obj, tam, metodo, True, None, a["sha256"], modo="fiel")

    def _maximo(self, a, entrada):
        ident = a["id"]
        if a["tipo"] == "foto":
            dados = open(entrada, "rb").read()
            out, inf = maximo.foto(dados)
            if out is None:
                return None
            obj = ident + "." + inf["formato"]
            open(self.caminho("objetos", obj), "wb").write(out)
            return (obj, len(out),
                    f"{inf['formato'].upper()} qualidade {inf['qualidade']} · {int(inf['escala'] * 100)}% da resolução",
                    False, inf["formato"], hashlib.sha256(out).hexdigest())
        obj = ident + ".mp4"
        inf = maximo.video(entrada, self.caminho("objetos", obj), lambda p: self._progresso(ident, 10 + p * 0.88))
        if not inf:
            return None
        cam = self.caminho("objetos", obj)
        h = hashlib.sha256()
        with open(cam, "rb") as f:
            for bloco in iter(lambda: f.read(1 << 20), b""):
                h.update(bloco)
        return (obj, os.path.getsize(cam), f"{inf['codec'].upper()} · CRF {inf['crf']}", False, "mp4", h.hexdigest())

    def _fim(self, a, entrada, info, obj, guardado, metodo, conferido, ext, sha_g, modo=None):
        data = info.get("data") or a["data"]
        self.b.x("""UPDATE arquivos SET status='pronto', progresso=100, objeto=?, guardado=?, metodo=?, conferido=?,
                    ext_guardado=?, sha_guardado=?, largura=?, altura=?, duracao=?, data=?, modo=COALESCE(?, modo)
                    WHERE id=?""", obj, guardado, metodo, int(conferido), ext, sha_g, info.get("largura"),
                 info.get("altura"), info.get("duracao"), data, modo if a["modo"] == "maximo" and modo else None,
                 a["id"])
        if entrada and os.path.exists(entrada):
            os.remove(entrada)
        # duplicatas que chegaram enquanto este arquivo estava na fila apontam para o mesmo objeto
        self.b.x("""UPDATE arquivos SET status='pronto', progresso=100, objeto=?, ext_guardado=?, sha_guardado=?,
                    largura=?, altura=?, duracao=?, modo=(SELECT modo FROM arquivos WHERE id=?)
                    WHERE duplicata_de=?""", obj, ext, sha_g, info.get("largura"), info.get("altura"),
                 info.get("duracao"), a["id"], a["id"])
        mini = self.caminho("miniaturas", a["id"] + ".webp")
        if os.path.exists(mini):
            for d in self.b.q("SELECT id FROM arquivos WHERE duplicata_de=?", a["id"]):
                shutil.copy(mini, self.caminho("miniaturas", d["id"] + ".webp"))
