"""Nuvem Cobaia: servidor web (API + interface) que roda no notebook."""
import hashlib
import os
import shutil
import socket
import uuid
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from cobaia import formato

from . import midia
from .banco import Banco, agora, confere_senha, hash_senha, novo_token
from .fila import Fila

DADOS = os.path.abspath(os.environ.get("NUVEM_DADOS", os.path.join(os.path.expanduser("~"), "nuvem-cobaia-dados")))
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
BLOCO = 4 * 1024 * 1024
CACHE_TELA_MAX = 1024 * 1024 * 1024
for p in ("recebidos", "envios", "objetos", "miniaturas", "cache"):
    os.makedirs(os.path.join(DADOS, p), exist_ok=True)

banco = Banco(os.path.join(DADOS, "nuvem.db"))
fila = None if os.environ.get("NUVEM_SEM_FILA") else Fila(banco, DADOS)   # ferramentas de terminal não rodam a fila
app = FastAPI(title="Nuvem Cobaia", docs_url=None, redoc_url=None)


def C(*p):
    return os.path.join(DADOS, *p)


def erro(cod, msg):
    raise HTTPException(cod, msg)


@app.exception_handler(HTTPException)
async def _erro(_, e):
    return JSONResponse({"erro": e.detail}, status_code=e.status_code)


def usuario(req: Request, admin=False):
    tok = req.cookies.get("sessao")
    s = banco.um("SELECT u.* FROM sessoes s JOIN usuarios u ON u.id=s.usuario WHERE s.token=?", tok) if tok else None
    if not s:
        erro(401, "Entre na sua conta.")
    if admin and not s["admin"]:
        erro(403, "Só quem administra a nuvem pode fazer isso.")
    return s


def _sessao(resp, uid):
    tok = novo_token()
    banco.x("INSERT INTO sessoes VALUES (?,?,?)", tok, uid, agora())
    resp.set_cookie("sessao", tok, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 365)


def _arquivo(a):
    eco = round(100 * (1 - a["guardado"] / a["original"]), 1) if a.get("guardado") is not None and a["original"] else None
    return {k: a.get(k) for k in ("id", "nome", "tipo", "modo", "status", "progresso", "erro", "original", "guardado",
                                  "metodo", "duplicata_de", "largura", "altura", "duracao", "data", "enviado")} | {
        "economia": eco, "conferido": bool(a.get("conferido")),
        "sha256": a["sha256"] if a["modo"] == "fiel" else a.get("sha_guardado")}


# ------------------------------------------------------------------ conta
@app.get("/api/estado")
def estado(req: Request):
    conf = banco.um("SELECT COUNT(*) n FROM usuarios")["n"] > 0
    try:
        u = usuario(req)
        return {"configurado": conf, "usuario": {"nome": u["nome"], "admin": bool(u["admin"])}}
    except HTTPException:
        return {"configurado": conf, "usuario": None}


@app.post("/api/conta")
async def criar_conta(req: Request):
    j = await req.json()
    if banco.um("SELECT COUNT(*) n FROM usuarios")["n"]:
        erro(403, "A nuvem já tem dono. Peça para quem administra criar sua conta.")
    nome, senha = (j.get("nome") or "").strip(), j.get("senha") or ""
    if not nome or len(senha) < 4:
        erro(400, "Escolha um nome e uma senha com pelo menos 4 caracteres.")
    cur = banco.x("INSERT INTO usuarios (nome, senha, admin, criado) VALUES (?,?,1,?)", nome, hash_senha(senha), agora())
    resp = JSONResponse({"nome": nome, "admin": True})
    _sessao(resp, cur.lastrowid)
    return resp


@app.post("/api/entrar")
async def entrar(req: Request):
    j = await req.json()
    u = banco.um("SELECT * FROM usuarios WHERE nome=?", (j.get("nome") or "").strip())
    if not u or not confere_senha(j.get("senha") or "", u["senha"]):
        erro(401, "Nome ou senha não conferem.")
    resp = JSONResponse({"nome": u["nome"], "admin": bool(u["admin"])})
    _sessao(resp, u["id"])
    return resp


@app.post("/api/sair")
def sair(req: Request):
    banco.x("DELETE FROM sessoes WHERE token=?", req.cookies.get("sessao", ""))
    resp = JSONResponse({})
    resp.delete_cookie("sessao")
    return resp


@app.get("/api/usuarios")
def usuarios(req: Request):
    usuario(req, admin=True)
    return banco.q("""SELECT u.nome, u.admin, COUNT(a.id) arquivos, COALESCE(SUM(a.guardado),0) guardado
                      FROM usuarios u LEFT JOIN arquivos a ON a.usuario=u.id GROUP BY u.id ORDER BY u.nome""")


@app.post("/api/usuarios")
async def novo_usuario(req: Request):
    usuario(req, admin=True)
    j = await req.json()
    nome, senha = (j.get("nome") or "").strip(), j.get("senha") or ""
    if not nome or len(senha) < 4:
        erro(400, "Nome e senha (4+ caracteres) são obrigatórios.")
    if banco.um("SELECT 1 FROM usuarios WHERE nome=?", nome):
        erro(409, "Já existe uma pessoa com esse nome.")
    banco.x("INSERT INTO usuarios (nome, senha, admin, criado) VALUES (?,?,?,?)", nome, hash_senha(senha),
            int(bool(j.get("admin"))), agora())
    return {"nome": nome}


@app.delete("/api/usuarios/{nome}")
def apagar_usuario(nome: str, req: Request):
    eu = usuario(req, admin=True)
    if nome == eu["nome"]:
        erro(400, "Você não pode apagar a sua própria conta.")
    u = banco.um("SELECT * FROM usuarios WHERE nome=?", nome)
    if not u:
        erro(404, "Pessoa não encontrada.")
    for a in banco.q("SELECT id FROM arquivos WHERE usuario=?", u["id"]):
        _apagar(a["id"])
    banco.x("DELETE FROM sessoes WHERE usuario=?", u["id"])
    banco.x("DELETE FROM usuarios WHERE id=?", u["id"])
    return {}


# ------------------------------------------------------------------ envio em blocos
@app.post("/api/envios")
async def novo_envio(req: Request):
    u = usuario(req)
    j = await req.json()
    tam = int(j.get("tamanho") or 0)
    livre = shutil.disk_usage(DADOS).free
    if tam + 512 * 1024 * 1024 > livre:
        erro(507, "O notebook está sem espaço para esse arquivo.")
    ident = uuid.uuid4().hex
    modo = "maximo" if j.get("modo") == "maximo" else "fiel"
    banco.x("INSERT INTO envios VALUES (?,?,?,?,0,?,?,?)", ident, u["id"], os.path.basename(j.get("nome") or "arquivo"),
            tam, modo, j.get("modificado"), agora())
    open(C("envios", ident), "wb").close()
    return {"id": ident, "recebido": 0, "bloco": BLOCO}


def _envio(ident, u):
    e = banco.um("SELECT * FROM envios WHERE id=? AND usuario=?", ident, u["id"])
    if not e:
        erro(404, "Envio não encontrado.")
    return e


@app.get("/api/envios/{ident}")
def ver_envio(ident: str, req: Request):
    return {"recebido": _envio(ident, usuario(req))["recebido"]}


@app.put("/api/envios/{ident}")
async def bloco(ident: str, offset: int, req: Request):
    e = _envio(ident, usuario(req))
    if offset != e["recebido"]:
        return JSONResponse({"erro": "posição diferente", "recebido": e["recebido"]}, status_code=409)
    corpo = await req.body()
    if len(corpo) > BLOCO or e["recebido"] + len(corpo) > e["tamanho"]:
        erro(400, "Bloco maior que o esperado.")
    with open(C("envios", ident), "r+b") as f:
        f.seek(offset)
        f.write(corpo)
    banco.x("UPDATE envios SET recebido=? WHERE id=?", offset + len(corpo), ident)
    return {"recebido": offset + len(corpo)}


@app.post("/api/envios/{ident}/concluir")
def concluir(ident: str, req: Request):
    u = usuario(req)
    e = _envio(ident, u)
    cam = C("envios", ident)
    if e["recebido"] != e["tamanho"] or os.path.getsize(cam) != e["tamanho"]:
        erro(400, "O arquivo ainda não chegou inteiro.")
    h = hashlib.sha256()
    with open(cam, "rb") as f:
        cabeca = f.read(64)
        f.seek(0)
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    sha = h.hexdigest()
    tipo = midia.tipo_de(e["nome"], cabeca)
    banco.x("DELETE FROM envios WHERE id=?", ident)
    igual = banco.um("""SELECT * FROM arquivos WHERE usuario=? AND sha256=? AND modo=? AND status!='erro'
                        AND duplicata_de IS NULL""", u["id"], sha, e["modo"])
    if igual:   # duplicata: vira só um endereço para o arquivo que já existe
        os.remove(cam)
        banco.x("""INSERT INTO arquivos (id, usuario, nome, tipo, modo, status, progresso, original, guardado, metodo,
                   conferido, sha256, sha_guardado, objeto, ext_guardado, duplicata_de, largura, altura, duracao, data,
                   enviado) VALUES (?,?,?,?,?,?,?,?,0,?,1,?,?,?,?,?,?,?,?,?,?)""",
                ident, u["id"], e["nome"], tipo, e["modo"], igual["status"], igual["progresso"], e["tamanho"],
                "duplicata: guardado só o endereço", sha,
                igual["sha_guardado"], igual["objeto"], igual["ext_guardado"], igual["id"], igual["largura"],
                igual["altura"], igual["duracao"], igual["data"], agora() * 1000)
        mini = C("miniaturas", igual["id"] + ".webp")
        if os.path.exists(mini):
            shutil.copy(mini, C("miniaturas", ident + ".webp"))
    else:
        os.replace(cam, C("recebidos", ident))
        banco.x("""INSERT INTO arquivos (id, usuario, nome, tipo, modo, status, progresso, original, sha256, data, enviado)
                   VALUES (?,?,?,?,?,'na_fila',0,?,?,?,?)""", ident, u["id"], e["nome"], tipo, e["modo"], e["tamanho"],
                sha, e["modificado"] or agora() * 1000, agora() * 1000)
        if fila:
            fila.acorda()
    return _arquivo(banco.um("SELECT * FROM arquivos WHERE id=?", ident))


# ------------------------------------------------------------------ arquivos
def _meu(ident, u):
    a = banco.um("SELECT * FROM arquivos WHERE id=? AND usuario=?", ident, u["id"])
    if not a:
        erro(404, "Arquivo não encontrado.")
    return a


@app.get("/api/arquivos")
def listar(req: Request, tipo: str = "", depois: str = "", limite: int = 200):
    u = usuario(req)
    sql, args = "SELECT * FROM arquivos WHERE usuario=?", [u["id"]]
    if tipo in ("foto", "video"):
        sql += " AND tipo=?"
        args.append(tipo)
    if depois:
        ref = banco.um("SELECT data, id FROM arquivos WHERE id=? AND usuario=?", depois, u["id"])
        if ref:
            sql += " AND (data < ? OR (data = ? AND id < ?))"
            args += [ref["data"], ref["data"], ref["id"]]
    sql += " ORDER BY data DESC, id DESC LIMIT ?"
    args.append(min(max(limite, 1), 500) + 1)
    linhas = banco.q(sql, *args)
    return {"arquivos": [_arquivo(a) for a in linhas[:limite]], "mais": len(linhas) > limite}


@app.get("/api/arquivos/{ident}")
def detalhe(ident: str, req: Request):
    return _arquivo(_meu(ident, usuario(req)))


@app.get("/api/arquivos/{ident}/miniatura")
def miniatura(ident: str, req: Request):
    _meu(ident, usuario(req))
    cam = C("miniaturas", ident + ".webp")
    if not os.path.exists(cam):
        erro(404, "Miniatura ainda não está pronta.")
    return FileResponse(cam, media_type="image/webp", headers={"Cache-Control": "private, max-age=31536000"})


def _bytes_original(a):
    obj = C("objetos", a["objeto"])
    if a["objeto"].endswith(".cobaia"):
        return formato.desempacotar(open(obj, "rb").read())
    return open(obj, "rb").read()


def _limpa_cache():
    arqs = sorted((os.path.join(C("cache"), f) for f in os.listdir(C("cache"))), key=os.path.getatime)
    tot = sum(os.path.getsize(f) for f in arqs)
    while arqs and tot > CACHE_TELA_MAX:
        f = arqs.pop(0)
        tot -= os.path.getsize(f)
        os.remove(f)


@app.get("/api/arquivos/{ident}/ver")
def ver(ident: str, req: Request):
    a = _meu(ident, usuario(req))
    if a["status"] != "pronto":
        erro(409, "Ainda compactando. Já já fica pronto.")
    if a["tipo"] == "video":
        mt = "video/mp4" if a["objeto"].endswith(".mp4") else ("video/quicktime" if a["nome"].lower().endswith(".mov") else "video/mp4")
        return FileResponse(C("objetos", a["objeto"]), media_type=mt)
    if a["objeto"].endswith((".avif", ".webp")):
        return FileResponse(C("objetos", a["objeto"]), media_type="image/" + a["objeto"].rsplit(".", 1)[1])
    cache = C("cache", (a["duplicata_de"] or ident) + ".webp")
    if not os.path.exists(cache):
        open(cache + ".tmp", "wb").write(midia.tela_foto(_bytes_original(a)))
        os.replace(cache + ".tmp", cache)
        _limpa_cache()
    return FileResponse(cache, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/arquivos/{ident}/baixar")
def baixar(ident: str, req: Request):
    a = _meu(ident, usuario(req))
    if a["status"] != "pronto":
        erro(409, "Ainda compactando.")
    nome = a["nome"]
    if a["modo"] == "maximo" and a["ext_guardado"]:
        nome = os.path.splitext(nome)[0] + "." + a["ext_guardado"]
    cab = {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(nome),
           "X-SHA256": a["sha256"] if a["modo"] == "fiel" else (a["sha_guardado"] or ""),
           "Access-Control-Expose-Headers": "X-SHA256"}
    if a["objeto"].endswith(".cobaia"):
        return Response(_bytes_original(a), media_type="application/octet-stream", headers=cab)
    return FileResponse(C("objetos", a["objeto"]), media_type="application/octet-stream", headers=cab)


def _apagar(ident):
    a = banco.um("SELECT * FROM arquivos WHERE id=?", ident)
    if not a:
        return
    banco.x("DELETE FROM arquivos WHERE id=?", ident)
    if a["objeto"] and not banco.um("SELECT 1 FROM arquivos WHERE objeto=?", a["objeto"]):
        for p in (C("objetos", a["objeto"]), C("cache", ident + ".webp")):
            if os.path.exists(p):
                os.remove(p)
    for p in (C("miniaturas", ident + ".webp"), C("recebidos", ident)):
        if os.path.exists(p):
            os.remove(p)


@app.delete("/api/arquivos/{ident}")
def apagar(ident: str, req: Request):
    _meu(ident, usuario(req))
    _apagar(ident)
    return {}


# ------------------------------------------------------------------ resumo
def _ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


@app.get("/api/resumo")
def resumo(req: Request):
    u = usuario(req)
    t = banco.um("""SELECT COUNT(*) n, SUM(tipo='foto') fotos, SUM(tipo='video') videos,
                    COALESCE(SUM(CASE WHEN status='pronto' THEN original END),0) original,
                    COALESCE(SUM(CASE WHEN status='pronto' THEN guardado END),0) guardado,
                    SUM(status IN ('na_fila','compactando')) fila FROM arquivos WHERE usuario=?""", u["id"])
    pm = {}
    for m in ("fiel", "maximo"):
        r = banco.um("""SELECT COALESCE(SUM(original),0) o, COALESCE(SUM(guardado),0) g FROM arquivos
                        WHERE usuario=? AND modo=? AND status='pronto'""", u["id"], m)
        pm[m] = {"original": r["o"], "guardado": r["g"]}
    d = shutil.disk_usage(DADOS)
    eco = round(100 * (1 - t["guardado"] / t["original"]), 1) if t["original"] else 0.0
    return {"arquivos": t["n"], "fotos": t["fotos"] or 0, "videos": t["videos"] or 0, "original": t["original"],
            "guardado": t["guardado"], "economia": eco, "por_modo": pm, "fila": t["fila"] or 0,
            "disco": {"total": d.total, "livre": d.free}, "notebook": {"nome": socket.gethostname(), "ip": _ip()}}


app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
