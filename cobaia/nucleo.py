"""Núcleo rápido do .cobaia (compilado com numba).

1. Huffman do JPEG baseline: ler os coeficientes e escrever de volta idêntico.
2. Codificador aritmético binário + modelo de contexto: guarda cada coeficiente prevendo-o pelos
   vizinhos (miolo 7x7, borda pela continuidade dos pixels, DC pelas bordas).

Toda a matemática da previsão é em inteiros (ponto fixo): o resultado é idêntico em qualquer
computador, condição para o arquivo voltar bit a bit.
"""
import math

import numpy as np
from numba import njit

# ------------------------------------------------------------------ tabelas
ZZ = np.array([0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34,
               27, 20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37,
               44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63], dtype=np.int64)
UZ, VZ = ZZ // 8, ZZ % 8
INVZ = np.argsort(ZZ).astype(np.int64)                  # natural -> zigzag
INT_K = np.array([k for k in range(1, 64) if UZ[k] >= 1 and VZ[k] >= 1], dtype=np.int64)
COL_K = np.array(sorted([k for k in range(1, 64) if VZ[k] == 0], key=lambda k: UZ[k]), dtype=np.int64)
ROW_K = np.array(sorted([k for k in range(1, 64) if UZ[k] == 0], key=lambda k: VZ[k]), dtype=np.int64)
D_INT = (UZ[INT_K] + VZ[INT_K] - 2).astype(np.int64)
_pos = {int(k): i for i, k in enumerate(INT_K)}
VIZ_CIMA = np.array([_pos.get(int(INVZ[(UZ[k] - 1) * 8 + VZ[k]]), -1) if UZ[k] > 1 else -1 for k in INT_K],
                    dtype=np.int64)
VIZ_ESQ = np.array([_pos.get(int(INVZ[UZ[k] * 8 + VZ[k] - 1]), -1) if VZ[k] > 1 else -1 for k in INT_K],
                   dtype=np.int64)
RB49 = np.minimum(np.array([0, 0, 1, 2, 3, 4, 4, 5, 5, 5, 6, 6, 6, 6, 6] + [7] * 8 + [8] * 27), 8)[:50].astype(np.int64)
NB_TAB = np.array([0, 1, 2, 3, 4, 5, 5, 6, 6, 6, 7, 7, 7, 7, 8, 8, 8, 8, 8, 8] + [9] * 8 + [10] * 12 + [11] * 24,
                  dtype=np.int64)[:64]
NI_TAB = np.array([0, 1, 2, 3, 3, 4, 4, 4, 5, 5, 5, 5, 5] + [6] * 8 + [7] * 29, dtype=np.int64)[:50]
_CF = np.array([1 / math.sqrt(2)] + [1.0] * 7)
ESCALA = 1 << 14
W0Q = np.array([round(_CF[v] / 2 * math.cos((2 * 0 + 1) * v * math.pi / 16) * ESCALA) for v in range(8)], dtype=np.int64)
W7Q = np.array([round(_CF[v] / 2 * math.cos((2 * 7 + 1) * v * math.pi / 16) * ESCALA) for v in range(8)], dtype=np.int64)

EMAX_AC, EMAX_DC = 11, 13
B_I = 49 * 10 * 8
B_E = 2 * 7 * 13 * 8
_FAM = [("ni", 13 * 64), ("iz", 49 * 9 * 10 * 8), ("iexp", B_I * EMAX_AC), ("im1", B_I * (EMAX_AC + 1)),
        ("im", (EMAX_AC + 1) * 16), ("is", 13 * 9), ("ez", 2 * 7 * 13 * 8 * 8), ("eexp", B_E * EMAX_AC),
        ("em1", B_E * (EMAX_AC + 1)), ("em", (EMAX_AC + 1) * 16), ("es", 2 * 7 * 13 * 3), ("d0", 13),
        ("dexp", 13 * EMAX_DC), ("dm1", 13 * (EMAX_DC + 1)), ("dm", (EMAX_DC + 1) * 16), ("ds", 13)]
OFF = {}
_o = 0
for _n, _t in _FAM:
    OFF[_n] = _o
    _o += _t
PASSO_CLASSE = _o
NCLASSES = 4
NCTX = PASSO_CLASSE * NCLASSES
OFFS = np.array([OFF[n] for n, _ in _FAM], dtype=np.int64)
(F_NI, F_IZ, F_IEXP, F_IM1, F_IM, F_IS, F_EZ, F_EEXP, F_EM1, F_EM, F_ES, F_D0, F_DEXP, F_DM1, F_DM, F_DS) = range(16)


def contagens_iniciais(prior=None):
    """Contagens em unidades de 1/16: começa com 0,5 (=8) em cada lado, ou com o modelo pré-treinado."""
    if prior is not None:
        return prior.astype(np.int64).copy()
    return np.full(NCTX * 2, 8, dtype=np.int64)


# ------------------------------------------------------------------ codificador aritmético
@njit(cache=True, inline="always")
def _p0(cnt, ctx):
    c0 = cnt[2 * ctx]
    c1 = cnt[2 * ctx + 1]
    p = (c0 << 16) // (c0 + c1)
    if p < 1:
        p = 1
    elif p > 65535:
        p = 65535
    return p


@njit(cache=True)
def _shift(st, out):
    low = st[0]
    if low < 0xFF000000 or low >= 0x100000000:
        carry = low >> 32
        t = st[2]
        while True:
            out[st[4]] = (t + carry) & 0xFF
            st[4] += 1
            t = 0xFF
            st[3] -= 1
            if st[3] == 0:
                break
        st[2] = (low >> 24) & 0xFF
    st[3] += 1
    st[0] = (low & 0x00FFFFFF) << 8


@njit(cache=True)
def eb(st, out, cnt, ctx, bit):
    p0 = _p0(cnt, ctx)
    bound = (st[1] >> 16) * p0
    if bit:
        st[0] += bound
        st[1] -= bound
    else:
        st[1] = bound
    while st[1] < 0x1000000:
        st[1] <<= 8
        _shift(st, out)
    cnt[2 * ctx + bit] += 16


@njit(cache=True)
def db(ds, inp, cnt, ctx):
    p0 = _p0(cnt, ctx)
    bound = (ds[1] >> 16) * p0
    if ds[0] < bound:
        ds[1] = bound
        bit = 0
    else:
        ds[0] -= bound
        ds[1] -= bound
        bit = 1
    while ds[1] < 0x1000000:
        ds[1] <<= 8
        b = inp[ds[2]] if ds[2] < inp.shape[0] else 0
        ds[0] = ((ds[0] << 8) | b) & 0xFFFFFFFF
        ds[2] += 1
    cnt[2 * ctx + bit] += 16
    return bit


def novo_estado(tamanho):
    st = np.array([0, 0xFFFFFFFF, 0, 1, 0], dtype=np.int64)
    out = np.zeros(int(tamanho * 1.5) + (1 << 20), dtype=np.uint8)
    return st, out


def fechar(st, out):
    for _ in range(5):
        _shift(st, out)
    return out[:st[4]].tobytes()


def novo_leitor(dados):
    inp = np.frombuffer(dados, dtype=np.uint8)
    ds = np.array([int.from_bytes(dados[1:5], "big"), 0xFFFFFFFF, 5], dtype=np.int64)
    return ds, inp


@njit(cache=True, inline="always")
def _bitlen(a):
    n = 0
    while a:
        a >>= 1
        n += 1
    return n


@njit(cache=True, inline="always")
def _rdiv(a, b):
    if a >= 0:
        return (a + b // 2) // b
    return -((-a + b // 2) // b)


@njit(cache=True)
def _enc_val(st, out, cnt, oexp, om1, om, base, emax, v):
    a = abs(v)
    e = _bitlen(a)
    n = e if e < emax else emax - 1
    for j in range(1, n + 1):
        eb(st, out, cnt, oexp + base * emax + j, 1 if j < e else 0)
    for j in range(1, e):
        b = e - 1 - j
        bit = (a >> b) & 1
        if j == 1:
            eb(st, out, cnt, om1 + base * (emax + 1) + e, bit)
        else:
            eb(st, out, cnt, om + e * 16 + b, bit)


@njit(cache=True)
def _dec_val(ds, inp, cnt, oexp, om1, om, base, emax):
    e = 1
    while e < emax:
        if not db(ds, inp, cnt, oexp + base * emax + e):
            break
        e += 1
    a = 1
    for j in range(1, e):
        b = e - 1 - j
        if j == 1:
            bit = db(ds, inp, cnt, om1 + base * (emax + 1) + e)
        else:
            bit = db(ds, inp, cnt, om + e * 16 + b)
        a = (a << 1) | bit
    return a


@njit(cache=True)
def _plano(P, Q, cb, resid, dcmode, decod, st, out, ds, inp, cnt, offs, INT_K, COL_K, ROW_K, D_INT,
           VIZ_CIMA, VIZ_ESQ, RB49, NB_TAB, NI_TAB, INVZ, W0Q, W7Q):
    """Codifica (decod=0) ou decodifica (decod=1) um plano de coeficientes (H, W, 64) em zigzag."""
    H, W = P.shape[0], P.shape[1]
    Qn = np.empty(64, np.int64)
    for n in range(64):
        Qn[n] = Q[INVZ[n]]
    o = offs + cb
    Fd = np.empty(64, np.int64)       # bloco atual desquantizado, ordem natural
    Ld = np.empty(64, np.int64)
    Ad = np.empty(64, np.int64)
    for h in range(H):
        for w in range(W):
            tA = h > 0
            tL = w > 0
            # ---- 1. quantos nonzero no miolo 7x7
            nA = 0
            nL = 0
            if tA:
                for i in range(49):
                    if P[h - 1, w, INT_K[i]] != 0:
                        nA += 1
            if tL:
                for i in range(49):
                    if P[h, w - 1, INT_K[i]] != 0:
                        nL += 1
            if tA and tL:
                pN = (nA + nL + 1) // 2
            elif tA:
                pN = nA
            elif tL:
                pN = nL
            else:
                pN = -1
            bN = 12 if pN < 0 else NB_TAB[min(pN, 63)]
            NI = 0
            if not decod:
                for i in range(49):
                    if P[h, w, INT_K[i]] != 0:
                        NI += 1
            pref = 0
            for t in range(6):
                ctx = o[F_NI] + bN * 64 + ((1 << t) | pref)
                if decod:
                    bit = db(ds, inp, cnt, ctx)
                else:
                    bit = (NI >> (5 - t)) & 1
                    eb(st, out, cnt, ctx, bit)
                pref = (pref << 1) | bit
            NI = pref
            # ---- 2. miolo
            R = NI
            for i in range(49):
                if R == 0:
                    break
                k = INT_K[i]
                aa = abs(P[h - 1, w, k]) if tA else 0
                ll = abs(P[h, w - 1, k]) if tL else 0
                if tA and tL:
                    m = aa + ll
                elif tA:
                    m = 2 * aa
                elif tL:
                    m = 2 * ll
                else:
                    m = 0
                nbm = min(_bitlen(m), 9)
                ic = VIZ_CIMA[i]
                ie = VIZ_ESQ[i]
                if ic >= 0 or ie >= 0:
                    s = 0
                    if ic >= 0:
                        s += abs(P[h, w, INT_K[ic]])
                    if ie >= 0:
                        s += abs(P[h, w, INT_K[ie]])
                    ib = min(_bitlen(s), 6)
                else:
                    ib = 7
                if R == 49 - i:
                    nz = 1
                else:
                    ctx = o[F_IZ] + ((i * 9 + RB49[min(R, 49)]) * 10 + nbm) * 8 + ib
                    if decod:
                        nz = db(ds, inp, cnt, ctx)
                    else:
                        nz = 1 if P[h, w, k] != 0 else 0
                        eb(st, out, cnt, ctx, nz)
                if nz:
                    base = (i * 10 + nbm) * 8 + ib
                    sa = 0
                    sl = 0
                    if tA:
                        x = P[h - 1, w, k]
                        sa = 1 if x > 0 else (-1 if x < 0 else 0)
                    if tL:
                        x = P[h, w - 1, k]
                        sl = 1 if x > 0 else (-1 if x < 0 else 0)
                    cs = o[F_IS] + D_INT[i] * 9 + (sa + 1) * 3 + (sl + 1)
                    if decod:
                        a = _dec_val(ds, inp, cnt, o[F_IEXP], o[F_IM1], o[F_IM], base, 11)
                        neg = db(ds, inp, cnt, cs)
                        P[h, w, k] = -a if neg else a
                    else:
                        v = P[h, w, k]
                        _enc_val(st, out, cnt, o[F_IEXP], o[F_IM1], o[F_IM], base, 11, v)
                        eb(st, out, cnt, cs, 1 if v < 0 else 0)
                    R -= 1
            # ---- 3. bordas (coluna pela esquerda, linha por cima)
            niB = NI_TAB[min(NI, 49)]
            for n in range(64):
                Fd[n] = P[h, w, INVZ[n]] * Qn[n]
            if tL:
                for n in range(64):
                    Ld[n] = P[h, w - 1, INVZ[n]] * Qn[n]
            if tA:
                for n in range(64):
                    Ad[n] = P[h - 1, w, INVZ[n]] * Qn[n]
            for borda in range(2):
                tem = tL if borda == 0 else tA
                for pos in range(7):
                    u = pos + 1
                    k = COL_K[pos] if borda == 0 else ROW_K[pos]
                    pred = 0
                    if tem:
                        num = 0
                        if borda == 0:
                            for v in range(8):
                                num += Ld[u * 8 + v] * W7Q[v]
                            for v in range(1, 8):
                                num -= Fd[u * 8 + v] * W0Q[v]
                            pred = _rdiv(num, W0Q[0] * Qn[u * 8])
                        else:
                            for uu in range(8):
                                num += Ad[uu * 8 + u] * W7Q[uu]
                            for uu in range(1, 8):
                                num -= Fd[uu * 8 + u] * W0Q[uu]
                            pred = _rdiv(num, W0Q[0] * Qn[u])
                        pb = min(_bitlen(abs(pred)), 11)
                        sp = 1 if pred > 0 else (-1 if pred < 0 else 0)
                        viz = P[h, w - 1, k] if borda == 0 else P[h - 1, w, k]
                        nb2 = min(_bitlen(abs(viz)), 7)
                    else:
                        pb = 12
                        sp = 0
                        nb2 = 0
                    ajuste = pred if (resid and tem) else 0
                    cz = o[F_EZ] + (((borda * 7 + pos) * 13 + pb) * 8 + nb2) * 8 + niB
                    if decod:
                        nz = db(ds, inp, cnt, cz)
                    else:
                        X = P[h, w, k] - ajuste
                        nz = 1 if X != 0 else 0
                        eb(st, out, cnt, cz, nz)
                    X = 0
                    if nz:
                        base = ((borda * 7 + pos) * 13 + pb) * 8 + niB
                        cs = o[F_ES] + ((borda * 7 + pos) * 13 + pb) * 3 + (sp + 1)
                        if decod:
                            a = _dec_val(ds, inp, cnt, o[F_EEXP], o[F_EM1], o[F_EM], base, 11)
                            neg = db(ds, inp, cnt, cs)
                            X = -a if neg else a
                        else:
                            X = P[h, w, k] - ajuste
                            _enc_val(st, out, cnt, o[F_EEXP], o[F_EM1], o[F_EM], base, 11, X)
                            eb(st, out, cnt, cs, 1 if X < 0 else 0)
                    if decod:
                        P[h, w, k] = X + ajuste
                        nat = u * 8 if borda == 0 else u
                        Fd[nat] = P[h, w, k] * Qn[nat]
            # ---- 4. DC pelas bordas
            pdl = 0
            pdt = 0
            if tL:
                num = 0
                for v in range(8):
                    num += Ld[v] * W7Q[v]
                for v in range(1, 8):
                    num -= Fd[v] * W0Q[v]
                pdl = _rdiv(num, W0Q[0] * Qn[0])
            if tA:
                num = 0
                for uu in range(8):
                    num += Ad[uu * 8] * W7Q[uu]
                for uu in range(1, 8):
                    num -= Fd[uu * 8] * W0Q[uu]
                pdt = _rdiv(num, W0Q[0] * Qn[0])
            if tA and tL:
                pbor = _rdiv(pdl + pdt, 2)
                dl = P[h, w - 1, 0]
                da = P[h - 1, w, 0]
                dal = P[h - 1, w - 1, 0]
                mx = max(dl, da)
                mn = min(dl, da)
                if dal >= mx:
                    pmed = mn
                elif dal <= mn:
                    pmed = mx
                else:
                    pmed = dl + da - dal
                dis = min(_bitlen(abs(pbor - pmed)), 10)
            elif tL:
                pbor = pdl
                pmed = P[h, w - 1, 0]
                dis = 11
            elif tA:
                pbor = pdt
                pmed = P[h - 1, w, 0]
                dis = 11
            else:
                pbor = 0
                pmed = 0
                dis = 12
            if dcmode == 0:
                pr = pbor
            elif dcmode == 1:
                pr = pmed
            else:
                pr = _rdiv(pbor + pmed, 2)
            c0 = o[F_D0] + dis
            if decod:
                nz = db(ds, inp, cnt, c0)
                r = 0
                if nz:
                    a = _dec_val(ds, inp, cnt, o[F_DEXP], o[F_DM1], o[F_DM], dis, 13)
                    neg = db(ds, inp, cnt, o[F_DS] + dis)
                    r = -a if neg else a
                P[h, w, 0] = r + pr
            else:
                r = P[h, w, 0] - pr
                eb(st, out, cnt, c0, 1 if r != 0 else 0)
                if r:
                    _enc_val(st, out, cnt, o[F_DEXP], o[F_DM1], o[F_DM], dis, 13, r)
                    eb(st, out, cnt, o[F_DS] + dis, 1 if r < 0 else 0)


_TABS = (INT_K, COL_K, ROW_K, D_INT, VIZ_CIMA, VIZ_ESQ, RB49, NB_TAB, NI_TAB, INVZ, W0Q, W7Q)
_VAZIO_U8 = np.zeros(1, np.uint8)
_VAZIO_I = np.zeros(5, np.int64)


def codificar_planos(planos, cnt, tamanho_ref):
    """planos: lista de (P int32 (H,W,64), Q int64[64], classe, resid, dcmode). Devolve bytes."""
    st, out = novo_estado(tamanho_ref)
    for P, Q, cls, resid, dcmode in planos:
        _plano(np.ascontiguousarray(P, dtype=np.int32), np.asarray(Q, np.int64), cls * PASSO_CLASSE, resid, dcmode,
               0, st, out, _VAZIO_I, _VAZIO_U8, cnt, OFFS, *_TABS)
    return fechar(st, out)


def decodificar_planos(dados, formas, cnt):
    """formas: lista de ((H, W), Q, classe, resid, dcmode). Devolve lista de P."""
    ds, inp = novo_leitor(dados)
    res = []
    for (H, W), Q, cls, resid, dcmode in formas:
        P = np.zeros((H, W, 64), dtype=np.int32)
        _plano(P, np.asarray(Q, np.int64), cls * PASSO_CLASSE, resid, dcmode, 1, _VAZIO_I, _VAZIO_U8, ds, inp, cnt,
               OFFS, *_TABS)
        res.append(P)
    return res


# ------------------------------------------------------------------ Huffman baseline
@njit(cache=True)
def huff_dec_seg(d, si_ord, b_ord, ini, nblocos, dct, act, C, offb):
    """Decodifica um segmento de restart. C: (total_blocos, 64) int32. Devolve (status, pad)."""
    n = d.shape[0]
    acc = 0
    nb = 0
    p = 0
    ncs = dct.shape[0]
    pred = np.zeros(ncs, np.int64)
    for q in range(ini, ini + nblocos):
        si = si_ord[q]
        g = offb[si] + b_ord[q]
        # DC
        while nb < 16:
            acc = ((acc & ((1 << nb) - 1)) << 8) | (d[p] if p < n else 0xFF)
            p += 1
            nb += 8
        e = dct[si, (acc >> (nb - 16)) & 0xFFFF]
        if e == 0:
            return -1, 0
        nb -= e >> 8
        s = e & 0xFF
        if s:
            while nb < s:
                acc = ((acc & ((1 << nb) - 1)) << 8) | (d[p] if p < n else 0xFF)
                p += 1
                nb += 8
            v = (acc >> (nb - s)) & ((1 << s) - 1)
            nb -= s
            if v < (1 << (s - 1)):
                v -= (1 << s) - 1
            pred[si] += v
        C[g, 0] = pred[si]
        k = 1
        zrl = False
        while k < 64:
            while nb < 16:
                acc = ((acc & ((1 << nb) - 1)) << 8) | (d[p] if p < n else 0xFF)
                p += 1
                nb += 8
            e = act[si, (acc >> (nb - 16)) & 0xFFFF]
            if e == 0:
                return -2, 0
            nb -= e >> 8
            rs = e & 0xFF
            s = rs & 15
            if s == 0:
                if rs == 0xF0:
                    k += 16
                    zrl = True
                    continue
                if rs != 0 or zrl:
                    return -3, 0
                break
            k += rs >> 4
            if k > 63:
                return -4, 0
            while nb < s:
                acc = ((acc & ((1 << nb) - 1)) << 8) | (d[p] if p < n else 0xFF)
                p += 1
                nb += 8
            v = (acc >> (nb - s)) & ((1 << s) - 1)
            nb -= s
            if v < (1 << (s - 1)):
                v -= (1 << s) - 1
            C[g, k] = v
            k += 1
            zrl = False
        if zrl:
            return -5, 0
    usados = p * 8 - nb
    sobra = n * 8 - usados
    if sobra < 0 or sobra >= 8:
        return -6, 0
    if sobra == 0:
        return 0, 2
    bits = d[n - 1] & ((1 << sobra) - 1)
    if bits == (1 << sobra) - 1:
        return 0, 1
    if bits == 0:
        return 0, 0
    return -7, 0


@njit(cache=True)
def huff_enc_seg(si_ord, b_ord, ini, nblocos, dcc, dcl, acc_c, acl, C, offb, pad, out, pos):
    """Escreve um segmento de restart a partir dos coeficientes. Devolve a nova posição em out."""
    acc = 0
    nb = 0
    ncs = dcc.shape[0]
    pred = np.zeros(ncs, np.int64)
    for q in range(ini, ini + nblocos):
        si = si_ord[q]
        g = offb[si] + b_ord[q]
        dif = C[g, 0] - pred[si]
        pred[si] = C[g, 0]
        a = abs(dif)
        s = 0
        while a:
            a >>= 1
            s += 1
        codes0 = dcc[si, s]
        lens0 = dcl[si, s]
        # emite (code, len) seguidos dos bits do valor
        acc = (acc << lens0) | codes0
        nb += lens0
        if s:
            vb = (dif - 1) & ((1 << s) - 1) if dif < 0 else dif
            acc = (acc << s) | vb
            nb += s
        while nb >= 8:
            nb -= 8
            byte = (acc >> nb) & 0xFF
            out[pos] = byte
            pos += 1
            if byte == 0xFF:
                out[pos] = 0
                pos += 1
        acc &= (1 << nb) - 1
        ant = 0
        ultimo = 0
        for k in range(1, 64):
            v = C[g, k]
            if v == 0:
                continue
            run = k - ant - 1
            while run > 15:
                acc = (acc << acl[si, 0xF0]) | acc_c[si, 0xF0]
                nb += acl[si, 0xF0]
                run -= 16
                while nb >= 8:
                    nb -= 8
                    byte = (acc >> nb) & 0xFF
                    out[pos] = byte
                    pos += 1
                    if byte == 0xFF:
                        out[pos] = 0
                        pos += 1
                acc &= (1 << nb) - 1
            a = abs(v)
            s = 0
            while a:
                a >>= 1
                s += 1
            sym = (run << 4) | s
            acc = (acc << acl[si, sym]) | acc_c[si, sym]
            nb += acl[si, sym]
            vb = (v - 1) & ((1 << s) - 1) if v < 0 else v
            acc = (acc << s) | vb
            nb += s
            while nb >= 8:
                nb -= 8
                byte = (acc >> nb) & 0xFF
                out[pos] = byte
                pos += 1
                if byte == 0xFF:
                    out[pos] = 0
                    pos += 1
            acc &= (1 << nb) - 1
            ant = k
            ultimo = k
        if ultimo < 63:
            acc = (acc << acl[si, 0]) | acc_c[si, 0]
            nb += acl[si, 0]
            while nb >= 8:
                nb -= 8
                byte = (acc >> nb) & 0xFF
                out[pos] = byte
                pos += 1
                if byte == 0xFF:
                    out[pos] = 0
                    pos += 1
            acc &= (1 << nb) - 1
    if nb:
        sobra = 8 - nb
        byte = ((acc << sobra) | (((1 << sobra) - 1) if pad else 0)) & 0xFF
        out[pos] = byte
        pos += 1
        if byte == 0xFF:
            out[pos] = 0
            pos += 1
    return pos
