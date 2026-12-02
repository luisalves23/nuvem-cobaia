"""JPEG baseline: desmontar até os coeficientes DCT e remontar idêntico, byte por byte.

Nada de pixel é recalculado: o JPEG guarda números (coeficientes) codificados com Huffman.
Aqui a gente lê esses números, guarda à parte o que não é imagem (cabeçalhos, EXIF, dados extras)
e prova que consegue gerar de novo exatamente os mesmos bytes.
"""
import re
from array import array

import numpy as np


class NaoSuportado(Exception):
    """O arquivo é válido, mas este tipo de JPEG ainda não é desmontado (vai para o compactador genérico)."""


FIM_ENTROPIA = re.compile(rb"\xff[^\x00\xd0-\xd7]")
RST = re.compile(rb"\xff[\xd0-\xd7]")
MASK = [(1 << i) - 1 for i in range(40)]
SOF_NAO_SUPORTADOS = {0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _tabelas_huffman(payload):
    i, out = 0, []
    while i < len(payload):
        tc, th = payload[i] >> 4, payload[i] & 15
        bits = list(payload[i + 1:i + 17])
        n = sum(bits)
        vals = list(payload[i + 17:i + 17 + n])
        out.append((tc, th, bits, vals))
        i += 17 + n
    return out


def _tabela_decod(bits, vals):
    tbl = [0] * 65536
    code = k = 0
    for ln in range(1, 17):
        for _ in range(bits[ln - 1]):
            ini, fim = code << (16 - ln), (code + 1) << (16 - ln)
            tbl[ini:fim] = [(ln << 8) | vals[k]] * (fim - ini)
            k += 1
            code += 1
        code <<= 1
    return tbl


def _tabela_cod(bits, vals):
    cod = {}
    code = k = 0
    for ln in range(1, 17):
        for _ in range(bits[ln - 1]):
            cod[vals[k]] = (code, ln)
            k += 1
            code += 1
        code <<= 1
    return cod


def _ler_sof(p):
    prec, alt, larg, nf = p[0], (p[1] << 8) | p[2], (p[3] << 8) | p[4], p[5]
    comps = []
    for i in range(nf):
        cid, hv, tq = p[6 + 3 * i], p[7 + 3 * i], p[8 + 3 * i]
        comps.append({"id": cid, "h": hv >> 4, "v": hv & 15, "tq": tq})
    return {"prec": prec, "alt": alt, "larg": larg, "comps": comps}


def _ler_sos(p):
    ns = p[0]
    comps = [(p[1 + 2 * i], p[2 + 2 * i] >> 4, p[2 + 2 * i] & 15) for i in range(ns)]
    ss, se, ahal = p[1 + 2 * ns], p[2 + 2 * ns], p[3 + 2 * ns]
    return {"comps": comps, "ss": ss, "se": se, "ah": ahal >> 4, "al": ahal & 15}


def _geometria(frame, sos):
    """Ordem dos blocos no scan e o tamanho da grade de cada componente."""
    comps = {c["id"]: (i, c) for i, c in enumerate(frame["comps"])}
    hmax = max(c["h"] for c in frame["comps"])
    vmax = max(c["v"] for c in frame["comps"])
    X, Y = frame["larg"], frame["alt"]
    scomps = [comps[cid] for cid, _, _ in sos["comps"]]
    if len(scomps) == 1:
        fi, c = scomps[0]
        gw = -(-(-(-X * c["h"] // hmax)) // 8)
        gh = -(-(-(-Y * c["v"] // vmax)) // 8)
        ordem = [(0, b) for b in range(gw * gh)]
        return ordem, [(fi, gh, gw)], 1, gw * gh
    mx, my = -(-X // (8 * hmax)), -(-Y // (8 * vmax))
    grades = [(fi, my * c["v"], mx * c["h"]) for fi, c in scomps]
    por_mcu = []
    for si, (fi, c) in enumerate(scomps):
        for by in range(c["v"]):
            for bx in range(c["h"]):
                por_mcu.append((si, by, bx, c["h"], c["v"]))
    ordem = []
    for mr in range(my):
        for mc in range(mx):
            for si, by, bx, h, v in por_mcu:
                gw = grades[si][2]
                ordem.append((si, (mr * v + by) * gw + mc * h + bx))
    return ordem, grades, len(por_mcu), mx * my


def _decodificar_scan(ent, frame, sos, dht, dri):
    from . import nucleo
    ordem, grades, blocos_por_mcu, nmcu = _geometria(frame, sos)
    arr = np.array(ordem, dtype=np.int64).reshape(-1, 2)
    si_ord, b_ord = np.ascontiguousarray(arr[:, 0]), np.ascontiguousarray(arr[:, 1])
    tam = [gh * gw for _, gh, gw in grades]
    offb = np.array(np.cumsum([0] + tam[:-1]), dtype=np.int64)
    C = np.zeros((sum(tam), 64), dtype=np.int32)
    dct = np.array([_tabela_decod(*dht[(0, td)][2:]) for _, td, _ in sos["comps"]], dtype=np.int32)
    act = np.array([_tabela_decod(*dht[(1, ta)][2:]) for _, _, ta in sos["comps"]], dtype=np.int32)
    partes = RST.split(ent)
    for i, m in enumerate(RST.findall(ent)):
        if m[1] != 0xD0 + (i % 8):
            raise NaoSuportado("RST fora de ordem")
    mcus_por_seg = dri if dri else nmcu
    if len(partes) != -(-nmcu // mcus_por_seg):
        raise NaoSuportado("número de intervalos de restart não confere")
    pad_val = None
    for seg_i, parte in enumerate(partes):
        d = np.frombuffer(parte.replace(b"\xff\x00", b"\xff"), dtype=np.uint8)
        m_ini = seg_i * mcus_por_seg
        m_fim = min(nmcu, m_ini + mcus_por_seg)
        st, pv = nucleo.huff_dec_seg(d, si_ord, b_ord, m_ini * blocos_por_mcu, (m_fim - m_ini) * blocos_por_mcu,
                                     dct, act, C, offb)
        if st < 0:
            raise NaoSuportado(f"Huffman fora do padrão ({st})")
        if pv in (0, 1):
            if pad_val is not None and pv != pad_val:
                raise NaoSuportado("preenchimento de bits misturado")
            pad_val = pv
    coefs = []
    for si, (fi, gh, gw) in enumerate(grades):
        coefs.append((fi, C[offb[si]:offb[si] + gh * gw].reshape(gh, gw, 64)))
    return coefs, (1 if pad_val is None else pad_val)


def _codificar_scan(coefs, frame, sos, dht, dri, pad_val):
    from . import nucleo
    ordem, grades, blocos_por_mcu, nmcu = _geometria(frame, sos)
    arr = np.array(ordem, dtype=np.int64).reshape(-1, 2)
    si_ord, b_ord = np.ascontiguousarray(arr[:, 0]), np.ascontiguousarray(arr[:, 1])
    planos = [np.asarray(c, dtype=np.int32).reshape(-1, 64) for _, c in coefs]
    tam = [p.shape[0] for p in planos]
    offb = np.array(np.cumsum([0] + tam[:-1]), dtype=np.int64)
    C = np.ascontiguousarray(np.concatenate(planos))
    ncs = len(grades)
    dcc = np.zeros((ncs, 256), np.int64)
    dcl = np.zeros((ncs, 256), np.int64)
    acc_c = np.zeros((ncs, 256), np.int64)
    acl = np.zeros((ncs, 256), np.int64)
    for si, (_, td, ta) in enumerate(sos["comps"]):
        for sym, (code, ln) in _tabela_cod(*dht[(0, td)][2:]).items():
            dcc[si, sym], dcl[si, sym] = code, ln
        for sym, (code, ln) in _tabela_cod(*dht[(1, ta)][2:]).items():
            acc_c[si, sym], acl[si, sym] = code, ln
    out = np.zeros(int(np.count_nonzero(C)) * 6 + C.shape[0] * 4 + (1 << 20), dtype=np.uint8)
    mcus_por_seg = dri if dri else nmcu
    nseg = -(-nmcu // mcus_por_seg)
    pos = 0
    for seg_i in range(nseg):
        m_ini = seg_i * mcus_por_seg
        m_fim = min(nmcu, m_ini + mcus_por_seg)
        pos = nucleo.huff_enc_seg(si_ord, b_ord, m_ini * blocos_por_mcu, (m_fim - m_ini) * blocos_por_mcu,
                                  dcc, dcl, acc_c, acl, C, offb, int(pad_val), out, pos)
        if seg_i < nseg - 1:
            out[pos] = 0xFF
            out[pos + 1] = 0xD0 + (seg_i % 8)
            pos += 2
    return out[:pos].tobytes()


def desmontar(data):
    """Separa um JPEG baseline em: pedaços crus (cabeçalhos/EXIF/...) + coeficientes de cada scan.

    Retorna dict com 'itens' (lista de ('cru', bytes) e ('scan', info)), 'cauda' (bytes depois do EOI)
    e as grades de coeficientes. Levanta NaoSuportado para progressivo, aritmético, 12 bits etc.
    """
    if data[:2] != b"\xff\xd8":
        raise NaoSuportado("não começa com SOI")
    pos, ini_cru = 2, 0
    frame, dht, dri = None, {}, 0
    dqt = {}
    itens = []
    while True:
        if pos >= len(data):
            raise NaoSuportado("sem EOI")
        if data[pos] != 0xFF:
            raise NaoSuportado("bytes soltos entre segmentos")
        q = pos
        while q < len(data) and data[q] == 0xFF:
            q += 1
        m = data[q]
        pos = q + 1
        if m == 0xD9:
            break
        if m == 0xD8 or 0xD0 <= m <= 0xD7 or m == 0x01:
            raise NaoSuportado("marcador inesperado")
        ln = (data[pos] << 8) | data[pos + 1]
        payload = data[pos + 2:pos + ln]
        pos += ln
        if m == 0xC4:
            for t in _tabelas_huffman(payload):
                dht[(t[0], t[1])] = t
        elif m == 0xDD:
            dri = (payload[0] << 8) | payload[1]
        elif m == 0xDB:
            i = 0
            while i < len(payload):
                pq, tq = payload[i] >> 4, payload[i] & 15
                if pq:
                    vals = [(payload[i + 1 + 2 * j] << 8) | payload[i + 2 + 2 * j] for j in range(64)]
                    i += 129
                else:
                    vals = list(payload[i + 1:i + 65])
                    i += 65
                dqt[tq] = vals  # em ordem zigzag
        elif m in (0xC0, 0xC1):
            frame = _ler_sof(payload)
            if frame["prec"] != 8:
                raise NaoSuportado("precisão diferente de 8 bits")
        elif m in SOF_NAO_SUPORTADOS:
            raise NaoSuportado(f"JPEG tipo SOF{m - 0xC0} (progressivo/aritmético/sem perda)")
        elif m == 0xDA:
            sos = _ler_sos(payload)
            if (sos["ss"], sos["se"], sos["ah"], sos["al"]) != (0, 63, 0, 0) or frame is None:
                raise NaoSuportado("scan fora do baseline")
            itens.append(("cru", data[ini_cru:pos]))
            mo = FIM_ENTROPIA.search(data, pos)
            if not mo:
                raise NaoSuportado("scan sem fim")
            ent = data[pos:mo.start()]
            tabs = {k: v for k, v in dht.items()}
            coefs, pad_val = _decodificar_scan(ent, frame, sos, tabs, dri)
            qts = {fi: dqt.get(frame["comps"][fi]["tq"]) for fi, _ in coefs}
            itens.append(("scan", {"frame": frame, "sos": sos, "dht": tabs, "dri": dri,
                                   "pad": pad_val, "coefs": coefs, "qt": qts, "tam": len(ent)}))
            pos = mo.start()
            ini_cru = pos
    itens.append(("cru", data[ini_cru:pos]))
    return {"itens": itens, "cauda": data[pos:]}


def remontar(desm):
    out = bytearray()
    for tipo, x in desm["itens"]:
        if tipo == "cru":
            out += x
        else:
            out += _codificar_scan(x["coefs"], x["frame"], x["sos"], x["dht"], x["dri"], x["pad"])
    out += desm["cauda"]
    return bytes(out)


def desmontar_tudo(data):
    """JPEG + JPEGs grudados depois do EOI (ex.: mapa de ganho HDR do iPhone, no MPF)."""
    partes = []
    resto = data
    while True:
        d = desmontar(resto)
        cauda = d["cauda"]
        d["cauda"] = b""
        partes.append(d)
        if cauda[:2] == b"\xff\xd8":
            try:
                desmontar(cauda)
                resto = cauda
                continue
            except NaoSuportado:
                pass
        return partes, cauda


def remontar_tudo(partes, cauda):
    return b"".join(remontar(p) for p in partes) + cauda
