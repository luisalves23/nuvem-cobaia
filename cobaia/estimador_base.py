"""Modelo de contexto do .cobaia para coeficientes JPEG.

Ideia: "apagar o que dá para prever e guardar só a surpresa". Cada coeficiente vira uma série de
perguntas de sim/não (é zero? qual o tamanho? qual o sinal?). Cada pergunta usa como contexto o que o
leitor já sabe: os blocos vizinhos de cima e da esquerda, a posição no bloco e quantos coeficientes ainda
faltam. Um codificador aritmético adaptativo gasta -log2(p) bits por resposta.

O custo de um codificador aritmético adaptativo (estimador KT / Dirichlet) depende só das contagens de
cada contexto, não da ordem. Então dá para calcular o tamanho EXATO que o codificador vai produzir
(mais alguns bytes de finalização) sem rodar o codificador bit a bit. `aritmetico.py` prova isso
codificando e decodificando de verdade.
"""
import numpy as np
import math

_lg = np.vectorize(math.lgamma, otypes=[np.float64])


def gammaln(x):
    return _lg(np.asarray(x, dtype=np.float64))

LN2 = np.log(2.0)
EMAX_AC = 11
EMAX_DC = 13

# grupos de posição (zigzag 1..63 -> 0..7)
KC = np.array([0] * 3 + [1] * 3 + [2] * 4 + [3] * 5 + [4] * 6 + [5] * 7 + [6] * 8 + [7] * 27)[:63]
# baldes para "quantos nonzero restam"
RB = np.array([0, 0, 1, 2, 3, 4, 4, 5, 5, 5, 6, 6, 6, 6, 6] + [7] * 8 + [8] * 41)[:64]
NRB = 9
# baldes para a contagem prevista de nonzero do bloco (-1 = sem vizinho)
NB_TAB = np.array([0, 1, 2, 3, 4, 5, 5, 6, 6, 6, 7, 7, 7, 7, 8, 8, 8, 8, 8, 8]
                  + [9] * 8 + [10] * 12 + [11] * 24)[:64]
NNB = 13  # 12 baldes + "sem vizinho"


def bitlen(x):
    x = np.asarray(x, dtype=np.int64)
    out = np.zeros(x.shape, dtype=np.int64)
    m = x > 0
    out[m] = np.floor(np.log2(x[m])).astype(np.int64) + 1
    return out


def custo_kt(cont, alpha=0.5, prior=None):
    """Bits que um codificador aritmético adaptativo gasta, dadas as contagens (nctx, 2)."""
    a0 = alpha + (prior[:, 0] if prior is not None else 0.0)
    a1 = alpha + (prior[:, 1] if prior is not None else 0.0)
    n0, n1 = cont[:, 0], cont[:, 1]
    lp = (gammaln(n0 + a0) - gammaln(a0) + gammaln(n1 + a1) - gammaln(a1)
          - gammaln(n0 + n1 + a0 + a1) + gammaln(a0 + a1))
    return float(-lp.sum() / LN2)


class Contagens:
    """Acumula (contexto, bit) por família de decisões."""

    def __init__(self, gravar=False):
        self.fam = {}
        self.gravar = gravar
        self.reg = []

    def add(self, nome, nctx, ctx, bit):
        ctx = np.asarray(ctx, dtype=np.int64).ravel()
        bit = np.asarray(bit, dtype=np.int64).ravel()
        if self.gravar:
            self.reg.append((nome, nctx, ctx.copy(), bit.copy()))
        c = np.bincount(ctx * 2 + bit, minlength=nctx * 2).reshape(nctx, 2).astype(np.float64)
        if nome in self.fam and self.fam[nome].shape == c.shape:
            self.fam[nome] += c
        else:
            self.fam[nome] = c

    def bits(self, alpha=0.5, priores=None):
        tot = float(getattr(self, "extra_bits", 0))
        for nome, c in self.fam.items():
            pr = priores.get(nome) if priores else None
            tot += custo_kt(c, alpha, pr)
        return tot


def _vizinhos(X):
    """Acima, esquerda e acima-esquerda (zeros na borda) + máscaras de existência."""
    A = np.zeros_like(X)
    A[1:] = X[:-1]
    L = np.zeros_like(X)
    L[:, 1:] = X[:, :-1]
    AL = np.zeros_like(X)
    AL[1:, 1:] = X[:-1, :-1]
    H, W = X.shape[:2]
    temA = np.zeros((H, W), bool)
    temA[1:] = True
    temL = np.zeros((H, W), bool)
    temL[:, 1:] = True
    return A, L, AL, temA, temL


def _expandir(rep):
    """Para cada item i repetido rep[i] vezes, devolve o índice j = 1..rep[i] dentro dele."""
    tot = int(rep.sum())
    ini = np.repeat(np.cumsum(rep) - rep, rep)
    return np.arange(tot) - ini + 1


def contar_plano(C, classe, cont):
    """Registra todas as decisões de um plano de coeficientes (H, W, 64) em zigzag."""
    C = C.astype(np.int64)
    p = f"c{classe}_"
    A, L, AL, temA, temL = _vizinhos(C)

    # ---------- AC ----------
    Z = C[..., 1:]
    nz = Z != 0
    N = nz.sum(-1)
    NA, NL = A[..., 1:] != 0, L[..., 1:] != 0
    nA, nL = NA.sum(-1), NL.sum(-1)
    predN = np.where(temA & temL, (nA + nL + 1) // 2, np.where(temA, nA, np.where(temL, nL, -1)))
    bN = np.where(predN < 0, NNB - 1, NB_TAB[np.clip(predN, 0, 63)])
    for t in range(6):
        bit = (N >> (5 - t)) & 1
        no = (1 << t) | (N >> (6 - t))
        cont.add(p + "n", NNB * 64, bN * 64 + no, bit)

    aZ = np.abs(Z)
    m = np.where((temA & temL)[..., None], np.abs(A[..., 1:]) + np.abs(L[..., 1:]),
                 np.where(temA[..., None], 2 * np.abs(A[..., 1:]),
                          np.where(temL[..., None], 2 * np.abs(L[..., 1:]), 0)))
    nbm = np.minimum(bitlen(m), 10)
    R = np.flip(np.cumsum(np.flip(nz, -1), -1), -1)
    jj = np.arange(63)
    cod = (R > 0) & (R < (63 - jj))
    ctx = (jj * NRB + RB[np.minimum(R, 63)]) * 11 + nbm
    cont.add(p + "zero", 63 * NRB * 11, ctx[cod], nz[cod])

    hh, ww, kk = np.nonzero(nz)
    v = Z[hh, ww, kk]
    e = bitlen(np.abs(v))
    nb_nz = nbm[hh, ww, kk]
    rep = np.where(e < EMAX_AC, e, EMAX_AC - 1)
    j = _expandir(rep)
    er = np.repeat(e, rep)
    cont.add(p + "exp", 63 * 11 * EMAX_AC,
             (np.repeat(kk, rep) * 11 + np.repeat(nb_nz, rep)) * EMAX_AC + j, j < er)

    rep = np.maximum(e - 1, 0)
    if rep.sum():
        j = _expandir(rep)                     # 1 = bit logo abaixo do mais alto
        er = np.repeat(e, rep)
        b = er - 1 - j                         # posição do bit
        bit = (np.repeat(np.abs(v), rep) >> b) & 1
        topo = j == 1
        kc = np.repeat(KC[kk], rep)
        nbr = np.repeat(np.minimum(nb_nz, 7), rep)
        cont.add(p + "mant1", 8 * EMAX_AC * 8, ((kc * EMAX_AC + er) * 8 + nbr)[topo], bit[topo])
        cont.add(p + "mant", EMAX_AC * 16, (er * 16 + b)[~topo], bit[~topo])

    sA = np.sign(A[..., 1:])[hh, ww, kk] * temA[hh, ww]
    sL = np.sign(L[..., 1:])[hh, ww, kk] * temL[hh, ww]
    cont.add(p + "sinal", 8 * 9, KC[kk] * 9 + (sA + 1) * 3 + (sL + 1), v < 0)

    # ---------- DC ----------
    D = C[..., 0]
    Dl, Da, Dal = L[..., 0], A[..., 0], AL[..., 0]
    mx, mn = np.maximum(Dl, Da), np.minimum(Dl, Da)
    med = np.where(Dal >= mx, mn, np.where(Dal <= mn, mx, Dl + Da - Dal))
    P = np.where(temA & temL, med, np.where(temL, Dl, np.where(temA, Da, 0)))
    act = np.where(temA & temL, np.abs(Dl - Dal) + np.abs(Da - Dal), -1)
    ab = np.where(act < 0, 14, np.minimum(bitlen(act), 13))
    r = (D - P).ravel()
    ab = ab.ravel()
    cont.add(p + "dc0", 15, ab, r != 0)
    q = r != 0
    rv, abq = r[q], ab[q]
    e = bitlen(np.abs(rv))
    rep = np.where(e < EMAX_DC, e, EMAX_DC - 1)
    j = _expandir(rep)
    cont.add(p + "dcexp", 15 * EMAX_DC, np.repeat(abq, rep) * EMAX_DC + j, j < np.repeat(e, rep))
    rep = np.maximum(e - 1, 0)
    if rep.sum():
        j = _expandir(rep)
        er = np.repeat(e, rep)
        b = er - 1 - j
        bit = (np.repeat(np.abs(rv), rep) >> b) & 1
        cont.add(p + "dcmant", EMAX_DC * 16, er * 16 + b, bit)
    cont.add(p + "dcsinal", 15, abq, rv < 0)


def contar_jpeg(partes):
    """Contagens de todas as decisões de todos os scans de um arquivo (inclui JPEGs grudados)."""
    cont = Contagens()
    for d in partes:
        for tipo, x in d["itens"]:
            if tipo != "scan":
                continue
            for fi, C in x["coefs"]:
                contar_plano(C, 0 if fi == 0 else 1, cont)
    return cont
