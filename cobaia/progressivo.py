"""JPEG progressivo (o do WhatsApp e da web): desmontar até os coeficientes finais e remontar idêntico.

O progressivo manda a imagem em várias "passadas" (scans): primeiro o DC, depois faixas de frequência,
depois bits de refinamento. A gente junta tudo nos coeficientes finais (é neles que o modelo trabalha)
e, na volta, gera cada passada de novo, com as mesmas regras do libjpeg (EOBRUN, bits de correção),
para sair o arquivo idêntico.
"""
import re

import numpy as np

from .jpeg import (FIM_ENTROPIA, MASK, RST, NaoSuportado, _ler_sof, _ler_sos, _tabela_cod, _tabela_decod,
                   _tabelas_huffman)

MAX_CORR_BITS = 1000


class Leitor:
    def __init__(self, d):
        self.d, self.n, self.p, self.acc, self.nb = d, len(d), 0, 0, 0

    def _enche(self, k):
        while self.nb < k:
            self.acc = ((self.acc & MASK[self.nb]) << 8) | (self.d[self.p] if self.p < self.n else 0xFF)
            self.p += 1
            self.nb += 8

    def bits(self, k):
        if not k:
            return 0
        self._enche(k)
        self.nb -= k
        return (self.acc >> self.nb) & MASK[k]

    def huff(self, tbl):
        self._enche(16)
        e = tbl[(self.acc >> (self.nb - 16)) & 0xFFFF]
        if not e:
            raise NaoSuportado("código Huffman inválido (progressivo)")
        self.nb -= e >> 8
        return e & 0xFF

    def fim(self):
        usados = self.p * 8 - self.nb
        sobra = self.n * 8 - usados
        if sobra < 0 or sobra >= 8:
            raise NaoSuportado("tamanho do segmento progressivo não confere")
        if not sobra:
            return None
        b = self.d[-1] & MASK[sobra]
        return 1 if b == MASK[sobra] else 0 if b == 0 else -1


class Escritor:
    def __init__(self):
        self.out, self.acc, self.nb = bytearray(), 0, 0

    def put(self, code, ln):
        if not ln:
            return
        self.acc = (self.acc << ln) | (code & MASK[ln])
        self.nb += ln
        while self.nb >= 8:
            self.nb -= 8
            b = (self.acc >> self.nb) & 0xFF
            self.out.append(b)
            if b == 0xFF:
                self.out.append(0)
        self.acc &= MASK[self.nb]

    def fecha(self, pad):
        if self.nb:
            s = 8 - self.nb
            self.put(MASK[s] if pad else 0, s)


def _ext(v, s):
    return v - ((1 << s) - 1) if v < (1 << (s - 1)) else v


def _grades(frame):
    hmax = max(c["h"] for c in frame["comps"])
    vmax = max(c["v"] for c in frame["comps"])
    X, Y = frame["larg"], frame["alt"]
    mx, my = -(-X // (8 * hmax)), -(-Y // (8 * vmax))
    out = []
    for c in frame["comps"]:
        cw = -(-(-(-X * c["h"] // hmax)) // 8)
        ch = -(-(-(-Y * c["v"] // vmax)) // 8)
        if len(frame["comps"]) == 1:
            out.append((ch, cw, ch, cw))
        else:
            out.append((my * c["v"], mx * c["h"], ch, cw))
    return out, mx, my


def _ordem(frame, sos, grades, mx, my):
    ids = {c["id"]: i for i, c in enumerate(frame["comps"])}
    sc = [ids[cid] for cid, _, _ in sos["comps"]]
    if len(sc) == 1:
        fi = sc[0]
        gh, gw, ch, cw = grades[fi]
        return [[(fi, by * gw + bx)] for by in range(ch) for bx in range(cw)]
    mcus = []
    for mr in range(my):
        for mc in range(mx):
            m = []
            for fi in sc:
                c = frame["comps"][fi]
                gw = grades[fi][1]
                for by in range(c["v"]):
                    for bx in range(c["h"]):
                        m.append((fi, (mr * c["v"] + by) * gw + mc * c["h"] + bx))
            mcus.append(m)
    return mcus


def _segmentos(ent, nmcu, dri):
    partes = RST.split(ent)
    for i, m in enumerate(RST.findall(ent)):
        if m[1] != 0xD0 + (i % 8):
            raise NaoSuportado("RST fora de ordem")
    por = dri if dri else nmcu
    if len(partes) != -(-nmcu // por):
        raise NaoSuportado("restart não confere")
    return [p.replace(b"\xff\x00", b"\xff") for p in partes], por


def decodificar(ent, frame, sos, dht, dri, planos, grades, mx, my):
    mcus = _ordem(frame, sos, grades, mx, my)
    segs, por = _segmentos(ent, len(mcus), dri)
    Ss, Se, Ah, Al = sos["ss"], sos["se"], sos["ah"], sos["al"]
    ids = {c["id"]: i for i, c in enumerate(frame["comps"])}
    tdc = {ids[cid]: _tabela_decod(*dht[(0, td)][2:]) for cid, td, _ in sos["comps"] if Ss == 0 and Ah == 0}
    tac = {ids[cid]: _tabela_decod(*dht[(1, ta)][2:]) for cid, _, ta in sos["comps"] if Ss > 0}
    pad = None
    for si, d in enumerate(segs):
        L = Leitor(d)
        pred = {}
        eobrun = 0
        for m in mcus[si * por:(si + 1) * por]:
            for fi, b in m:
                blk = planos[fi][b]
                if Ss == 0:
                    if Ah == 0:
                        s = L.huff(tdc[fi])
                        dif = _ext(L.bits(s), s) if s else 0
                        pred[fi] = pred.get(fi, 0) + dif
                        blk[0] = pred[fi] << Al if pred[fi] >= 0 else -((-pred[fi]) << Al)
                    elif L.bits(1):
                        blk[0] |= 1 << Al
                    continue
                if Ah == 0:
                    if eobrun:
                        eobrun -= 1
                        continue
                    k = Ss
                    while k <= Se:
                        rs = L.huff(tac[fi])
                        r, s = rs >> 4, rs & 15
                        if s:
                            k += r
                            v = _ext(L.bits(s), s)
                            blk[k] = v * (1 << Al)
                            k += 1
                        elif r == 15:
                            k += 16
                        else:
                            eobrun = (1 << r) + L.bits(r) - 1
                            break
                    continue
                # refinamento AC
                p1, m1 = 1 << Al, -1 << Al
                k = Ss
                if not eobrun:
                    while k <= Se:
                        rs = L.huff(tac[fi])
                        r, s = rs >> 4, rs & 15
                        if s:
                            s = p1 if L.bits(1) else m1
                        elif r != 15:
                            eobrun = 1 << r
                            if r:
                                eobrun += L.bits(r)
                            break
                        while k <= Se:
                            c = blk[k]
                            if c:
                                if L.bits(1) and not (c & p1):
                                    blk[k] = c + p1 if c >= 0 else c + m1
                            else:
                                r -= 1
                                if r < 0:
                                    break
                            k += 1
                        if s:
                            blk[k] = s
                        k += 1
                if eobrun:
                    while k <= Se:
                        c = blk[k]
                        if c and L.bits(1) and not (c & p1):
                            blk[k] = c + p1 if c >= 0 else c + m1
                        k += 1
                    eobrun -= 1
        if eobrun:
            raise NaoSuportado("EOBRUN atravessa o restart")
        pv = L.fim()
        if pv == -1 or (pv is not None and pad is not None and pv != pad):
            raise NaoSuportado("preenchimento fora do padrão")
        if pv is not None:
            pad = pv
    return 1 if pad is None else pad


def codificar(frame, sos, dht, dri, planos, grades, mx, my, pad):
    mcus = _ordem(frame, sos, grades, mx, my)
    por = dri if dri else len(mcus)
    nseg = -(-len(mcus) // por)
    Ss, Se, Ah, Al = sos["ss"], sos["se"], sos["ah"], sos["al"]
    ids = {c["id"]: i for i, c in enumerate(frame["comps"])}
    cdc = {ids[cid]: _tabela_cod(*dht[(0, td)][2:]) for cid, td, _ in sos["comps"] if Ss == 0 and Ah == 0}
    cac = {ids[cid]: _tabela_cod(*dht[(1, ta)][2:]) for cid, _, ta in sos["comps"] if Ss > 0}
    out = bytearray()
    for si in range(nseg):
        E = Escritor()
        pred = {}
        st = {"eobrun": 0, "be": []}

        def emite_eobrun(tab):
            if st["eobrun"]:
                t = st["eobrun"]
                nb = t.bit_length() - 1
                code, ln = tab[nb << 4]
                E.put(code, ln)
                if nb:
                    E.put(t, nb)
                st["eobrun"] = 0
                for bit in st["be"]:
                    E.put(bit, 1)
                st["be"] = []

        tab_ac = None
        for m in mcus[si * por:(si + 1) * por]:
            for fi, b in m:
                blk = planos[fi][b]
                if Ss == 0:
                    if Ah == 0:
                        v = int(blk[0])
                        t = v >> Al
                        dif = t - pred.get(fi, 0)
                        pred[fi] = t
                        s = abs(dif).bit_length()
                        E.put(*cdc[fi][s])
                        if s:
                            E.put(dif - 1 if dif < 0 else dif, s)
                    else:
                        E.put((int(blk[0]) >> Al) & 1, 1)
                    continue
                tab_ac = cac[fi]
                if Ah == 0:
                    r = 0
                    for k in range(Ss, Se + 1):
                        t = int(blk[k])
                        if not t:
                            r += 1
                            continue
                        if t < 0:
                            t = (-t) >> Al
                            t2 = ~t
                        else:
                            t >>= Al
                            t2 = t
                        if not t:
                            r += 1
                            continue
                        emite_eobrun(tab_ac)
                        while r > 15:
                            E.put(*tab_ac[0xF0])
                            r -= 16
                        nb = t.bit_length()
                        E.put(*tab_ac[(r << 4) + nb])
                        E.put(t2, nb)
                        r = 0
                    if r:
                        st["eobrun"] += 1
                        if st["eobrun"] == 0x7FFF:
                            emite_eobrun(tab_ac)
                    continue
                absv = {}
                eob = 0
                for k in range(Ss, Se + 1):
                    t = abs(int(blk[k])) >> Al
                    absv[k] = t
                    if t == 1:
                        eob = k
                r = 0
                br = []
                for k in range(Ss, Se + 1):
                    t = absv[k]
                    if not t:
                        r += 1
                        continue
                    while r > 15 and k <= eob:
                        emite_eobrun(tab_ac)
                        E.put(*tab_ac[0xF0])
                        r -= 16
                        for bit in br:
                            E.put(bit, 1)
                        br = []
                    if t > 1:
                        br.append(t & 1)
                        continue
                    emite_eobrun(tab_ac)
                    E.put(*tab_ac[(r << 4) + 1])
                    E.put(0 if blk[k] < 0 else 1, 1)
                    for bit in br:
                        E.put(bit, 1)
                    br = []
                    r = 0
                if r > 0 or br:
                    st["eobrun"] += 1
                    st["be"] += br
                    if st["eobrun"] == 0x7FFF or len(st["be"]) > (MAX_CORR_BITS - 64 + 1):
                        emite_eobrun(tab_ac)
        if tab_ac is not None:
            emite_eobrun(tab_ac)
        E.fecha(pad)
        out += E.out
        if si < nseg - 1:
            out += bytes((0xFF, 0xD0 + (si % 8)))
    return bytes(out)


def desmontar(data):
    if data[:2] != b"\xff\xd8":
        raise NaoSuportado("não começa com SOI")
    pos, ini_cru = 2, 0
    frame = planos = grades = None
    dht, dqt, dri = {}, {}, 0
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
                n = 129 if pq else 65
                dqt[tq] = ([(payload[i + 1 + 2 * j] << 8) | payload[i + 2 + 2 * j] for j in range(64)]
                           if pq else list(payload[i + 1:i + 65]))
                i += n
        elif m == 0xC2:
            frame = _ler_sof(payload)
            if frame["prec"] != 8:
                raise NaoSuportado("precisão diferente de 8 bits")
            grades, mx, my = _grades(frame)
            planos = [np.zeros((g[0] * g[1], 64), dtype=np.int32) for g in grades]
        elif m in (0xC0, 0xC1, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            raise NaoSuportado("não é progressivo Huffman")
        elif m == 0xDA:
            if frame is None:
                raise NaoSuportado("scan antes do frame")
            sos = _ler_sos(payload)
            itens.append(("cru", data[ini_cru:pos]))
            mo = FIM_ENTROPIA.search(data, pos)
            if not mo:
                raise NaoSuportado("scan sem fim")
            ent = data[pos:mo.start()]
            tabs = dict(dht)
            pl = [p.tolist() for p in planos]
            pad = decodificar(ent, frame, sos, tabs, dri, pl, grades, mx, my)
            planos = [np.array(p, dtype=np.int32) for p in pl]
            itens.append(("pscan", {"sos": sos, "dht": tabs, "dri": dri, "pad": pad}))
            pos = mo.start()
            ini_cru = pos
    itens.append(("cru", data[ini_cru:pos]))
    qts = {fi: dqt.get(c["tq"]) for fi, c in enumerate(frame["comps"])}
    coefs = [(fi, planos[fi].reshape(grades[fi][0], grades[fi][1], 64)) for fi in range(len(planos))]
    return {"itens": itens, "cauda": data[pos:], "frame": frame, "grades": (grades, mx, my),
            "planos_finais": coefs, "qt": qts}


def remontar(d):
    grades, mx, my = d["grades"]
    pl = [c.reshape(-1, 64).tolist() for _, c in d["planos_finais"]]
    out = bytearray()
    for tipo, x in d["itens"]:
        if tipo == "cru":
            out += x
        else:
            out += codificar(d["frame"], x["sos"], x["dht"], x["dri"], pl, grades, mx, my, x["pad"])
    return bytes(out) + d["cauda"]
