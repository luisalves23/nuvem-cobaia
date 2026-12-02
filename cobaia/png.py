"""PNG: abrir o zlib de dentro, guardar os pixels com um compactador melhor e refazer o PNG idêntico.

Truque do "precomp": o PNG guarda os pixels comprimidos com deflate (zlib). Se a gente descobrir os
parâmetros exatos que o programa usou, dá para descomprimir, guardar os pixels de um jeito muito
melhor e, na volta, comprimir de novo com os mesmos parâmetros: sai o mesmo arquivo, byte a byte.
"""
import io
import lzma
import struct
import zlib

import numpy as np
import zstandard as zs
from PIL import Image

SIG = b"\x89PNG\r\n\x1a\n"


def _chunks(d):
    if d[:8] != SIG:
        raise ValueError("não é PNG")
    pos, out = 8, []
    while pos < len(d):
        n = struct.unpack(">I", d[pos:pos + 4])[0]
        tipo = d[pos + 4:pos + 8]
        out.append((tipo, d[pos + 8:pos + 8 + n], d[pos + 8 + n:pos + 12 + n]))
        pos += 12 + n
        if tipo == b"IEND":
            break
    return out, d[pos:]


def _tenta(raw, alvo, nivel, wbits, mem, estr):
    co = zlib.compressobj(nivel, zlib.DEFLATED, wbits, mem, estr)
    feito = 0
    for i in range(0, len(raw), 1 << 17):
        o = co.compress(raw[i:i + (1 << 17)])
        if o != alvo[feito:feito + len(o)]:
            return False
        feito += len(o)
    o = co.flush()
    return o == alvo[feito:]


def achar_parametros(raw, alvo):
    """Procura (nível, janela, memória, estratégia) que reproduzem o zlib original."""
    flevel = (alvo[1] >> 6) if len(alvo) > 1 else 2
    niveis = {0: [1, 0], 1: [2, 3, 4, 5], 2: [6], 3: [9, 7, 8]}.get(flevel, [6])
    niveis += [n for n in range(10) if n not in niveis]
    jan = 8 + (alvo[0] >> 4) if alvo else 15
    janelas = [jan] + [w for w in range(15, 8, -1) if w != jan]
    for nivel in niveis:
        for estr in (0, 1, 2, 3, 4):
            for mem in (8, 9, 7, 6, 5, 4, 3, 2, 1):
                for w in janelas:
                    try:
                        if _tenta(raw, alvo, nivel, w, mem, estr):
                            return (nivel, w, mem, estr)
                    except zlib.error:
                        pass
    return None


def _filtrar(px, tipos, bpp):
    """Filtros PNG (None/Sub/Up/Average/Paeth) aplicados linha a linha: pixels -> dados filtrados."""
    x = px.astype(np.int16)
    a = np.zeros_like(x)
    a[:, bpp:] = x[:, :-bpp]
    b = np.zeros_like(x)
    b[1:] = x[:-1]
    c = np.zeros_like(x)
    c[1:, bpp:] = x[:-1, :-bpp]
    p = a + b - c
    pa, pb, pc = np.abs(p - a), np.abs(p - b), np.abs(p - c)
    paeth = np.where((pa <= pb) & (pa <= pc), a, np.where(pb <= pc, b, c))
    opcoes = [x, x - a, x - b, x - ((a + b) >> 1), x - paeth]
    out = np.empty_like(x)
    for t in range(5):
        m = tipos == t
        out[m] = opcoes[t][m]
    return (out & 0xFF).astype(np.uint8)


def _menor(dados):
    cand = [("zstd", zs.ZstdCompressor(level=19).compress(dados)),
            ("xz", lzma.compress(dados, preset=9 | lzma.PRESET_EXTREME))]
    return min(cand, key=lambda x: len(x[1]))


def empacotar(d):
    """Devolve (pacote_dict, tamanho_em_bytes, método) e garante a volta idêntica."""
    chunks, cauda = _chunks(d)
    idat = b"".join(c[1] for c in chunks if c[0] == b"IDAT")
    tam_idat = [len(c[1]) for c in chunks if c[0] == b"IDAT"]
    resto = b"".join(struct.pack(">I", len(c[1])) + c[0] + c[1] + c[2] for c in chunks if c[0] != b"IDAT") + cauda
    raw = zlib.decompress(idat)
    params = achar_parametros(raw, idat)
    if params is None:
        m, blob = _menor(d)
        return {"modo": "generico", "blob": blob, "m": m}, len(blob), f"genérico ({m})"
    ihdr = chunks[0][1]
    W, H, prof, cor, _, _, entrel = struct.unpack(">IIBBBBB", ihdr)
    melhor = ("filtrado", *_menor(raw))
    cand_tam = len(melhor[2])
    canais = {0: 1, 2: 3, 4: 2, 6: 4}.get(cor)
    if prof == 8 and entrel == 0 and canais:
        bpp = canais
        linhas = np.frombuffer(raw, np.uint8).reshape(H, 1 + W * bpp)
        tipos = linhas[:, 0].copy()
        px = np.asarray(Image.open(io.BytesIO(d)).convert({1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}[canais]))
        px = px.reshape(H, W * bpp)
        if np.array_equal(_filtrar(px, tipos[:, None].repeat(W * bpp, 1), bpp), linhas[:, 1:]):
            img = Image.fromarray(px.reshape(H, W, bpp) if bpp > 1 else px.reshape(H, W),
                                  {1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}[canais])
            if canais in (3, 4):
                buf = io.BytesIO()
                img.save(buf, format="WEBP", lossless=True, quality=100, method=6, exact=True)
                webp = buf.getvalue()
                volta = np.asarray(Image.open(io.BytesIO(webp)).convert(img.mode)).reshape(H, W * bpp)
                if np.array_equal(volta, px):
                    tf = _menor(tipos.tobytes())[1]
                    if len(webp) + len(tf) < cand_tam:
                        melhor = ("pixels-webp", "webp", webp + tf)
                        cand_tam = len(webp) + len(tf)
    rest_m, rest_c = _menor(resto)
    total = cand_tam + len(rest_c) + 16 + 4 * len(tam_idat)
    pacote = {"modo": melhor[0], "params": params, "tam_idat": tam_idat, "resto": rest_c,
              "W": W, "H": H, "bpp": canais}
    return pacote, total, f"{melhor[0]} + zlib{params}"


def volta_filtrado(raw, params, tam_idat):
    nivel, w, mem, estr = params
    co = zlib.compressobj(nivel, zlib.DEFLATED, w, mem, estr)
    z = co.compress(raw) + co.flush()
    partes, pos = [], 0
    for n in tam_idat:
        partes.append(z[pos:pos + n])
        pos += n
    return partes


def remontar(chunks_resto, partes_idat):
    out = bytearray(SIG)
    usou = False
    for tipo, dados, crc in chunks_resto:
        if tipo == b"IDAT":
            continue
        if tipo == b"IEND" and not usou:
            for p in partes_idat:
                out += struct.pack(">I", len(p)) + b"IDAT" + p + struct.pack(">I", zlib.crc32(b"IDAT" + p))
            usou = True
        out += struct.pack(">I", len(dados)) + tipo + dados + crc
    return bytes(out)


def prova_ida_e_volta(d):
    """Refaz o PNG a partir dos pixels/filtrado e confere byte a byte (usado na bancada)."""
    chunks, cauda = _chunks(d)
    idat = b"".join(c[1] for c in chunks if c[0] == b"IDAT")
    raw = zlib.decompress(idat)
    params = achar_parametros(raw, idat)
    if params is None:
        return None
    tam = [len(c[1]) for c in chunks if c[0] == b"IDAT"]
    # IDAT na mesma posição: remonta trocando o primeiro IDAT pelas partes e removendo os outros
    out = bytearray(SIG)
    partes = volta_filtrado(raw, params, tam)
    pi = 0
    for tipo, dados, crc in chunks:
        if tipo == b"IDAT":
            p = partes[pi]
            pi += 1
            out += struct.pack(">I", len(p)) + b"IDAT" + p + struct.pack(">I", zlib.crc32(b"IDAT" + p))
        else:
            out += struct.pack(">I", len(dados)) + tipo + dados + crc
    return bytes(out) + cauda == d


# ------------------------------------------------------------------ formato .cobaia
import json as _json


def _achar_rapido(raw, alvo):
    flevel = (alvo[1] >> 6) if len(alvo) > 1 else 2
    niveis = {0: [1], 1: [2, 3, 4, 5], 2: [6], 3: [9, 7, 8]}.get(flevel, [6])
    jan = 8 + (alvo[0] >> 4) if alvo else 15
    for nivel in niveis:
        for estr in (0, 1, 2, 3):
            for mem in (8, 9):
                for w in (jan, 15):
                    try:
                        if _tenta(raw, alvo, nivel, w, mem, estr):
                            return (nivel, w, mem, estr)
                    except zlib.error:
                        pass
    return None


def empacotar_cobaia(d):
    """Corpo .cobaia de um PNG (ou None se não der para refazer o zlib idêntico)."""
    chunks, cauda = _chunks(d)
    idat = b"".join(c[1] for c in chunks if c[0] == b"IDAT")
    if not idat:
        return None
    raw = zlib.decompress(idat)
    params = _achar_rapido(raw, idat)
    if params is None:
        return None
    seq, resto = [], bytearray()
    for tipo, dados, crc in chunks:
        if tipo == b"IDAT":
            seq.append(["I", len(dados)])
        else:
            b = struct.pack(">I", len(dados)) + tipo + dados + crc
            seq.append(["R", len(b)])
            resto += b
    resto += cauda
    W, H, prof, cor, _, _, entrel = struct.unpack(">IIBBBBB", chunks[0][1])
    canais = {0: 1, 2: 3, 4: 2, 6: 4}.get(cor)
    tipo_dados, dados_px = "filtrado", None
    melhor = _menor(raw)
    carga = b"f" + (b"z" if melhor[0] == "zstd" else b"x") + melhor[1]
    if prof == 8 and entrel == 0 and canais in (3, 4):
        bpp = canais
        linhas = np.frombuffer(raw, np.uint8).reshape(H, 1 + W * bpp)
        tipos = linhas[:, 0].copy()
        modo = {3: "RGB", 4: "RGBA"}[canais]
        px = np.asarray(Image.open(io.BytesIO(d)).convert(modo)).reshape(H, W * bpp)
        if np.array_equal(_filtrar(px, tipos[:, None].repeat(W * bpp, 1), bpp), linhas[:, 1:]):
            buf = io.BytesIO()
            Image.fromarray(px.reshape(H, W, bpp), modo).save(buf, format="WEBP", lossless=True, quality=100,
                                                              method=6, exact=True)
            webp = buf.getvalue()
            volta = np.asarray(Image.open(io.BytesIO(webp)).convert(modo)).reshape(H, W * bpp)
            tz = zs.ZstdCompressor(level=19).compress(tipos.tobytes())
            if np.array_equal(volta, px) and len(webp) + len(tz) + 8 < len(carga):
                carga = b"w" + struct.pack(">I", len(tz)) + tz + webp
    meta = _json.dumps({"params": params, "seq": seq, "W": W, "H": H, "bpp": canais}).encode()
    rz = zs.ZstdCompressor(level=19).compress(bytes(resto))
    return struct.pack(">I", len(meta)) + meta + struct.pack(">I", len(rz)) + rz + carga


def desempacotar_cobaia(c):
    n = struct.unpack(">I", c[:4])[0]
    meta = _json.loads(c[4:4 + n])
    p = 4 + n
    n2 = struct.unpack(">I", c[p:p + 4])[0]
    resto = zs.ZstdDecompressor().decompress(c[p + 4:p + 4 + n2], max_output_size=1 << 31)
    carga = c[p + 4 + n2:]
    if carga[:1] == b"f":
        raw = (zs.ZstdDecompressor().decompress(carga[2:], max_output_size=1 << 31) if carga[1:2] == b"z"
               else lzma.decompress(carga[2:]))
    else:
        nt = struct.unpack(">I", carga[1:5])[0]
        tipos = np.frombuffer(zs.ZstdDecompressor().decompress(carga[5:5 + nt], max_output_size=1 << 28), np.uint8)
        W, H, bpp = meta["W"], meta["H"], meta["bpp"]
        modo = {3: "RGB", 4: "RGBA"}[bpp]
        px = np.asarray(Image.open(io.BytesIO(carga[5 + nt:])).convert(modo)).reshape(H, W * bpp)
        filt = _filtrar(px, tipos[:, None].repeat(W * bpp, 1), bpp)
        raw = np.concatenate([tipos[:, None], filt], axis=1).tobytes()
    nivel, w, mem, estr = meta["params"]
    co = zlib.compressobj(nivel, zlib.DEFLATED, w, mem, estr)
    z = co.compress(raw) + co.flush()
    out, pz, pr = bytearray(SIG), 0, 0
    for tipo, tam in meta["seq"]:
        if tipo == "I":
            parte = z[pz:pz + tam]
            pz += tam
            out += struct.pack(">I", len(parte)) + b"IDAT" + parte + struct.pack(">I", zlib.crc32(b"IDAT" + parte))
        else:
            out += resto[pr:pr + tam]
            pr += tam
    out += resto[pr:]
    return bytes(out)
