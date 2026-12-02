"""
Servidor FastAPI de mentira (mock) para testar a interface da Nuvem Cobaia.
Implementa todo o contrato de docs/API.md e serve a pasta web/.

Uso:
    python testes/mock_api.py
    python testes/mock_api.py --port 8000
    python testes/mock_api.py --novo       # inicia sem conta (tela de boas-vindas)
    python testes/mock_api.py --vazio      # inicia com conta, mas galeria vazia
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import math
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from PIL import Image, ImageDraw, ImageFilter
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT_DIR / "web"

DEFAULT_CHUNK_SIZE = int(os.environ.get("MOCK_BLOCO", str(4 * 1024 * 1024)))
DISK_TOTAL = 64_000_000_000  # 64 GB
DISK_BASE_USED = 24_000_000_000  # SO + sistema


# ---------------------------------------------------------------------------
# Modelos de entrada
# ---------------------------------------------------------------------------

class Credenciais(BaseModel):
    nome: str
    senha: str


class NovoUsuario(BaseModel):
    nome: str
    senha: str
    admin: bool = False


class NovoEnvio(BaseModel):
    nome: str
    tamanho: int
    modo: str
    modificado: int | None = None


# ---------------------------------------------------------------------------
# Geração de mídia bonita em memória (Pillow + ffmpeg opcional para MP4)
# ---------------------------------------------------------------------------

PALETAS = [
    ((24, 52, 92), (242, 133, 94), (255, 212, 152), "por_do_sol"),
    ((18, 78, 86), (62, 168, 162), (218, 245, 240), "praia"),
    ((22, 42, 34), (72, 128, 78), (206, 228, 174), "serra"),
    ((34, 24, 58), (118, 68, 156), (252, 174, 148), "crepusculo"),
    ((52, 38, 30), (168, 114, 78), (244, 226, 200), "cafe"),
    ((16, 28, 48), (48, 88, 144), (176, 214, 250), "noite"),
    ((66, 26, 40), (196, 86, 108), (255, 208, 198), "flores"),
    ((32, 54, 46), (112, 166, 132), (235, 242, 218), "parque"),
    ((46, 56, 72), (124, 142, 166), (226, 234, 242), "cidade"),
    ((82, 46, 20), (214, 140, 56), (255, 232, 164), "outono"),
]


def gerar_foto_sintetica(seed: int, largura: int = 1200, altura: int = 900) -> Image.Image:
    """Cria uma imagem fotográfica suave e esteticamente agradável para a galeria."""
    c1, c2, c3, estilo = PALETAS[seed % len(PALETAS)]

    # Gradiente vertical rápido (faixa 1×altura esticada em C pelo Pillow)
    faixa = Image.new("RGB", (1, altura))
    fpx = faixa.load()
    for y in range(altura):
        t = y / max(1, altura - 1)
        if t < 0.55:
            u = t / 0.55
            r = int(c1[0] + (c2[0] - c1[0]) * u)
            g = int(c1[1] + (c2[1] - c1[1]) * u)
            b = int(c1[2] + (c2[2] - c1[2]) * u)
        else:
            u = (t - 0.55) / 0.45
            r = int(c2[0] + (c3[0] - c2[0]) * u)
            g = int(c2[1] + (c3[1] - c2[1]) * u)
            b = int(c2[2] + (c3[2] - c2[2]) * u)
        fpx[0, y] = (r, g, b)
    img = faixa.resize((largura, altura), Image.Resampling.BILINEAR)

    draw = ImageDraw.Draw(img, "RGBA")

    # Sol / lua / foco luminoso
    cx = int(largura * (0.25 + ((seed * 37) % 50) / 100.0))
    cy = int(altura * (0.28 + ((seed * 19) % 24) / 100.0))
    raio = int(min(largura, altura) * (0.11 + (seed % 4) * 0.02))
    draw.ellipse((cx - raio * 2, cy - raio * 2, cx + raio * 2, cy + raio * 2), fill=(*c3, 60))
    draw.ellipse((cx - raio, cy - raio, cx + raio, cy + raio), fill=(255, 250, 240, 210))

    # Camadas suaves de montanhas / horizonte
    for camada in range(3):
        base_y = int(altura * (0.58 + camada * 0.12))
        amp = int(altura * (0.09 - camada * 0.02))
        freq = (camada + 1.5) * 0.0045
        fase = seed * 1.3 + camada * 2.1
        pontos = [(0, altura)]
        for x in range(0, largura + 24, 24):
            y = base_y + int(math.sin(x * freq + fase) * amp + math.cos(x * freq * 0.6 + fase) * amp * 0.5)
            pontos.append((x, y))
        pontos.append((largura, altura))
        fator = 0.55 - camada * 0.16
        cor = (
            max(8, int(c1[0] * fator)),
            max(8, int(c1[1] * fator)),
            max(12, int(c1[2] * fator)),
            235,
        )
        draw.polygon(pontos, fill=cor)

    # Reflexos/nuvens sutis no céu
    if estilo in ("praia", "por_do_sol", "serra", "parque"):
        for i in range(3):
            nx = int(largura * ((0.15 + i * 0.32 + (seed % 3) * 0.06) % 0.85))
            ny = int(altura * (0.16 + (i % 2) * 0.09))
            nw = int(largura * 0.22)
            nh = int(altura * 0.055)
            draw.rounded_rectangle((nx, ny, nx + nw, ny + nh), radius=nh // 2, fill=(255, 255, 255, 42))

    return img.filter(ImageFilter.GaussianBlur(radius=0.6))


def imagem_para_bytes(img: Image.Image, fmt: str = "WEBP", qualidade: int = 82) -> bytes:
    buf = io.BytesIO()
    if fmt.upper() == "JPEG":
        img.convert("RGB").save(buf, format="JPEG", quality=qualidade, optimize=True)
    else:
        img.convert("RGB").save(buf, format="WEBP", quality=qualidade)
    return buf.getvalue()


def gerar_miniatura_bytes(img: Image.Image, tamanho: int = 400) -> bytes:
    copia = img.copy()
    w, h = copia.size
    lado = min(w, h)
    left = (w - lado) // 2
    top = (h - lado) // 2
    copia = copia.crop((left, top, left + lado, top + lado)).resize((tamanho, tamanho), Image.Resampling.LANCZOS)
    return imagem_para_bytes(copia, "WEBP", 80)


def gerar_mp4_real(duracao_s: int = 3) -> bytes:
    """Gera um pequeno MP4 H.264 reproduzível via ffmpeg se disponível; senão retorna bytes MP4 mínimos."""
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
            caminho = tmp.name
        cmd = [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=640x360:rate=24:duration={duracao_s}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            caminho,
        ]
        res = subprocess.run(cmd, capture_output=True, timeout=12)
        if res.returncode == 0 and os.path.exists(caminho):
            data = Path(caminho).read_bytes()
            os.unlink(caminho)
            if len(data) > 512:
                return data
        if os.path.exists(caminho):
            os.unlink(caminho)
    except Exception:
        pass
    # Fallback pequeno (não reproduzível em alguns navegadores, testa o fallback!)
    return b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + os.urandom(2048)


# ---------------------------------------------------------------------------
# Estado em memória do Mock
# ---------------------------------------------------------------------------

class EstadoMock:
    def __init__(self, modo_novo: bool = False, modo_vazio: bool = False):
        self.usuarios: dict[str, dict[str, Any]] = {}
        self.sessoes: dict[str, str] = {}  # token -> nome
        self.arquivos: dict[str, dict[str, Any]] = {}  # id -> metadados (inclui "_dono")
        self.blobs: dict[str, dict[str, bytes]] = {}  # id -> {"original", "ver", "miniatura", "compacto"}
        self.envios: dict[str, dict[str, Any]] = {}  # envio_id -> estado do upload
        self.video_mp4_cache: bytes | None = None

        if not modo_novo:
            self._popular_padrao(modo_vazio=modo_vazio)

    def _get_video_mp4(self) -> bytes:
        if self.video_mp4_cache is None:
            self.video_mp4_cache = gerar_mp4_real(3)
        return self.video_mp4_cache

    def _popular_padrao(self, modo_vazio: bool = False) -> None:
        self.usuarios["luis"] = {"nome": "luis", "senha": "1234", "admin": True}
        self.usuarios["ana"] = {"nome": "ana", "senha": "1234", "admin": False}

        if modo_vazio:
            return

        # Fotos e vídeos distribuídos em Dezembro, Novembro e Outubro de 2026
        itens_demo = [
            # Dezembro de 2026
            ("IMG_4821.jpg", "foto", "fiel", 4_280_512, 21.8, 4032, 3024, None, 1796227200000, True),
            ("IMG_4819.jpg", "foto", "maximo", 3_920_100, 96.8, 4032, 3024, None, 1796202000000, False),
            ("VID_20261201_1840.mp4", "video", "fiel", 48_400_000, 18.4, 1920, 1080, 14.5, 1796150400000, True),
            ("IMG_4805.jpg", "foto", "fiel", 5_112_340, 22.9, 4032, 3024, None, 1796121600000, True),
            ("IMG_4799.jpg", "foto", "maximo", 4_650_000, 97.1, 3024, 4032, None, 1796090000000, False),
            # Novembro de 2026
            ("IMG_4710.jpg", "foto", "fiel", 3_550_388, 21.6, 4032, 3024, None, 1795800000000, True),
            ("VID_praia_h265.mp4", "video", "maximo", 92_500_000, 86.2, 3840, 2160, 28.0, 1795500000000, False),
            ("IMG_4692.jpg", "foto", "maximo", 4_120_000, 96.4, 4032, 3024, None, 1795200000000, False),
            ("IMG_4680.jpg", "foto", "fiel", 3_890_200, 23.1, 4032, 3024, None, 1794900000000, True),
            ("IMG_4655.jpg", "foto", "fiel", 4_420_900, 20.4, 3024, 4032, None, 1794600000000, True),
            ("IMG_4621.jpg", "foto", "maximo", 5_210_000, 97.3, 4032, 3024, None, 1794200000000, False),
            ("VID_familia.mp4", "video", "fiel", 64_200_000, 19.2, 1920, 1080, 72.4, 1793800000000, True),
            # Outubro de 2026
            ("IMG_4510.jpg", "foto", "maximo", 4_800_000, 96.9, 4032, 3024, None, 1793000000000, False),
            ("IMG_4498.jpg", "foto", "fiel", 3_740_000, 22.1, 4032, 3024, None, 1792400000000, True),
            ("IMG_4460.jpg", "foto", "fiel", 4_190_000, 21.3, 3024, 4032, None, 1791800000000, True),
            ("IMG_4412.jpg", "foto", "maximo", 6_150_000, 97.4, 4032, 3024, None, 1791100000000, False),
            ("IMG_4389.jpg", "foto", "fiel", 3_620_000, 22.7, 4032, 3024, None, 1790500000000, True),
            ("IMG_4350.jpg", "foto", "maximo", 4_940_000, 96.5, 4032, 3024, None, 1790000000000, False),
        ]

        mp4_real = self._get_video_mp4()

        for idx, (nome, tipo, modo, orig_bytes, econ, w, h, duracao, ts, conferido) in enumerate(itens_demo):
            arq_id = f"demo{idx + 1:03d}"
            img = gerar_foto_sintetica(idx + 2, 960 if w >= h else 720, 720 if w >= h else 960)
            thumb = gerar_miniatura_bytes(img, 400)
            ver_img = imagem_para_bytes(img, "WEBP", 85)

            if tipo == "foto":
                original_blob = imagem_para_bytes(img, "JPEG", 92)
                compacto_blob = imagem_para_bytes(img, "WEBP", 55)
                ver_blob = ver_img
            else:
                if "h265" in nome:
                    # Simula vídeo H.265 que navegadores desktop sem codec não tocam -> ativa fallback!
                    original_blob = b"\x00\x00\x00\x1cftypmp42\x00\x00\x00\x00hvc1mp42" + bytes([idx % 255]) * 4096
                    compacto_blob = original_blob
                    ver_blob = original_blob
                else:
                    original_blob = mp4_real
                    compacto_blob = mp4_real
                    ver_blob = mp4_real

            # Para que a verificação SHA-256 no navegador (modo fiel) dê "✓ Idêntico ao original",
            # o sha256 gravado corresponde exatamente aos bytes que /baixar entrega!
            sha_ref = hashlib.sha256(original_blob if modo == "fiel" else compacto_blob).hexdigest()
            guardado = int(round(orig_bytes * (1.0 - econ / 100.0)))

            if tipo == "foto":
                metodo = "JPEG por coeficientes (.cobaia)" if modo == "fiel" else "AVIF otimizado (qualidade 70)"
            else:
                metodo = "Contêiner sem perdas (.cobaia)" if modo == "fiel" else "H.265 / HEVC (CRF 28)"

            self.arquivos[arq_id] = {
                "id": arq_id,
                "nome": nome,
                "tipo": tipo,
                "modo": modo,
                "status": "pronto",
                "progresso": 100,
                "erro": None,
                "original": orig_bytes,
                "guardado": guardado,
                "economia": round((1.0 - guardado / orig_bytes) * 100.0, 1),
                "metodo": metodo,
                "conferido": conferido,
                "sha256": sha_ref,
                "duplicata_de": None,
                "largura": w,
                "altura": h,
                "duracao": duracao,
                "data": ts,
                "enviado": ts + 15000,
                "_dono": "luis",
            }
            self.blobs[arq_id] = {
                "original": original_blob,
                "compacto": compacto_blob,
                "ver": ver_blob,
                "miniatura": thumb,
            }

    def serializar_arquivo(self, arq: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in arq.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------
# Criação da aplicação FastAPI
# ---------------------------------------------------------------------------

def criar_app(modo_novo: bool = False, modo_vazio: bool = False) -> FastAPI:
    app = FastAPI(title="Nuvem Cobaia (Mock API)")
    estado = EstadoMock(modo_novo=modo_novo, modo_vazio=modo_vazio)

    def erro(status: int, mensagem: str) -> HTTPException:
        return HTTPException(status_code=status, detail=mensagem)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException):
        msg = exc.detail if isinstance(exc.detail, str) else "Ocorreu um erro inesperado."
        return JSONResponse(status_code=exc.status_code, content={"erro": msg})

    def usuario_atual(request: Request) -> dict[str, Any] | None:
        token = request.cookies.get("sessao")
        if not token:
            return None
        nome = estado.sessoes.get(token)
        if not nome or nome not in estado.usuarios:
            return None
        return estado.usuarios[nome]

    def exigir_login(request: Request) -> dict[str, Any]:
        u = usuario_atual(request)
        if not u:
            raise erro(401, "Sua sessão expirou. Entre novamente.")
        return u

    def exigir_admin(request: Request) -> dict[str, Any]:
        u = exigir_login(request)
        if not u["admin"]:
            raise erro(403, "Apenas o administrador pode fazer isso.")
        return u

    def criar_sessao(response: Response, nome: str) -> None:
        token = secrets.token_urlsafe(24)
        estado.sessoes[token] = nome
        response.set_cookie(
            key="sessao",
            value=token,
            httponly=True,
            samesite="lax",
            path="/",
            max_age=60 * 60 * 24 * 30,
        )

    # ---------------- Conta ----------------

    @app.get("/api/estado")
    async def get_estado(request: Request):
        u = usuario_atual(request)
        return {
            "configurado": len(estado.usuarios) > 0,
            "usuario": {"nome": u["nome"], "admin": u["admin"]} if u else None,
        }

    @app.post("/api/conta")
    async def post_conta(body: Credenciais, response: Response):
        if len(estado.usuarios) > 0:
            raise erro(403, "A nuvem já foi configurada. Entre com sua conta.")
        nome = body.nome.strip()
        senha = body.senha
        if len(nome) < 2:
            raise erro(400, "Escolha um nome com pelo menos 2 caracteres.")
        if len(senha) < 4:
            raise erro(400, "A senha precisa ter pelo menos 4 caracteres.")
        estado.usuarios[nome] = {"nome": nome, "senha": senha, "admin": True}
        criar_sessao(response, nome)
        return {"nome": nome, "admin": True}

    @app.post("/api/entrar")
    async def post_entrar(body: Credenciais, response: Response):
        nome = body.nome.strip()
        u = estado.usuarios.get(nome)
        if not u or u["senha"] != body.senha:
            raise erro(401, "Nome ou senha incorretos.")
        criar_sessao(response, nome)
        return {"nome": u["nome"], "admin": u["admin"]}

    @app.post("/api/sair")
    async def post_sair(request: Request, response: Response):
        token = request.cookies.get("sessao")
        if token and token in estado.sessoes:
            del estado.sessoes[token]
        response.delete_cookie("sessao", path="/")
        return {}

    @app.get("/api/usuarios")
    async def get_usuarios(request: Request):
        exigir_admin(request)
        lista = []
        for u in estado.usuarios.values():
            arqs = [a for a in estado.arquivos.values() if a["_dono"] == u["nome"]]
            lista.append(
                {
                    "nome": u["nome"],
                    "admin": u["admin"],
                    "arquivos": len(arqs),
                    "guardado": sum(a["guardado"] for a in arqs if a["status"] == "pronto"),
                }
            )
        return lista

    @app.post("/api/usuarios")
    async def post_usuarios(body: NovoUsuario, request: Request):
        exigir_admin(request)
        nome = body.nome.strip()
        if len(nome) < 2:
            raise erro(400, "Informe um nome com pelo menos 2 caracteres.")
        if len(body.senha) < 4:
            raise erro(400, "A senha precisa ter pelo menos 4 caracteres.")
        if nome in estado.usuarios:
            raise erro(409, f"Já existe uma pessoa chamada \"{nome}\".")
        estado.usuarios[nome] = {"nome": nome, "senha": body.senha, "admin": bool(body.admin)}
        return {"nome": nome, "admin": bool(body.admin), "arquivos": 0, "guardado": 0}

    @app.delete("/api/usuarios/{nome}")
    async def delete_usuario(nome: str, request: Request):
        admin = exigir_admin(request)
        if nome == admin["nome"]:
            raise erro(400, "Você não pode apagar a própria conta.")
        if nome not in estado.usuarios:
            raise erro(404, "Usuário não encontrado.")
        del estado.usuarios[nome]
        # Remove arquivos e sessões desse usuário
        for aid in [k for k, v in estado.arquivos.items() if v["_dono"] == nome]:
            del estado.arquivos[aid]
            estado.blobs.pop(aid, None)
        for tok in [k for k, v in estado.sessoes.items() if v == nome]:
            del estado.sessoes[tok]
        return {}

    # ---------------- Envios em blocos ----------------

    @app.post("/api/envios")
    async def post_envios(body: NovoEnvio, request: Request):
        u = exigir_login(request)
        if body.modo not in ("fiel", "maximo"):
            raise erro(400, "Modo de compactação inválido.")
        if body.tamanho < 0:
            raise erro(400, "Tamanho de arquivo inválido.")
        envio_id = secrets.token_hex(8)
        estado.envios[envio_id] = {
            "id": envio_id,
            "dono": u["nome"],
            "nome": body.nome or "arquivo",
            "tamanho": body.tamanho,
            "modo": body.modo,
            "modificado": body.modificado or int(time.time() * 1000),
            "buffer": bytearray(),
        }
        return {"id": envio_id, "recebido": 0, "bloco": DEFAULT_CHUNK_SIZE}

    @app.get("/api/envios/{envio_id}")
    async def get_envio(envio_id: str, request: Request):
        u = exigir_login(request)
        env = estado.envios.get(envio_id)
        if not env or env["dono"] != u["nome"]:
            raise erro(404, "Envio não encontrado.")
        return {"recebido": len(env["buffer"])}

    @app.put("/api/envios/{envio_id}")
    async def put_envio_bloco(envio_id: str, request: Request, offset: int = Query(...)):
        u = exigir_login(request)
        env = estado.envios.get(envio_id)
        if not env or env["dono"] != u["nome"]:
            raise erro(404, "Envio não encontrado.")
        recebido = len(env["buffer"])
        if offset != recebido:
            return JSONResponse(status_code=409, content={"recebido": recebido})
        dados = await request.body()
        env["buffer"].extend(dados)
        return {"recebido": len(env["buffer"])}

    async def processar_em_segundo_plano(arq_id: str, raw_bytes: bytes) -> None:
        arq = estado.arquivos.get(arq_id)
        if not arq:
            return
        try:
            await asyncio.sleep(0.8)
            if arq_id not in estado.arquivos:
                return
            arq["status"] = "compactando"
            arq["progresso"] = 25
            await asyncio.sleep(0.7)
            if arq_id not in estado.arquivos:
                return
            arq["progresso"] = 62
            await asyncio.sleep(0.7)
            if arq_id not in estado.arquivos:
                return
            arq["progresso"] = 92

            tipo = arq["tipo"]
            modo = arq["modo"]
            largura, altura, duracao = 1280, 960, None
            thumb_bytes: bytes | None = None
            ver_bytes: bytes = raw_bytes
            compacto_bytes: bytes = raw_bytes

            if tipo == "foto":
                try:
                    img = Image.open(io.BytesIO(raw_bytes))
                    img.load()
                    largura, altura = img.size
                    thumb_bytes = gerar_miniatura_bytes(img, 400)
                    ver_img = img.copy()
                    ver_img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                    ver_bytes = imagem_para_bytes(ver_img, "WEBP", 85)
                    compacto_bytes = imagem_para_bytes(ver_img, "WEBP", 55)
                except Exception:
                    img = gerar_foto_sintetica(abs(hash(arq_id)) % 10, 960, 720)
                    thumb_bytes = gerar_miniatura_bytes(img, 400)
                    ver_bytes = imagem_para_bytes(img, "WEBP", 85)
                    compacto_bytes = imagem_para_bytes(img, "WEBP", 55)
            else:
                duracao = 12.5
                img = gerar_foto_sintetica(abs(hash(arq_id)) % 10, 960, 540)
                thumb_bytes = gerar_miniatura_bytes(img, 400)

            orig = max(1, len(raw_bytes))
            if modo == "fiel":
                fator = 0.784 if tipo == "foto" else 0.82
                metodo = "JPEG por coeficientes (.cobaia)" if tipo == "foto" else "Contêiner sem perdas (.cobaia)"
                sha_final = hashlib.sha256(raw_bytes).hexdigest()
                conferido = True
            else:
                fator = 0.032 if tipo == "foto" else 0.145
                metodo = "AVIF otimizado (qualidade 70)" if tipo == "foto" else "H.265 / HEVC (CRF 28)"
                sha_final = hashlib.sha256(compacto_bytes).hexdigest()
                conferido = False

            guardado = max(1, int(round(orig * fator)))
            economia = round((1.0 - guardado / orig) * 100.0, 1)

            estado.blobs[arq_id] = {
                "original": raw_bytes,
                "compacto": compacto_bytes,
                "ver": ver_bytes,
                "miniatura": thumb_bytes,
            }

            await asyncio.sleep(0.4)
            if arq_id not in estado.arquivos:
                return
            arq.update(
                {
                    "status": "pronto",
                    "progresso": 100,
                    "guardado": guardado,
                    "economia": economia,
                    "metodo": metodo,
                    "conferido": conferido,
                    "sha256": sha_final,
                    "largura": largura,
                    "altura": altura,
                    "duracao": duracao,
                }
            )
        except Exception as exc:
            if arq_id in estado.arquivos:
                arq["status"] = "erro"
                arq["erro"] = f"Falha ao compactar: {exc}"

    @app.post("/api/envios/{envio_id}/concluir")
    async def post_envio_concluir(envio_id: str, request: Request):
        u = exigir_login(request)
        env = estado.envios.pop(envio_id, None)
        if not env or env["dono"] != u["nome"]:
            raise erro(404, "Envio não encontrado.")

        raw = bytes(env["buffer"])
        sha_orig = hashlib.sha256(raw).hexdigest()
        nome = env["nome"]
        ext = Path(nome).suffix.lower()
        if ext in (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"):
            tipo = "video"
        elif ext in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".avif", ".gif", ".bmp"):
            tipo = "foto"
        else:
            tipo = "foto"

        # Checar duplicata do mesmo usuário e modo
        for existente in estado.arquivos.values():
            if (
                existente["_dono"] == u["nome"]
                and existente["status"] == "pronto"
                and existente["modo"] == env["modo"]
                and existente["sha256"] == sha_orig
            ):
                dup = estado.serializar_arquivo(existente)
                dup["duplicata_de"] = existente["id"]
                return dup

        arq_id = secrets.token_hex(6)
        agora = int(time.time() * 1000)
        arq = {
            "id": arq_id,
            "nome": nome,
            "tipo": tipo,
            "modo": env["modo"],
            "status": "na_fila",
            "progresso": 0,
            "erro": None,
            "original": len(raw),
            "guardado": 0,
            "economia": 0.0,
            "metodo": "Aguardando compactação…",
            "conferido": False,
            "sha256": sha_orig,
            "duplicata_de": None,
            "largura": None,
            "altura": None,
            "duracao": None,
            "data": env["modificado"] or agora,
            "enviado": agora,
            "_dono": u["nome"],
        }
        estado.arquivos[arq_id] = arq
        asyncio.create_task(processar_em_segundo_plano(arq_id, raw))
        return estado.serializar_arquivo(arq)

    # ---------------- Arquivos ----------------

    @app.get("/api/arquivos")
    async def get_arquivos(
        request: Request,
        tipo: str | None = Query(None),
        depois: str | None = Query(None),
        limite: int = Query(200, ge=1, le=500),
    ):
        u = exigir_login(request)
        itens = [a for a in estado.arquivos.values() if a["_dono"] == u["nome"]]
        if tipo in ("foto", "video", "outro"):
            itens = [a for a in itens if a["tipo"] == tipo]

        # Mais recentes primeiro por data (e enviado como desempate)
        itens.sort(key=lambda a: (a["data"], a["enviado"], a["id"]), reverse=True)

        if depois:
            idx = next((i for i, a in enumerate(itens) if a["id"] == depois), -1)
            if idx >= 0:
                itens = itens[idx + 1 :]

        pagina = itens[:limite]
        mais = len(itens) > limite
        return {"arquivos": [estado.serializar_arquivo(a) for a in pagina], "mais": mais}

    @app.get("/api/arquivos/{arq_id}")
    async def get_arquivo(arq_id: str, request: Request):
        u = exigir_login(request)
        arq = estado.arquivos.get(arq_id)
        if not arq or arq["_dono"] != u["nome"]:
            raise erro(404, "Arquivo não encontrado.")
        return estado.serializar_arquivo(arq)

    @app.get("/api/arquivos/{arq_id}/miniatura")
    async def get_miniatura(arq_id: str, request: Request):
        u = exigir_login(request)
        arq = estado.arquivos.get(arq_id)
        if not arq or arq["_dono"] != u["nome"]:
            raise erro(404, "Arquivo não encontrado.")
        blob = estado.blobs.get(arq_id, {}).get("miniatura")
        if not blob:
            raise erro(404, "Miniatura ainda não está pronta.")
        return Response(
            content=blob,
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @app.get("/api/arquivos/{arq_id}/ver")
    async def get_ver(arq_id: str, request: Request):
        u = exigir_login(request)
        arq = estado.arquivos.get(arq_id)
        if not arq or arq["_dono"] != u["nome"]:
            raise erro(404, "Arquivo não encontrado.")
        data = estado.blobs.get(arq_id, {}).get("ver")
        if not data:
            raise erro(404, "Visualização ainda não disponível.")

        if arq["tipo"] == "video":
            total = len(data)
            range_hdr = request.headers.get("range")
            if range_hdr and range_hdr.startswith("bytes="):
                spec = range_hdr.replace("bytes=", "").split(",")[0]
                inicio_s, _, fim_s = spec.partition("-")
                inicio = int(inicio_s) if inicio_s else 0
                fim = int(fim_s) if fim_s else total - 1
                fim = min(fim, total - 1)
                if inicio > fim or inicio >= total:
                    return Response(status_code=416, headers={"Content-Range": f"bytes */{total}"})
                trecho = data[inicio : fim + 1]
                return Response(
                    content=trecho,
                    status_code=206,
                    media_type="video/mp4",
                    headers={
                        "Content-Range": f"bytes {inicio}-{fim}/{total}",
                        "Accept-Ranges": "bytes",
                        "Content-Length": str(len(trecho)),
                    },
                )
            return Response(
                content=data,
                media_type="video/mp4",
                headers={"Accept-Ranges": "bytes", "Content-Length": str(total)},
            )

        return Response(
            content=data,
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @app.get("/api/arquivos/{arq_id}/baixar")
    async def get_baixar(arq_id: str, request: Request):
        u = exigir_login(request)
        arq = estado.arquivos.get(arq_id)
        if not arq or arq["_dono"] != u["nome"]:
            raise erro(404, "Arquivo não encontrado.")
        blobs = estado.blobs.get(arq_id)
        if not blobs:
            raise erro(404, "Arquivo ainda em processamento.")

        if arq["modo"] == "fiel":
            data = blobs["original"]
            nome_dl = arq["nome"]
        else:
            data = blobs["compacto"]
            stem = Path(arq["nome"]).stem
            nome_dl = f"{stem}.avif" if arq["tipo"] == "foto" else f"{stem}.mp4"

        sha = hashlib.sha256(data).hexdigest()
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/octet-stream",
            headers={
                "X-SHA256": sha,
                "Content-Disposition": f'attachment; filename="{nome_dl}"',
                "Content-Length": str(len(data)),
                "Access-Control-Expose-Headers": "X-SHA256, Content-Disposition",
            },
        )

    @app.delete("/api/arquivos/{arq_id}")
    async def delete_arquivo(arq_id: str, request: Request):
        u = exigir_login(request)
        arq = estado.arquivos.get(arq_id)
        if not arq or arq["_dono"] != u["nome"]:
            raise erro(404, "Arquivo não encontrado.")
        del estado.arquivos[arq_id]
        estado.blobs.pop(arq_id, None)
        return {}

    # ---------------- Resumo ----------------

    @app.get("/api/resumo")
    async def get_resumo(request: Request):
        u = exigir_login(request)
        meus = [a for a in estado.arquivos.values() if a["_dono"] == u["nome"]]
        prontos = [a for a in meus if a["status"] == "pronto"]
        fila = sum(1 for a in meus if a["status"] in ("na_fila", "compactando"))

        original_total = sum(a["original"] for a in prontos)
        guardado_total = sum(a["guardado"] for a in prontos)
        economia_pct = round((1.0 - guardado_total / original_total) * 100.0, 1) if original_total > 0 else 0.0

        fiel = [a for a in prontos if a["modo"] == "fiel"]
        maximo = [a for a in prontos if a["modo"] == "maximo"]

        guardado_global = sum(a["guardado"] for a in estado.arquivos.values() if a["status"] == "pronto")
        disco_livre = max(0, DISK_TOTAL - DISK_BASE_USED - guardado_global)

        return {
            "arquivos": len(meus),
            "fotos": sum(1 for a in meus if a["tipo"] == "foto"),
            "videos": sum(1 for a in meus if a["tipo"] == "video"),
            "original": original_total,
            "guardado": guardado_total,
            "economia": economia_pct,
            "por_modo": {
                "fiel": {
                    "original": sum(a["original"] for a in fiel),
                    "guardado": sum(a["guardado"] for a in fiel),
                },
                "maximo": {
                    "original": sum(a["original"] for a in maximo),
                    "guardado": sum(a["guardado"] for a in maximo),
                },
            },
            "fila": fila,
            "disco": {"total": DISK_TOTAL, "livre": disco_livre},
            "notebook": {"nome": "nuvem-cobaia", "ip": "192.168.0.10"},
        }

    # ---------------- Arquivos estáticos (web/) ----------------

    MIME_EXTRA = {
        ".webmanifest": "application/manifest+json; charset=utf-8",
        ".svg": "image/svg+xml",
        ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".png": "image/png",
    }

    @app.get("/")
    async def servir_raiz():
        return FileResponse(WEB_DIR / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/{caminho:path}")
    async def servir_estatico(caminho: str):
        if caminho.startswith("api/"):
            raise erro(404, "Endpoint não encontrado.")
        alvo = (WEB_DIR / caminho).resolve()
        if not str(alvo).startswith(str(WEB_DIR.resolve())) or not alvo.is_file():
            raise erro(404, "Arquivo não encontrado.")
        media = MIME_EXTRA.get(alvo.suffix.lower())
        headers = {"Cache-Control": "no-cache"}
        if alvo.name == "sw.js":
            headers["Service-Worker-Allowed"] = "/"
        return FileResponse(alvo, media_type=media, headers=headers)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor mock da Nuvem Cobaia")
    parser.add_argument("--host", default="127.0.0.1", help="Endereço de escuta (padrão: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Porta HTTP (padrão: 8000)")
    parser.add_argument("--novo", action="store_true", help="Inicia sem contas (tela de boas-vindas)")
    parser.add_argument("--vazio", action="store_true", help="Inicia com conta admin (luis/1234), galeria vazia")
    args = parser.parse_args()

    app = criar_app(modo_novo=args.novo, modo_vazio=args.vazio)
    print(f"Nuvem Cobaia (mock) rodando em http://{args.host}:{args.port}")
    if not args.novo:
        print("Contas demo: luis / 1234 (admin, com fotos) | ana / 1234 (galeria vazia)")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
