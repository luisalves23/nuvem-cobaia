"""Modo "Máximo": o menor arquivo com perda de até ~30% (VMAF ≈ 70), com parâmetros medidos na bancada.

Fotos -> AVIF (abre no iPhone com iOS 16+, Android e computador).
Vídeos -> H.265/HEVC em MP4 (toca no iPhone e na maioria dos Android). O AV1 comprime mais, mas não
toca em iPhone sem decodificador de hardware; por isso o padrão é H.265.
Nunca devolve um arquivo maior que o original: nesse caso guarda o original.
"""
import io
import os
import shutil
import subprocess
import tempfile

from PIL import Image, ImageOps, features

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

# (megapixels mínimos, escala, qualidade AVIF) -> medidos para VMAF ~70 no banco de testes
TABELA_FOTO = [(6.0, 0.5, 32), (2.0, 0.75, 20), (0.0, 0.75, 14)]
CRF_HEVC = {"alto": 34, "baixo": 36}     # calibração H.265: VMAF 70 em CRF 37–39; usamos um pouco mais de qualidade
PRESET_HEVC = "fast"


def foto(dados):
    """Devolve (bytes AVIF, info) ou (None, motivo)."""
    im = Image.open(io.BytesIO(dados))
    im = ImageOps.exif_transpose(im)
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
    W, H = im.size
    mp = W * H / 1e6
    escala, q = next((e, q) for m, e, q in TABELA_FOTO if mp >= m)
    if escala != 1.0:
        im = im.resize((max(16, round(W * escala)), max(16, round(H * escala))), Image.LANCZOS)
    buf = io.BytesIO()
    if features.check("avif"):
        im.save(buf, format="AVIF", quality=q, speed=6, subsampling="4:2:0")
        fmt = "avif"
    else:  # Pillow sem AVIF: WebP com qualidade equivalente (um pouco maior)
        im.save(buf, format="WEBP", quality=min(90, q + 25), method=6)
        fmt = "webp"
    out = buf.getvalue()
    if len(out) >= len(dados):
        return None, "a versão compacta não ficou menor"
    return out, {"formato": fmt, "escala": escala, "qualidade": q, "largura": im.size[0], "altura": im.size[1]}


def tem_encoder(nome):
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30)
        return nome in r.stdout
    except Exception:
        return False


def video(caminho, saida, progresso=None):
    """Recodifica em H.265 (ou H.264 se não houver x265). Devolve info ou None se não ficou menor."""
    enc = "libx265" if tem_encoder("libx265") else "libx264"
    lado = menor_lado(caminho) or 1080
    crf = CRF_HEVC["alto" if lado >= 1000 else "baixo"] if enc == "libx265" else 28
    tmp = saida + ".tmp.mp4"
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", caminho, "-map", "0:v:0", "-map", "0:a:0?",
           "-c:v", enc, "-preset", PRESET_HEVC, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if enc == "libx265":
        cmd += ["-tag:v", "hvc1", "-x265-params", "log-level=error"]
    cmd += ["-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", tmp]
    dur = duracao(caminho) or 0
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    for linha in p.stdout:
        if progresso and linha.startswith("out_time_ms=") and dur:
            try:
                progresso(min(99, int(int(linha.split("=")[1]) / 1e6 / dur * 100)))
            except ValueError:
                pass
    p.wait()
    if p.returncode != 0 or not os.path.exists(tmp):
        return None
    if os.path.getsize(tmp) >= os.path.getsize(caminho):
        os.remove(tmp)
        return None
    shutil.move(tmp, saida)
    return {"formato": "mp4", "codec": "h265" if enc == "libx265" else "h264", "crf": crf}


def menor_lado(caminho):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", caminho], capture_output=True, text=True, timeout=60)
        w, h = [int(x) for x in r.stdout.strip().split(",")[:2]]
        return min(w, h)
    except Exception:
        return None


def duracao(caminho):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", caminho],
                           capture_output=True, text=True, timeout=60)
        return float(r.stdout.strip())
    except Exception:
        return None
