"""Modelo v2 do .cobaia: previsão pela continuidade dos pixels entre blocos.

Ordem de codificação de cada bloco 8x8 (tudo que o leitor usa já foi decodificado antes):
  1. o "miolo" 7x7 (frequências u>=1 e v>=1), com contexto dos vizinhos e dos coeficientes já lidos
     do próprio bloco;
  2. a primeira coluna (u=1..7, v=0): prevista pela borda com o bloco da ESQUERDA. Os pixels dos dois
     lados da fronteira devem bater, e isso dá um valor esperado para cada coeficiente;
  3. a primeira linha (u=0, v=1..7): prevista pela borda com o bloco de CIMA;
  4. o DC: previsto pelas duas bordas.
O valor previsto vira contexto (tamanho e sinal esperados). Quem acerta a previsão gasta quase nada.
"""
import numpy as np

from .estimador_base import EMAX_AC, EMAX_DC, Contagens, _expandir, bitlen

ZZ = np.array([0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34,
               27, 20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37,
               44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63])
U, V = ZZ // 8, ZZ % 8
INV = np.argsort(ZZ)                     # natural -> zigzag
INT_K = np.array([k for k in range(1, 64) if U[k] >= 1 and V[k] >= 1])     # 49, em zigzag
COL_K = np.array(sorted([k for k in range(1, 64) if V[k] == 0], key=lambda k: U[k]))  # u=1..7
ROW_K = np.array(sorted([k for k in range(1, 64) if U[k] == 0], key=lambda k: V[k]))  # v=1..7

CF = np.array([1 / np.sqrt(2)] + [1.0] * 7)


def _w(x):
    return CF / 2 * np.cos((2 * x + 1) * np.arange(8) * np.pi / 16)


W0, W6, W7 = _w(0), _w(6), _w(7)

# miolo: diagonal, vizinhos dentro do bloco
D_INT = U[INT_K] + V[INT_K] - 2            # 0..12
_pos = {k: i for i, k in enumerate(INT_K)}
VIZ_CIMA = np.array([_pos.get(INV[(U[k] - 1) * 8 + V[k]], -1) if U[k] > 1 else -1 for k in INT_K])
VIZ_ESQ = np.array([_pos.get(INV[U[k] * 8 + V[k] - 1], -1) if V[k] > 1 else -1 for k in INT_K])
RB49 = np.minimum(np.array([0, 0, 1, 2, 3, 4, 4, 5, 5, 5, 6, 6, 6, 6, 6] + [7] * 8 + [8] * 27), 8)[:50]
NB_TAB = np.array([0, 1, 2, 3, 4, 5, 5, 6, 6, 6, 7, 7, 7, 7, 8, 8, 8, 8, 8, 8]
                  + [9] * 8 + [10] * 12 + [11] * 24)[:64]
LAMBDA = 0.0
NI_TAB = np.array([0, 1, 2, 3, 3, 4, 4, 4, 5, 5, 5, 5, 5] + [6] * 8 + [7] * 29)[:50]                               # extrapolação do gradiente na borda


def _desloc(X, dy, dx):
    Y = np.zeros_like(X)
    H, W = X.shape[:2]
    Y[dy:, dx:] = X[:H - dy, :W - dx]
    return Y


def _bits_valor(cont, nome, ctx_base, nctx_base, v, emax):
    """Tamanho (unário do expoente) + mantissa, para valores != 0."""
    e = bitlen(np.abs(v))
    rep = np.where(e < emax, e, emax - 1)
    j = _expandir(rep)
    cont.add(nome + "exp", nctx_base * emax, np.repeat(ctx_base, rep) * emax + j, j < np.repeat(e, rep))
    rep = np.maximum(e - 1, 0)
    if rep.sum():
        j = _expandir(rep)
        er = np.repeat(e, rep)
        b = er - 1 - j
        bit = (np.repeat(np.abs(v), rep) >> b) & 1
        topo = j == 1
        cont.add(nome + "m1", nctx_base * (emax + 1), (np.repeat(ctx_base, rep) * (emax + 1) + er)[topo], bit[topo])
        cont.add(nome + "m", (emax + 1) * 16, (er * 16 + b)[~topo], bit[~topo])


def contar_plano(C, Qz, classe, cont, lam=LAMBDA, residuo=False):
    C = C.astype(np.int64)
    H, W = C.shape[:2]
    p = f"c{classe}_"
    Qn = np.asarray(Qz, dtype=np.float64)[INV].reshape(8, 8) if Qz is not None else np.ones((8, 8))
    temA = np.zeros((H, W), bool)
    temA[1:] = True
    temL = np.zeros((H, W), bool)
    temL[:, 1:] = True
    A, L = _desloc(C, 1, 0), _desloc(C, 0, 1)

    # ---------- 1. miolo 7x7 ----------
    Zi = C[..., INT_K]
    nz = Zi != 0
    NI = nz.sum(-1)
    nA, nL = (A[..., INT_K] != 0).sum(-1), (L[..., INT_K] != 0).sum(-1)
    pN = np.where(temA & temL, (nA + nL + 1) // 2, np.where(temA, nA, np.where(temL, nL, -1)))
    bN = np.where(pN < 0, 12, NB_TAB[np.clip(pN, 0, 63)])
    for t in range(6):
        cont.add(p + "ni", 13 * 64, bN * 64 + ((1 << t) | (NI >> (6 - t))), (NI >> (5 - t)) & 1)

    aA, aL = np.abs(A[..., INT_K]), np.abs(L[..., INT_K])
    m = np.where((temA & temL)[..., None], aA + aL,
                 np.where(temA[..., None], 2 * aA, np.where(temL[..., None], 2 * aL, 0)))
    nbm = np.minimum(bitlen(m), 10)
    aZ = np.abs(Zi)
    intra = np.zeros_like(aZ)
    temI = (VIZ_CIMA >= 0) | (VIZ_ESQ >= 0)
    intra += np.where(VIZ_CIMA >= 0, aZ[..., np.maximum(VIZ_CIMA, 0)], 0)
    intra += np.where(VIZ_ESQ >= 0, aZ[..., np.maximum(VIZ_ESQ, 0)], 0)
    ib = np.where(temI, np.minimum(bitlen(intra), 6), 7)
    R = np.flip(np.cumsum(np.flip(nz, -1), -1), -1)
    ii = np.arange(49)
    cod = (R > 0) & (R < (49 - ii))
    nbm = np.minimum(nbm, 9)
    ib = np.minimum(ib, 6)
    ctx = ((ii * 9 + RB49[np.minimum(R, 49)]) * 10 + nbm) * 7 + ib
    cont.add(p + "iz", 49 * 9 * 10 * 7, ctx[cod], nz[cod])
    hh, ww, kk = np.nonzero(nz)
    v = Zi[hh, ww, kk]
    base = (kk * 10 + nbm[hh, ww, kk]) * 7 + ib[hh, ww, kk]
    _bits_valor(cont, p + "i", base, 49 * 10 * 7, v, EMAX_AC)
    sA = np.sign(A[..., INT_K])[hh, ww, kk] * temA[hh, ww]
    sL = np.sign(L[..., INT_K])[hh, ww, kk] * temL[hh, ww]
    cont.add(p + "is", 13 * 9, D_INT[kk] * 9 + (sA + 1) * 3 + (sL + 1), v < 0)

    # ---------- coeficientes em ordem natural, já desquantizados ----------
    Fn = C[..., INV].reshape(H, W, 8, 8).astype(np.float64) * Qn
    G, T = _desloc(Fn, 0, 1), _desloc(Fn, 1, 0)        # vizinho da esquerda e de cima

    # ---------- 2. primeira coluna (v=0, u=1..7), prevista pela esquerda ----------
    sG7 = np.einsum("hwuv,v->hwu", G, W7)
    sG6 = np.einsum("hwuv,v->hwu", G, W6)
    parteL = np.einsum("hwuv,v->hwu", Fn[..., 1:], W0[1:])
    predL = (sG7 + lam * (sG7 - sG6) - parteL) / W0[0]          # desquantizado, u=0..7
    # ---------- 3. primeira linha (u=0, v=1..7), prevista por cima ----------
    sT7 = np.einsum("hwuv,u->hwv", T, W7)
    sT6 = np.einsum("hwuv,u->hwv", T, W6)
    parteT = np.einsum("hwuv,u->hwv", Fn[:, :, 1:, :], W0[1:])
    predT = (sT7 + lam * (sT7 - sT6) - parteT) / W0[0]          # v=0..7

    for borda, ks, pred, tem, viz in ((0, COL_K, predL[..., 1:] / Qn[1:, 0], temL, L),
                                      (1, ROW_K, predT[..., 1:] / Qn[0, 1:], temA, A)):
        X = C[..., ks]
        if residuo:
            X = X - np.where(tem[..., None], np.rint(pred), 0).astype(np.int64)
        pb = np.where(tem[..., None], np.minimum(bitlen(np.rint(np.abs(pred))), 11), 12)
        sp = np.where(tem[..., None], np.sign(np.rint(pred)), 0).astype(np.int64)
        nb2 = np.minimum(bitlen(np.abs(viz[..., ks])), 7)
        pos = np.arange(7)
        niB = NI_TAB[np.minimum(NI, 49)][..., None]
        ctxz = (((borda * 7 + pos) * 13 + pb) * 8 + nb2) * 8 + niB
        cont.add(p + "ez", 2 * 7 * 13 * 8 * 8, ctxz, X != 0)
        hh, ww, kk = np.nonzero(X)
        v = X[hh, ww, kk]
        base = ((borda * 7 + kk) * 13 + pb[hh, ww, kk]) * 8 + niB[hh, ww, 0]
        _bits_valor(cont, p + "e", base, 2 * 7 * 13 * 8, v, EMAX_AC)
        bs = (borda * 7 + kk) * 13 + pb[hh, ww, kk]
        cont.add(p + "es", 2 * 7 * 13 * 3, bs * 3 + (sp[hh, ww, kk] + 1), v < 0)

    # ---------- 4. DC pelas duas bordas ----------
    D = C[..., 0]
    pdl = predL[..., 0] / Qn[0, 0]
    pdt = predT[..., 0] / Qn[0, 0]
    Dl, Da, Dal = L[..., 0], A[..., 0], _desloc(C, 1, 1)[..., 0]
    mx, mn = np.maximum(Dl, Da), np.minimum(Dl, Da)
    med = np.where(Dal >= mx, mn, np.where(Dal <= mn, mx, Dl + Da - Dal))
    pmed = np.where(temA & temL, med, np.where(temL, Dl, np.where(temA, Da, 0))).astype(np.float64)
    pbor = np.where(temA & temL, (pdl + pdt) / 2, np.where(temL, pdl, np.where(temA, pdt, 0)))
    melhor = None
    for nome_p, P in (("borda", pbor), ("med", pmed), ("mix", (pbor + pmed) / 2)):
        dis = np.where(temA & temL, np.minimum(bitlen(np.rint(np.abs(pbor - pmed))), 10),
                       np.where(temA | temL, 11, 12)).ravel()
        r = (D - np.rint(P).astype(np.int64)).ravel()
        c2 = Contagens(gravar=getattr(cont, "gravar", False))
        c2.add("d0", 13, dis, r != 0)
        q = r != 0
        _bits_valor(c2, "d", dis[q], 13, r[q], EMAX_DC)
        c2.add("ds", 13, dis[q], r[q] < 0)
        b = c2.bits()
        if melhor is None or b < melhor[0]:
            melhor = (b, c2)
    for nome, cnt in melhor[1].fam.items():
        cont.fam[p + nome] = cont.fam.get(p + nome, 0) + cnt
    for nome, nctx, cx, bt in melhor[1].reg:
        cont.reg.append((p + nome, nctx, cx, bt))
    cont.extra_bits = getattr(cont, "extra_bits", 0) + 2


def contar_jpeg(partes, lam=LAMBDA, residuo=False, gravar=False):
    cont = Contagens(gravar=gravar)
    for ij, d in enumerate(partes):
        for tipo, x in d["itens"]:
            if tipo != "scan":
                continue
            for fi, C in x["coefs"]:
                classe = (0 if fi == 0 else 1) + (2 if ij else 0)
                contar_plano(C, x["qt"].get(fi), classe, cont, lam, residuo)
    return cont


def contar_progressivo(d, lam=LAMBDA, residuo=False, gravar=False):
    """Mesmo modelo, aplicado aos coeficientes finais de um JPEG progressivo."""
    cont = Contagens(gravar=gravar)
    for fi, C in d["planos_finais"]:
        contar_plano(C, d["qt"].get(fi), 0 if fi == 0 else 1, cont, lam, residuo)
    return cont


def escolher_dc(C, Qz):
    """Escolhe o previsor de DC (0 borda, 1 mediana, 2 mistura) pelo custo estimado, só olhando o DC."""
    C = np.asarray(C, dtype=np.int64)
    H, W = C.shape[:2]
    Qn = np.asarray(Qz, dtype=np.float64)[INV].reshape(8, 8)
    temA = np.zeros((H, W), bool)
    temA[1:] = True
    temL = np.zeros((H, W), bool)
    temL[:, 1:] = True
    Fn = C[..., INV].reshape(H, W, 8, 8).astype(np.float64) * Qn
    G, T = _desloc(Fn, 0, 1), _desloc(Fn, 1, 0)
    pdl = (np.einsum("hwv,v->hw", G[:, :, 0, :], W7) - np.einsum("hwv,v->hw", Fn[:, :, 0, 1:], W0[1:])) / W0[0] / Qn[0, 0]
    pdt = (np.einsum("hwu,u->hw", T[:, :, :, 0], W7) - np.einsum("hwu,u->hw", Fn[:, :, 1:, 0], W0[1:])) / W0[0] / Qn[0, 0]
    D = C[..., 0]
    Dl, Da, Dal = _desloc(C, 0, 1)[..., 0], _desloc(C, 1, 0)[..., 0], _desloc(C, 1, 1)[..., 0]
    mx, mn = np.maximum(Dl, Da), np.minimum(Dl, Da)
    med = np.where(Dal >= mx, mn, np.where(Dal <= mn, mx, Dl + Da - Dal))
    pmed = np.where(temA & temL, med, np.where(temL, Dl, np.where(temA, Da, 0))).astype(np.float64)
    pbor = np.where(temA & temL, (pdl + pdt) / 2, np.where(temL, pdl, np.where(temA, pdt, 0)))
    dis = np.where(temA & temL, np.minimum(bitlen(np.rint(np.abs(pbor - pmed))), 10),
                   np.where(temA | temL, 11, 12)).ravel()
    melhor, custo = 2, None
    for modo, P in ((0, pbor), (1, pmed), (2, (pbor + pmed) / 2)):
        r = (D - np.rint(P).astype(np.int64)).ravel()
        c = Contagens()
        c.add("d0", 13, dis, r != 0)
        q = r != 0
        _bits_valor(c, "d", dis[q], 13, r[q], EMAX_DC)
        c.add("ds", 13, dis[q], r[q] < 0)
        b = c.bits()
        if custo is None or b < custo:
            melhor, custo = modo, b
    return melhor
