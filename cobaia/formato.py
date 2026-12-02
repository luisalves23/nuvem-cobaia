"""Arquivo .cobaia: empacotar (sem perder nenhum bit) e desempacotar, com prova por SHA-256.

Estrutura:
  b"COBAIA" | versão (1) | método (1) | tamanho original (8) | SHA-256 do original (32)
  | tamanho do meta (4) | meta (JSON comprimido) | tamanho dos cabeçalhos (4) | cabeçalhos comprimidos
  | dados (fluxo do codificador aritmético, ou o arquivo comprimido)
"""
import hashlib
import json
import lzma
import os
import struct

import numpy as np
import zstandard as zs

from . import jpeg, nucleo, png, progressivo
from .estimador import escolher_dc

MAGIC = b"COBAIA"
VERSAO = 1
CRU, ZSTD, XZ, JPEG_BASE, JPEG_PROG, PNG_PIX = 0, 1, 2, 3, 4, 5
NOMES = {CRU: "guardado como está", ZSTD: "zstd", XZ: "xz", JPEG_BASE: "JPEG por coeficientes (.cobaia)",
         JPEG_PROG: "JPEG progressivo por coeficientes (.cobaia)", PNG_PIX: "PNG por pixels (.cobaia)"}
_PRIOR = {}
LIMITE_PROGRESSIVO = 3_000_000   # progressivo maior que isso vai para o genérico (remontagem em Python é lenta)


def prior(versao=VERSAO):
    """Modelo pré-treinado da versão do formato (o arquivo modelo_vN.npz nunca muda depois de lançado)."""
    if versao not in _PRIOR:
        caminho = os.path.join(os.path.dirname(__file__), f"modelo_v{versao}.npz")
        _PRIOR[versao] = (np.load(caminho)["c"].astype(np.int64) if os.path.exists(caminho)
                          else nucleo.contagens_iniciais())
    return _PRIOR[versao].copy()


def _comp(dados):
    """Menor entre zstd -19 e xz -9e (para cabeçalhos e meta)."""
    z = zs.ZstdCompressor(level=19).compress(dados)
    x = lzma.compress(dados, preset=9 | lzma.PRESET_EXTREME)
    return (b"z" + z) if len(z) <= len(x) else (b"x" + x)


def _descomp(blob):
    if blob[:1] == b"z":
        return zs.ZstdDecompressor().decompress(blob[1:], max_output_size=1 << 31)
    return lzma.decompress(blob[1:])


def _cabecalho(metodo, d):
    return MAGIC + bytes([VERSAO, metodo]) + struct.pack(">Q", len(d)) + hashlib.sha256(d).digest()


def _dht_json(dht):
    return {f"{k[0]},{k[1]}": [v[2], v[3]] for k, v in dht.items()}


def _dht_py(js):
    out = {}
    for k, (bits, vals) in js.items():
        tc, th = map(int, k.split(","))
        out[(tc, th)] = (tc, th, bits, vals)
    return out


def _resid(C):
    return 1 if C.shape[0] * C.shape[1] < 20000 else 0


# ------------------------------------------------------------------ JPEG
def _jpeg_base(d):
    partes, cauda = jpeg.desmontar_tudo(d)
    crus, planos, meta_partes = [], [], []
    for pi, p in enumerate(partes):
        itens = []
        for t, x in p["itens"]:
            if t == "cru":
                itens.append(["cru", len(crus)])
                crus.append(x)
                continue
            pl = []
            for fi, C in x["coefs"]:
                Q = np.array(x["qt"][fi], dtype=np.int64)
                cls = (0 if fi == 0 else 1) + (2 if pi else 0)
                r, dm = _resid(C), escolher_dc(C, Q)
                planos.append((C, Q, cls, r, dm))
                pl.append([fi, C.shape[0], C.shape[1], cls, r, dm, Q.tolist()])
            itens.append(["scan", {"frame": x["frame"], "sos": x["sos"], "dht": _dht_json(x["dht"]), "dri": x["dri"],
                                   "pad": x["pad"], "planos": pl}])
        meta_partes.append(itens)
    crus.append(cauda)
    fluxo = nucleo.codificar_planos(planos, prior(), len(d))
    meta = {"tipo": "jpeg", "partes": meta_partes, "tam_crus": [len(c) for c in crus]}
    return meta, b"".join(crus), fluxo


def _jpeg_base_volta(meta, crus_blob, fluxo, versao=VERSAO):
    tam = meta["tam_crus"]
    crus, pos = [], 0
    for n in tam:
        crus.append(crus_blob[pos:pos + n])
        pos += n
    formas = []
    for itens in meta["partes"]:
        for t, x in itens:
            if t == "scan":
                for fi, H, W, cls, r, dm, Q in x["planos"]:
                    formas.append(((H, W), np.array(Q, np.int64), cls, r, dm))
    planos = nucleo.decodificar_planos(fluxo, formas, prior(versao))
    out = bytearray()
    k = 0
    for itens in meta["partes"]:
        for t, x in itens:
            if t == "cru":
                out += crus[x]
            else:
                coefs = []
                for fi, H, W, cls, r, dm, Q in x["planos"]:
                    coefs.append((fi, planos[k]))
                    k += 1
                sos = x["sos"]
                sos["comps"] = [tuple(c) for c in sos["comps"]]
                out += jpeg._codificar_scan(coefs, x["frame"], sos, _dht_py(x["dht"]), x["dri"], x["pad"])
    out += crus[-1]
    return bytes(out)


def _jpeg_prog(d):
    x = progressivo.desmontar(d)
    crus, itens = [], []
    for t, v in x["itens"]:
        if t == "cru":
            itens.append(["cru", len(crus)])
            crus.append(v)
        else:
            itens.append(["pscan", {"sos": v["sos"], "dht": _dht_json(v["dht"]), "dri": v["dri"], "pad": v["pad"]}])
    crus.append(x["cauda"])
    planos, pl = [], []
    for fi, C in x["planos_finais"]:
        Q = np.array(x["qt"][fi], dtype=np.int64)
        cls = 0 if fi == 0 else 1
        r, dm = _resid(C), escolher_dc(C, Q)
        planos.append((C, Q, cls, r, dm))
        pl.append([fi, C.shape[0], C.shape[1], cls, r, dm, Q.tolist()])
    fluxo = nucleo.codificar_planos(planos, prior(), len(d))
    grades, mx, my = x["grades"]
    meta = {"tipo": "jpeg-prog", "itens": itens, "frame": x["frame"], "grades": [grades, mx, my], "planos": pl,
            "tam_crus": [len(c) for c in crus]}
    return meta, b"".join(crus), fluxo


def _jpeg_prog_volta(meta, crus_blob, fluxo, versao=VERSAO):
    crus, pos = [], 0
    for n in meta["tam_crus"]:
        crus.append(crus_blob[pos:pos + n])
        pos += n
    formas = [((H, W), np.array(Q, np.int64), cls, r, dm) for fi, H, W, cls, r, dm, Q in meta["planos"]]
    planos = nucleo.decodificar_planos(fluxo, formas, prior(versao))
    grades, mx, my = meta["grades"]
    d = {"itens": [], "cauda": crus[-1], "frame": meta["frame"], "grades": ([tuple(g) for g in grades], mx, my),
         "planos_finais": [(p[0], planos[i]) for i, p in enumerate(meta["planos"])]}
    for t, v in meta["itens"]:
        if t == "cru":
            d["itens"].append(("cru", crus[v]))
        else:
            sos = v["sos"]
            sos["comps"] = [tuple(c) for c in sos["comps"]]
            d["itens"].append(("pscan", {"sos": sos, "dht": _dht_py(v["dht"]), "dri": v["dri"], "pad": v["pad"]}))
    return progressivo.remontar(d)


# ------------------------------------------------------------------ API
def empacotar(d):
    """Devolve (bytes .cobaia, info). Sempre confere que desempacota idêntico; se não, cai para o genérico."""
    candidatos = []
    if d[:2] == b"\xff\xd8":
        for metodo, f in ((JPEG_BASE, _jpeg_base), (JPEG_PROG, _jpeg_prog)):
            if metodo == JPEG_PROG and len(d) > LIMITE_PROGRESSIVO:
                continue
            try:
                meta, crus, fluxo = f(d)
                corpo = _montar(metodo, d, meta, crus, fluxo)
                candidatos.append((metodo, corpo))
                break
            except (jpeg.NaoSuportado, KeyError, IndexError, ValueError):
                continue
    elif d[:8] == png.SIG:
        try:
            corpo = png.empacotar_cobaia(d)
            if corpo:
                candidatos.append((PNG_PIX, _cabecalho(PNG_PIX, d) + corpo))
        except Exception:
            pass
    especial = candidatos and len(candidatos[0][1]) < 0.95 * len(d)
    if not especial:
        # genérico só quando o método próprio não serviu (vídeo, HEIC, outros): rápido e honesto
        z = zs.ZstdCompressor(level=19 if len(d) < 32 * 1024 * 1024 else 9).compress(d)
        candidatos.append((ZSTD, _cabecalho(ZSTD, d) + z))
        if len(d) < 8 * 1024 * 1024:
            candidatos.append((XZ, _cabecalho(XZ, d) + lzma.compress(d, preset=9 | lzma.PRESET_EXTREME)))
    candidatos.append((CRU, _cabecalho(CRU, d) + d))
    for metodo, corpo in sorted(candidatos, key=lambda c: len(c[1])):
        try:
            if desempacotar(corpo) == d:
                return corpo, {"metodo": metodo, "nome_metodo": NOMES[metodo], "original": len(d),
                               "guardado": len(corpo), "conferido": True}
        except Exception:
            continue
    raise RuntimeError("nenhum método voltou idêntico (impossível: o modo cru sempre volta)")


def _montar(metodo, d, meta, crus, fluxo):
    mj = _comp(json.dumps(meta, separators=(",", ":")).encode())
    cc = _comp(crus)
    return _cabecalho(metodo, d) + struct.pack(">I", len(mj)) + mj + struct.pack(">I", len(cc)) + cc + fluxo


def ler_cabecalho(c):
    if c[:6] != MAGIC:
        raise ValueError("não é um arquivo .cobaia")
    versao, metodo = c[6], c[7]
    tam = struct.unpack(">Q", c[8:16])[0]
    return {"versao": versao, "metodo": metodo, "nome_metodo": NOMES.get(metodo, "?"), "original": tam,
            "sha256": c[16:48].hex(), "inicio": 48}


def desempacotar(c, conferir=True):
    h = ler_cabecalho(c)
    m, corpo = h["metodo"], c[48:]
    if m == CRU:
        d = corpo
    elif m == ZSTD:
        d = zs.ZstdDecompressor().decompress(corpo, max_output_size=h["original"])
    elif m == XZ:
        d = lzma.decompress(corpo)
    elif m in (JPEG_BASE, JPEG_PROG):
        n = struct.unpack(">I", corpo[:4])[0]
        meta = json.loads(_descomp(corpo[4:4 + n]))
        p = 4 + n
        n2 = struct.unpack(">I", corpo[p:p + 4])[0]
        crus = _descomp(corpo[p + 4:p + 4 + n2])
        fluxo = corpo[p + 4 + n2:]
        d = (_jpeg_base_volta if m == JPEG_BASE else _jpeg_prog_volta)(meta, crus, fluxo, h["versao"])
    elif m == PNG_PIX:
        d = png.desempacotar_cobaia(corpo)
    else:
        raise ValueError(f"método desconhecido {m}")
    if conferir and hashlib.sha256(d).hexdigest() != h["sha256"]:
        raise ValueError("o arquivo reconstruído não confere com o SHA-256 original")
    return d
