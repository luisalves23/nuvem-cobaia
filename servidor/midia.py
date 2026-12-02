"""Miniaturas, imagem para a tela, data/tamanho das fotos e vídeos."""
import datetime as dt
import io
import json
import os
import subprocess

from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

EXT_FOTO = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".avif", ".gif", ".bmp", ".tif", ".tiff", ".dng"}
EXT_VIDEO = {".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".webm", ".avi"}


def tipo_de(nome, cabeca=b""):
    ext = os.path.splitext(nome.lower())[1]
    if ext in EXT_FOTO or cabeca[:2] == b"\xff\xd8" or cabeca[:8] == b"\x89PNG\r\n\x1a\n":
        return "foto"
    if ext in EXT_VIDEO or cabeca[4:8] in (b"ftyp", b"moov", b"mdat", b"wide"):
        return "video"
    return "outro"


def _webp(im, lado, q):
    im = ImageOps.exif_transpose(im)
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGB")
    im.thumbnail((lado, lado), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="WEBP", quality=q, method=4)
    return buf.getvalue(), im.size


def info_foto(dados):
    im = Image.open(io.BytesIO(dados))
    W, H = im.size
    data = None
    try:
        ex = im.getexif()
        bruto = ex.get_ifd(0x8769).get(36867) or ex.get(306)
        if bruto:
            data = dt.datetime.strptime(str(bruto)[:19], "%Y:%m:%d %H:%M:%S").timestamp() * 1000
        if ex.get(274) in (5, 6, 7, 8):
            W, H = H, W
    except Exception:
        pass
    return {"largura": W, "altura": H, "data": data}


def miniatura_foto(dados, lado=400):
    return _webp(Image.open(io.BytesIO(dados)), lado, 72)[0]


def tela_foto(dados, lado=2048):
    return _webp(Image.open(io.BytesIO(dados)), lado, 82)[0]


def info_video(caminho):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                            caminho], capture_output=True, text=True, timeout=60)
        j = json.loads(r.stdout or "{}")
    except Exception:
        return {}
    out = {}
    try:
        out["duracao"] = float(j.get("format", {}).get("duration") or 0) or None
    except ValueError:
        pass
    for s in j.get("streams", []):
        if s.get("codec_type") == "video":
            w, h = s.get("width"), s.get("height")
            rot = 0
            for sd in s.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rot = abs(int(sd["rotation"]))
            if rot in (90, 270):
                w, h = h, w
            out["largura"], out["altura"] = w, h
            break
    ct = (j.get("format", {}).get("tags", {}) or {}).get("creation_time")
    if ct:
        try:
            out["data"] = dt.datetime.fromisoformat(ct.replace("Z", "+00:00")).timestamp() * 1000
        except ValueError:
            pass
    return out


def miniatura_video(caminho, lado=400):
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", "0.5", "-i", caminho, "-frames:v", "1",
                            "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=120)
        if not r.stdout:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-i", caminho, "-frames:v", "1", "-f",
                                "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=120)
        return _webp(Image.open(io.BytesIO(r.stdout)), lado, 72)[0]
    except Exception:
        return None
