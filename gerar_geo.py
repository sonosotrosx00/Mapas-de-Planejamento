"""Gera a geometria real (lat/lon) de cada setor a partir dos próprios mapas do PDF,
para abrir no Google My Maps com o MESMO desenho do site/PDF.

Como funciona:
  1. Georreferencia cada página de mapa casando os nomes de rua impressos no PDF
     com a base de ruas (cache_cbl/ruas.js) e ajustando as linhas cinzas do PDF às ruas.
  2. Lê os pixels vermelhos (vias atendidas) e azuis (área do setor) do mapa em alta
     (site/mapas/...jpg) e converte para coordenadas.
     - Vias: segue a geometria das ruas da base onde o mapa está vermelho.
     - Área: contorno da mancha azul.
  3. Grava:
     - site/dados.js            -> acrescenta "geo" (centro e zoom) em cada setor
     - geo_setores.json         -> geometria completa (usada pelo gerar_site.py)
     - mymaps_pdf/*.kmz         -> arquivos para importar no Google My Maps
     - mymaps_pdf/mutirao_por_area/*.kmz -> o Mutirão separado por Área
     - mymaps_pdf/relatorio.csv -> qualidade do encaixe de cada setor

Uso:  python gerar_geo.py            (rode depois do gerar_site.py; depois rode gerar_site.py --data)
      python gerar_geo.py --nomes    (só grava o nome da rua de cada traço)
      python gerar_geo.py --so-kml   (só refaz os arquivos do My Maps)
Requer: pip install pymupdf pillow numpy scipy opencv-python-headless
"""
import csv, json, math, os, re, sys, unicodedata
from xml.sax.saxutils import escape

import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image
from scipy.spatial import cKDTree

from corrigir_vias import NOMES_ERRADOS_NA_ORIGEM

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(ROOT, "site")
SAIDA = os.path.join(ROOT, "mymaps_pdf")
OPS = [
    ("domiciliar", "Mapa Coleta - Operação.pdf", "Coleta Domiciliar"),
    ("mutirao", "Mapa Mutirão - Operação.pdf", "Mutirão"),
    ("varricao", "Mapa Coleta - Varrição.pdf", "Varrição"),
]
SO = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--so=")]   # ex.: --so=01.65 (teste)
SO = SO[0].split(",") if SO else []
ESCALA_IMG = 4.0          # os JPG são renderizados a 4 px por ponto do PDF
LIMITE_MAPA_Y = 563.0     # abaixo disso é a tarja de informações (pt)

LAT0 = -1.40
KX = 111320 * math.cos(math.radians(LAT0))
KY = 110574.0


def chave(s):
    s = unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def amostrar(pts, passo):
    out = []
    for a, b in zip(pts[:-1], pts[1:]):
        L = float(np.hypot(*(b - a)))
        n = max(1, int(L / passo))
        t = np.linspace(0, 1, n, endpoint=False)[:, None]
        out.append(a + (b - a) * t)
    out.append(pts[-1:])
    return np.vstack(out)


# Shape de ruas usado hoje pela operação (mesmas ruas e nomes do fundo dos mapas em PDF)
SHAPE_RUAS = os.path.join(ROOT, "v3_Mapa_Belem_v06_10_2026", "v3_Mapa_Belem_v06_10_2026", "v3_Mapa_Belem_v06_10_2026")


def ler_shape_ruas():
    """Lê o shapefile de ruas (só o nome e a linha). Devolve (nomes, [(índice do nome, pontos em metros)])."""
    import struct
    with open(SHAPE_RUAS + ".dbf", "rb") as d:
        hd = d.read(32)
        n = struct.unpack("<I", hd[4:8])[0]
        hl, rl = struct.unpack("<HH", hd[8:12])
        campos, pos = [], 1
        while True:
            c = d.read(32)
            if c[0] == 0x0D:
                break
            campos.append((c[:11].split(b"\x00")[0].decode("latin1"), pos, c[16]))
            pos += c[16]
        _, p0, ln = next(c for c in campos if c[0] == "name")
        d.seek(hl)
        nomes_reg = []
        for _ in range(n):
            r = d.read(rl)
            nomes_reg.append(r[p0:p0 + ln].decode("utf-8", "replace").strip())
    s = open(SHAPE_RUAS + ".shp", "rb").read()
    nomes, idx, segs = [], {}, []
    pos, k = 100, 0
    while pos < len(s):
        _, ln = struct.unpack(">ii", s[pos:pos + 8])
        c = s[pos + 8:pos + 8 + ln * 2]
        pos += 8 + ln * 2
        nome = nomes_reg[k]; k += 1
        nome = NOMES_ERRADOS_NA_ORIGEM.get(nome, nome)        # nome errado no shape (ver corrigir_vias.py)
        if struct.unpack("<i", c[:4])[0] == 0 or not nome:
            continue
        npart, npt = struct.unpack("<ii", c[36:44])
        partes = struct.unpack(f"<{npart}i", c[44:44 + 4 * npart])
        pts = np.frombuffer(c[44 + 4 * npart:44 + 4 * npart + 16 * npt], "<f8").reshape(-1, 2)
        if nome not in idx:
            idx[nome] = len(nomes); nomes.append(nome)
        for a, b in zip(partes, list(partes[1:]) + [npt]):
            if b - a >= 2:
                segs.append((idx[nome], np.column_stack([pts[a:b, 0] * KX, pts[a:b, 1] * KY])))
    return nomes, segs


class Base:
    """Base de ruas (cache_cbl/ruas.js) em metros locais."""

    def __init__(self, shape=None):
        # padrão: o shape de ruas da operação (mesmas ruas e nomes do fundo dos PDFs);
        # BASE_RUAS=cbl usa a base antiga (cache_cbl/ruas.js), só para comparação
        if shape is None:
            shape = os.environ.get("BASE_RUAS", "shape") != "cbl" and os.path.exists(SHAPE_RUAS + ".shp")
        if shape:
            self.nomes_originais, self.segs = ler_shape_ruas()
            self.nomes = [chave(n) for n in self.nomes_originais]
        else:
            s = open(os.path.join(ROOT, "cache_cbl", "ruas.js"), encoding="utf-8").read()
            d = json.loads(s[s.index("{"):s.rindex("}") + 1])
            self.nomes = [chave(n) for n in d["n"]]
            self.nomes_originais = d["n"]
            self.segs = []
            for a in d["s"]:
                y, x = a[1], a[2]
                pts = [(x / 1e5 * KX, y / 1e5 * KY)]
                for k in range(3, len(a), 2):
                    y += a[k]; x += a[k + 1]
                    pts.append((x / 1e5 * KX, y / 1e5 * KY))
                self.segs.append((a[0], np.array(pts)))
        por_nome, todos, dono = {}, [], []
        for i, (ni, pts) in enumerate(self.segs):
            por_nome.setdefault(self.nomes[ni], []).append(amostrar(pts, 8.0))
            sp = amostrar(pts, 2.0)
            todos.append(sp); dono.append(np.full(len(sp), i))
        self.por_nome = {k: np.vstack(v) for k, v in por_nome.items()}
        self.peso_nome = {}
        for k, P in self.por_nome.items():
            celulas = set(map(tuple, np.floor(P / 400).astype(int)))
            grupos, vistos = 0, set()
            for c in celulas:
                if c in vistos:
                    continue
                grupos += 1
                pilha = [c]
                while pilha:
                    x = pilha.pop()
                    if x in vistos:
                        continue
                    vistos.add(x)
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            v = (x[0] + dx, x[1] + dy)
                            if v in celulas and v not in vistos:
                                pilha.append(v)
            self.peso_nome[k] = 1.0 / grupos
        self.pts = np.vstack(todos)
        self.dono = np.concatenate(dono)
        dirs = []
        for sp in todos:                     # direção da rua em cada ponto (para não grudar na rua que cruza)
            d = np.gradient(sp, axis=0) if len(sp) > 1 else np.array([[1.0, 0.0]])
            n = np.hypot(d[:, 0], d[:, 1])[:, None]
            dirs.append(d / np.where(n == 0, 1, n))
        self.dir = np.vstack(dirs)
        self.arvore = cKDTree(self.pts)


def rotulos(page):
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            t = "".join(s["text"] for s in l["spans"]).strip()
            x0, y0, x1, y1 = l["bbox"]
            if len(t) >= 6 and y1 < LIMITE_MAPA_Y:
                out.append((chave(t), ((x0 + x1) / 2, (y0 + y1) / 2)))
    return out


def linhas_cinza(page):
    am = []
    for d in page.get_drawings():
        c = d.get("color")
        # cinza das ruas do fundo: 0,38 (domiciliar/mutirão) ou 0,48 (varrição)
        if not c or abs(c[0] - c[1]) > 0.01 or abs(c[1] - c[2]) > 0.01 or not (0.35 <= c[0] <= 0.5):
            continue
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
            elif it[0] == "c":
                a, b = it[1], it[4]
            else:
                continue
            L = math.hypot(b.x - a.x, b.y - a.y)
            n = max(1, int(L / 1.5))
            for k in range(n + 1):
                t = k / n
                am.append((a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t))
    return np.array(am)


def escala_da_barra(page):
    """Metros por ponto, lidos da barra de escala de 100 m no canto do mapa."""
    for d in page.get_drawings():
        c, r = d.get("color"), d["rect"]
        if c and abs(c[0] - 0.027) < 0.02 and abs(c[2] - 0.47) < 0.03 and 545 < r.y0 < 556 and r.x0 < 30 and r.width > 3:
            return 100.0 / r.width
    return None


def ajustar(G, base, s, tx, ty):
    """Refina (escala, deslocamento) encaixando as linhas cinzas do PDF nas ruas da base."""
    for lim in (60, 30, 15, 8, 5, 5, 5):
        W = np.column_stack([s * G[:, 0] + tx, -s * G[:, 1] + ty])
        d, idx = base.arvore.query(W)
        ok = d < lim
        n = int(ok.sum())
        if n < 50:
            return None
        M = np.vstack([np.column_stack([G[ok, 0], np.ones(n), np.zeros(n)]),
                       np.column_stack([-G[ok, 1], np.zeros(n), np.ones(n)])])
        alvo = np.concatenate([base.pts[idx[ok], 0], base.pts[idx[ok], 1]])
        s, tx, ty = np.linalg.lstsq(M, alvo, rcond=None)[0]
    W = np.column_stack([s * G[:, 0] + tx, -s * G[:, 1] + ty])
    d, _ = base.arvore.query(W)
    return float(s), float(tx), float(ty), float((d < 4).mean())


def refinar_deslocamento(G, base, s, tx, ty, raio=320, passo=20):
    """Em bairro de quadras iguais o encaixe pode parar uma quadra ao lado. Procura em volta
    o deslocamento em que as linhas cinzas do PDF ficam mais em cima das ruas (mediana da distância)."""
    rng = np.random.default_rng(0)
    A = G[rng.choice(len(G), min(len(G), 1500), replace=False)]
    W = np.column_stack([s * A[:, 0] + tx, -s * A[:, 1] + ty])
    melhor = (float(np.median(base.arvore.query(W)[0])), 0.0, 0.0)
    for _ in range(2):
        r = raio if _ == 0 else passo
        p = passo if _ == 0 else 4
        cx, cy = melhor[1], melhor[2]
        for dx in np.arange(cx - r, cx + r + 0.1, p):
            for dy in np.arange(cy - r, cy + r + 0.1, p):
                v = float(np.median(base.arvore.query(W + [dx, dy], distance_upper_bound=200)[0]))
                if v < melhor[0]:
                    melhor = (v, float(dx), float(dy))
    return tx + melhor[1], ty + melhor[2], melhor[0]


def afim_de(s, tx, ty):
    return np.array([[s, 0.0, tx], [0.0, -s, ty]])


def p2w(T, x, y):
    """Ponto do PDF (pt) -> mundo (m), usando o encaixe afim (corrige escala diferente em x e y)."""
    A = T[6] if len(T) > 6 else afim_de(*T[:3])
    x = np.asarray(x, float); y = np.asarray(y, float)
    return A[0, 0] * x + A[0, 1] * y + A[0, 2], A[1, 0] * x + A[1, 1] * y + A[1, 2]


def w2p(T, X, Y):
    """Mundo (m) -> ponto do PDF (pt)."""
    A = T[6] if len(T) > 6 else afim_de(*T[:3])
    M = np.linalg.inv(A[:, :2])
    X = np.asarray(X, float) - A[0, 2]; Y = np.asarray(Y, float) - A[1, 2]
    return M[0, 0] * X + M[0, 1] * Y, M[1, 0] * X + M[1, 1] * Y


def ajustar_afim(G, base, A):
    """Refina o encaixe permitindo escala diferente em x e y (e giro): o mapa do PDF não tem a mesma
    escala nas duas direções (~0,7%), o que dá dezenas de metros de erro nas bordas da página."""
    H = np.column_stack([G, np.ones(len(G))])
    for lim in (25, 15, 10, 8, 6, 5, 5, 5):
        W = H @ A.T
        d, idx = base.arvore.query(W)
        ok = d < lim
        if ok.sum() < 50:
            break
        A = np.linalg.lstsq(H[ok], base.pts[idx[ok]], rcond=None)[0].T
    W = H @ A.T
    return A, float(np.median(base.arvore.query(W)[0]))


def busca_fina(G, base, A0, raio=200, escala=0.03):
    """Procura em volta do encaixe a escala e a posição em que as ruas cinzas do PDF caem em cima das
    ruas reais (a barra de escala do PDF é curta e pode errar ~1-2%). Grossa e depois fina."""
    rng = np.random.default_rng(0)
    S = G[rng.choice(len(G), min(len(G), 2000), replace=False)]
    H = np.column_stack([S, np.ones(len(S))])
    c = np.array([420.0, 280.0, 1.0])
    centro = A0 @ c
    def nota(A):
        return float(np.median(base.arvore.query(H @ A.T, distance_upper_bound=150)[0]))
    melhor = (nota(A0), A0)
    for ks, passos, r in ((np.linspace(1 - escala, 1 + escala, 9), 20, raio), (None, 4, 24)):
        base_A = melhor[1]
        cen = base_A @ c
        lista_k = ks if ks is not None else np.linspace(0.996, 1.004, 5)
        for k in lista_k:
            for dx in np.arange(-r, r + 0.1, passos):
                for dy in np.arange(-r, r + 0.1, passos):
                    A = base_A.copy(); A[:, :2] *= k
                    A[:, 2] += cen - A @ c + [dx, dy]
                    v = nota(A)
                    if v < melhor[0]:
                        melhor = (v, A)
    return melhor[1]


def mediana_cinza(G, base, s, tx, ty):
    W = np.column_stack([s * G[:, 0] + tx, -s * G[:, 1] + ty])
    return float(np.median(base.arvore.query(W)[0]))


def conferir_rotulos(rots, base, s, tx, ty):
    """Fração dos nomes de rua do mapa que caem a menos de 25 m da rua de mesmo nome."""
    bons = 0
    for n, (px, py) in rots:
        P = np.array([s * px + tx, -s * py + ty])
        if np.min(np.hypot(*(base.por_nome[n] - P).T)) < 25:
            bons += 1
    return bons / max(1, len(rots))


def georref(page, base):
    """Devolve (s, tx, ty, encaixe, rotulos_ok): mundo = (s*x + tx, -s*y + ty), x/y em pontos do PDF."""
    rots = [(n, p) for n, p in rotulos(page) if n in base.por_nome]
    G = linhas_cinza(page)
    if len(rots) < 3 or len(G) < 50:
        return None
    s0 = escala_da_barra(page)
    escalas = s0 * np.linspace(0.96, 1.04, 9) if s0 else np.exp(np.linspace(math.log(0.6), math.log(30), 220))
    candidatos = []
    for s in escalas:
        votos = {}
        for n, (px, py) in rots:
            T = base.por_nome[n] - np.array([s * px, -s * py])
            for bx, by in np.unique(np.floor(T / 30).astype(np.int64), axis=0):
                votos.setdefault((int(bx), int(by)), set()).add(n)
        for k, v in votos.items():
            peso = sum(base.peso_nome[n] for n in v)
            candidatos.append((peso, float(s), (k[0] + .5) * 30, (k[1] + .5) * 30))
    candidatos.sort(reverse=True)
    escolhidos = []
    for c in candidatos:
        if all(abs(c[2] - e[2]) > 90 or abs(c[3] - e[3]) > 90 for e in escolhidos):
            escolhidos.append(c)
        if len(escolhidos) >= 12:
            break
    melhor = None
    for _, s, tx, ty in escolhidos:
        r = ajustar(G, base, s, tx, ty)
        if r and (s0 is None or abs(r[0] / s0 - 1) < 0.08):
            nota = r[3] + conferir_rotulos(rots, base, *r[:3])
            if not melhor or nota > melhor[0]:
                melhor = (nota, r)
    if not melhor:
        return None
    s, tx, ty, enc = melhor[1]
    # confere se não ficou uma quadra ao lado
    m0 = mediana_cinza(G, base, s, tx, ty)
    r = None
    if m0 > 4:
        tx2, ty2, _ = refinar_deslocamento(G, base, s, tx, ty)
        r = ajustar(G, base, s, tx2, ty2)
    if r and (s0 is None or abs(r[0] / s0 - 1) < 0.08):
        m1 = mediana_cinza(G, base, *r[:3])
        if m1 < m0 * 0.8 and m1 <= 8:     # só troca se cair mesmo em cima das ruas
            s, tx, ty, enc = r
    med = mediana_cinza(G, base, s, tx, ty)
    A = afim_de(s, tx, ty)
    A2, med2 = ajustar_afim(G, base, A)
    if med2 > 3:                                       # ainda não encaixou: busca escala/posição mais fina
        A3, med3 = ajustar_afim(G, base, busca_fina(G, base, A))
        if med3 < med2:
            A2, med2 = A3, med3
    if med2 < med and abs(np.hypot(*A2[:, 0]) / s - 1) < 0.05 and abs(np.hypot(*A2[:, 1]) / s - 1) < 0.05:
        A, med = A2, med2
    return s, tx, ty, enc, conferir_rotulos(rots, base, s, tx, ty), med, A


def latlon(X, Y):
    return round(float(Y) / KY, 6), round(float(X) / KX, 6)


def mascaras(jpg):
    a = np.asarray(Image.open(jpg).convert("RGB")).astype(np.int16)
    R, G, B = a[..., 0], a[..., 1], a[..., 2]
    corte = int(LIMITE_MAPA_Y * ESCALA_IMG)
    vermelho = (R - G > 30) & (R - B > 8) & (R > 150)
    azul = (B - R > 25) & (B > 190) & (R > 120)
    vermelho[corte:] = False
    azul[corte:] = False
    return vermelho.astype(np.uint8), azul.astype(np.uint8)


def afinar(m):
    """Esqueleto de 1 pixel (Zhang-Suen) de uma máscara 0/1."""
    m = (m > 0).astype(np.uint8)
    m = np.pad(m, 1)
    while True:
        mudou = False
        for passo in (0, 1):
            P = [np.roll(np.roll(m, -dy, 0), -dx, 1) for dy, dx in
                 ((-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1))]
            B = sum(P)
            A = sum(((P[i] == 0) & (P[(i + 1) % 8] == 1)).astype(np.uint8) for i in range(8))
            if passo == 0:
                c = (P[0] * P[2] * P[4] == 0) & (P[2] * P[4] * P[6] == 0)
            else:
                c = (P[0] * P[2] * P[6] == 0) & (P[0] * P[4] * P[6] == 0)
            tira = (m == 1) & (B >= 2) & (B <= 6) & (A == 1) & c
            if tira.any():
                m[tira] = 0
                mudou = True
        if not mudou:
            return m[1:-1, 1:-1]


def tracar(esq, min_px=40):
    """Transforma o esqueleto em linhas (lista de arrays de pixels x,y)."""
    ys, xs = np.nonzero(esq)
    pts = set(zip(xs.tolist(), ys.tolist()))
    viz = lambda p: [(p[0] + dx, p[1] + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                     if (dx or dy) and (p[0] + dx, p[1] + dy) in pts]
    grau = {p: len(viz(p)) for p in pts}
    usados = set()
    linhas = []
    inicios = [p for p in pts if grau[p] != 2] + list(pts)
    for p0 in inicios:
        for q in viz(p0):
            if (p0, q) in usados:
                continue
            cam = [p0, q]
            usados.add((p0, q)); usados.add((q, p0))
            ant, at = p0, q
            while grau.get(at) == 2:
                prox = [r for r in viz(at) if r != ant and (at, r) not in usados]
                if not prox:
                    break
                usados.add((at, prox[0])); usados.add((prox[0], at))
                ant, at = at, prox[0]
                cam.append(at)
            if len(cam) >= min_px:
                linhas.append(np.array(cam, dtype=np.float32))
    return linhas


def camada_vermelha(doc, page):
    """A camada das vias atendidas vem no PDF como uma imagem própria (vermelho sobre fundo transparente),
    sem nomes de rua nem casas por cima. Devolve (máscara 0/1, retângulo da imagem na página em pontos)."""
    melhor = None
    for im in page.get_images(full=True):
        x, sm = im[0], im[1]
        if im[2] < 500 or not sm:
            continue
        pix, msk = fitz.Pixmap(doc, x), fitz.Pixmap(doc, sm)
        a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.stride)[:, :pix.w * pix.n].reshape(pix.h, pix.w, pix.n)
        al = np.frombuffer(msk.samples, np.uint8).reshape(msk.h, msk.stride)[:, :msk.w]
        if al.shape != a.shape[:2]:
            al = cv2.resize(al, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_NEAREST)
        op = al > 100
        if op.sum() < 200:
            continue
        R, G, B = (a[..., k].astype(int) for k in range(3))
        red = op & (R - G > 80) & (R - B > 80)
        if red.sum() / op.sum() > 0.8 and op.mean() < 0.25 and (not melhor or red.sum() > melhor[0].sum()):
            rect = (page.get_image_rects(x) or [fitz.Rect(i["bbox"]) for i in page.get_image_info() if i["width"] > 500]
                    or [fitz.Rect(0.4, 0.4, 840.9, 565.1)])[0]
            melhor = (red.astype(np.uint8), rect)
    return melhor


# Varrição: as vias atendidas vêm no PDF como traços vetoriais (um traço por via da tabela).
# Azul = varrição dos dois lados ("AMBOS OS LADOS"); vermelho = só a sarjeta ("SARJETA DA CALÇADA").
COR_AMBOS = (0.035, 0.227, 0.604)
COR_SARJETA = (1.0, 0.2, 0.2)


def tracos_varricao(page, T):
    """Traços das vias no mapa (fora da tarja da legenda), já em metros: [(tipo 'a'/'s', pontos)]."""
    out = []
    for d in page.get_drawings():
        c = d.get("color")
        if d.get("type") != "s" or not c or d["rect"].y0 > LIMITE_MAPA_Y or abs((d.get("width") or 0) - 1.42) > 0.05:
            continue
        if max(abs(a - b) for a, b in zip(c, COR_AMBOS)) < 0.02:
            tipo = "a"
        elif max(abs(a - b) for a, b in zip(c, COR_SARJETA)) < 0.02:
            tipo = "s"
        else:
            continue
        pts = []
        for it in d["items"]:
            if it[0] == "l":
                q = [it[1], it[2]]
            elif it[0] == "c":                       # curva: amostra a Bézier
                p0, p1, p2, p3 = it[1:5]
                q = [fitz.Point(*(((1 - t) ** 3) * np.array(p0) + 3 * ((1 - t) ** 2) * t * np.array(p1) +
                                  3 * (1 - t) * t * t * np.array(p2) + (t ** 3) * np.array(p3))) for t in np.linspace(0, 1, 9)]
            else:
                continue
            for p in q:
                if not pts or abs(pts[-1][0] - p.x) > 1e-6 or abs(pts[-1][1] - p.y) > 1e-6:
                    pts.append((p.x, p.y))
        if len(pts) >= 2:
            P = np.array(pts)
            X, Y = p2w(T, P[:, 0], P[:, 1])
            out.append((tipo, np.column_stack([X, Y])))
    return out


def ligar_tracos(tracos, vias, base):
    """Qual traço é qual via da tabela: pelo nome da rua embaixo do traço (shape de ruas) e pelas ruas do
    trecho inicial/final nas pontas. Cada traço é uma via. Devolve {índice da via: índice do traço}."""
    from scipy.optimize import linear_sum_assignment
    from mapear_vias import mesma, FIM
    nome_pt = np.array([base.segs[d][0] for d in base.dono])
    def nomes_perto(P, r=12.0):
        S = amostrar(P, 2.0)
        d = np.gradient(S, axis=0); d = d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        out = []
        for k, viz in enumerate(base.arvore.query_ball_point(S, r)):
            ns = set(nome_pt[j] for j in viz if abs(float(np.dot(d[k], base.dir[j]))) > 0.8)
            out.append(ns)
        return out
    def ref(nome, P):
        if not nome or chave(nome) in FIM:
            return None
        c = P.mean(0)
        sel = base.arvore.query_ball_point(c, float(np.hypot(*(P - c).T).max()) + 300)
        ids = set(nome_pt[j] for j in sel)
        ok = [i for i in ids if mesma(nome, base.nomes_originais[i])]
        if not ok:
            return None
        pts = np.array([base.pts[j] for j in sel if nome_pt[j] in ok])
        return cKDTree(pts)
    tipo_via = ["s" if "SARJETA" in (v[3] if len(v) > 3 else "").upper() else "a" for v in vias]
    nt, nv = len(tracos), len(vias)
    nota = np.full((nv, nt), -1e6)
    cache_nomes = [nomes_perto(P) for _, P in tracos]
    for i, v in enumerate(vias):
        nome, ini, fim = (list(v) + ["", "", ""])[:3]
        for k, (tipo, P) in enumerate(tracos):
            if tipo != tipo_via[i]:
                continue
            ns = cache_nomes[k]
            f_nome = float(np.mean([any(mesma(nome, base.nomes_originais[n]) for n in s) for s in ns])) if ns else 0.0
            pontas = 0.0
            ra, rb = ref(ini, P), ref(fim, P)
            for a, b in ((P[0], P[-1]), (P[-1], P[0])):
                pa = ra is not None and ra.query(a)[0] < 25
                pb = rb is not None and rb.query(b)[0] < 25
                pontas = max(pontas, pa + pb)
            nota[i, k] = 2.0 * f_nome + 0.5 * pontas
    linhas, cols = linear_sum_assignment(-nota)
    res = {}
    for i, k in zip(linhas, cols):
        if nota[i, k] > 0:
            res[i] = k
    # o que sobrou sem nota (nome e pontas não conferem): se for o único traço e a única via que
    # faltam daquele tipo, um é o outro (cada traço é exatamente uma via)
    for tipo in ("a", "s"):
        sv = [i for i in range(nv) if tipo_via[i] == tipo and i not in res]
        st = [k for k in range(nt) if tracos[k][0] == tipo and k not in res.values()]
        if len(sv) == 1 and len(st) == 1:
            res[sv[0]] = st[0]
    return res, nota


def tracar_grafo(esq):
    """Como tracar(), mas sem os "degraus" do esqueleto: a ligação na diagonal só vale quando não há
    caminho em L pelos vizinhos de lado. Assim só cruzamento de verdade vira nó."""
    ys, xs = np.nonzero(esq)
    pts = set(zip(xs.tolist(), ys.tolist()))
    def viz(p):
        x, y = p
        lado = [(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)) if (x + dx, y + dy) in pts]
        diag = [(x + dx, y + dy) for dx in (-1, 1) for dy in (-1, 1)
                if (x + dx, y + dy) in pts and (x + dx, y) not in pts and (x, y + dy) not in pts]
        return lado + diag
    V = {p: viz(p) for p in pts}
    grau = {p: len(v) for p, v in V.items()}
    usados, linhas = set(), []
    for p0 in [p for p in pts if grau[p] != 2] + list(pts):
        for q in V[p0]:
            if (p0, q) in usados:
                continue
            cam = [p0, q]
            usados.add((p0, q)); usados.add((q, p0))
            ant, at = p0, q
            while grau.get(at) == 2:
                prox = [r for r in V[at] if r != ant and (at, r) not in usados]
                if not prox:
                    break
                usados.add((at, prox[0])); usados.add((prox[0], at))
                ant, at = at, prox[0]
                cam.append(at)
            linhas.append(np.array(cam, dtype=np.float32))
    return linhas, grau


def emendar(linhas, raio=4.0, ang_max=50):
    """Junta os pedaços que continuam a mesma rua (pontas próximas e na mesma direção)."""
    linhas = [np.asarray(L, float) for L in linhas]
    def dir_saida(L, fim):
        P = L[::-1] if fim else L            # da ponta para dentro
        k = min(len(P) - 1, 8)
        v = P[0] - P[k]
        n = np.hypot(*v)
        return v / n if n else v
    mudou = True
    while mudou:
        mudou = False
        pontas = []
        for i, L in enumerate(linhas):
            if L is None:
                continue
            pontas.append((i, False, L[0])); pontas.append((i, True, L[-1]))
        if not pontas:
            break
        arv = cKDTree(np.array([p[2] for p in pontas]))
        usados = set()
        for a, b in sorted(arv.query_pairs(raio)):
            ia, fa, _ = pontas[a]; ib, fb, _ = pontas[b]
            if ia == ib or ia in usados or ib in usados:
                continue
            da, db = dir_saida(linhas[ia], fa), dir_saida(linhas[ib], fb)
            # as duas pontas "saem" em sentidos opostos quando a rua continua reto
            if np.dot(da, -db) < math.cos(math.radians(ang_max)):
                continue
            # só emenda se ninguém mais disputa essa ponta (senão é cruzamento de verdade)
            A = linhas[ia] if fa else linhas[ia][::-1]
            B = linhas[ib][::-1] if fb else linhas[ib]
            linhas[ia] = np.vstack([A, B]); linhas[ib] = None
            usados.add(ia); usados.add(ib); mudou = True
        linhas = [L for L in linhas if L is not None]
    return linhas


def alisar(P, n):
    """Média móvel de n pontos (mantém as pontas no lugar)."""
    if n < 3 or len(P) < n:
        return P
    k = np.ones(n) / n
    pad = n // 2
    Q = np.vstack([np.repeat(P[:1], pad, 0), P, np.repeat(P[-1:], pad, 0)])
    R = np.column_stack([np.convolve(Q[:, 0], k, "valid"), np.convolve(Q[:, 1], k, "valid")])
    R[0], R[-1] = P[0], P[-1]
    return R


def encaixar_nas_ruas(linhas, base, tol, ang=30, larg=0):
    """Põe cada trecho do traço do PDF em cima da rua de verdade que corre junto (mesma direção, até 'tol' m).
    Onde não há rua na base (rua nova), fica o traço do PDF."""
    cosmax = math.cos(math.radians(ang))
    out = []
    for L in linhas:
        if len(L) < 2:
            continue
        P = amostrar(np.asarray(L, float), 4.0)
        P = alisar(P, max(3, int(larg / 6) | 1))         # tira o "degrau" dos pixels do PDF
        d = np.gradient(P, axis=0)
        d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        dist, idx = base.arvore.query(P, k=48, distance_upper_bound=tol)
        Q = P.copy()
        preso = np.zeros(len(P), bool)
        ant = None
        for i in range(len(P)):
            melhor = None
            for dd, j in zip(dist[i], idx[i]):
                if not np.isfinite(dd):
                    break
                if abs(float(np.dot(base.dir[j], d[i]))) < cosmax:
                    continue
                # continuidade: fica na mesma pista/rua do ponto anterior (avenida de mão dupla
                # tem duas linhas na base e o traço do PDF fica no meio delas)
                custo = dd + (2.0 * max(0.0, float(np.hypot(*(base.pts[j] - ant))) - 8.0) if ant is not None else 0.0)
                if melhor is None or custo < melhor[0]:
                    melhor = (custo, j)
            if melhor:
                Q[i] = base.pts[melhor[1]]; preso[i] = True; ant = Q[i]
            else:
                ant = None
        # buraquinho curto sem rua no meio de um trecho encaixado: liga reto pelas pontas encaixadas
        i = 0
        while i < len(P):
            if preso[i]:
                i += 1; continue
            j = i
            while j < len(P) and not preso[j]:
                j += 1
            if 0 < i and j < len(P) and j - i <= 6:
                for k in range(i, j):
                    t = (k - i + 1) / (j - i + 1)
                    Q[k] = Q[i - 1] + (Q[j] - Q[i - 1]) * t
            i = j
        out.append(alisar(Q, 3))
    return out


def tirar_bicos(P, curto=40.0, tem_vermelho=None, gancho=8.0):
    """Tira os bicos/ganchos: vértice onde a linha volta para trás (curva > 100°) num trecho curto."""
    P = [np.asarray(p, float) for p in P]
    mudou = True
    while mudou and len(P) >= 3:
        mudou = False
        for i in range(1, len(P) - 1):
            a, b = P[i] - P[i - 1], P[i + 1] - P[i]
            la, lb = np.hypot(*a), np.hypot(*b)
            if la < 1e-6 or lb < 1e-6:
                del P[i]; mudou = True; break
            # bico de verdade: a perna curta não está em cima do traço do PDF (esquina aguda real fica)
            perna = (P[i - 1], P[i]) if la <= lb else (P[i], P[i + 1])
            # gancho bem curto na ponta da linha (sobra do fim do traço) sai mesmo em cima do vermelho
            ate_ini = sum(float(np.hypot(*(P[k + 1] - P[k]))) for k in range(i))
            ate_fim = sum(float(np.hypot(*(P[k + 1] - P[k]))) for k in range(i, len(P) - 1))
            gancho_ini, gancho_fim = ate_ini < gancho, ate_fim < gancho
            if np.dot(a, b) / (la * lb) < -0.17 and min(la, lb) < curto and                     (tem_vermelho is None or gancho_ini or gancho_fim or not tem_vermelho(*perna)):
                # nas pontas, tira a perna curta inteira (gancho); no meio, tira só o vértice
                if gancho_ini and i > 1:
                    del P[:i]
                elif gancho_fim and i < len(P) - 2:
                    del P[i + 1:]
                elif i == 1 and la < curto:
                    del P[0]
                elif i == len(P) - 2 and lb < curto:
                    del P[-1]
                else:
                    del P[i]
                mudou = True
                break
    return np.array(P)


def fechar_falhas(linhas, raio, tem_vermelho=None):
    """Liga duas pontas que estão de frente uma para a outra, na mesma direção (falha na linha)."""
    linhas = [np.asarray(L, float) for L in linhas if len(L) >= 2]
    def saida(L, fim):
        P = L[::-1] if fim else L
        k = 1
        while k < len(P) - 1 and np.hypot(*(P[k] - P[0])) < 15:
            k += 1
        v = P[0] - P[k]; n = np.hypot(*v)
        return v / n if n else v
    mudou = True
    while mudou:
        mudou = False
        pontas = [(i, f, (L[-1] if f else L[0])) for i, L in enumerate(linhas) for f in (False, True)]
        if len(pontas) < 2:
            break
        arv = cKDTree(np.array([p[2] for p in pontas]))
        pares = []
        for a, b in arv.query_pairs(raio):
            ia, fa, pa = pontas[a]; ib, fb, pb = pontas[b]
            if ia == ib:
                continue
            d = float(np.hypot(*(pb - pa)))
            if d < 0.5:
                continue
            u = (pb - pa) / d
            if np.dot(saida(linhas[ia], fa), u) > 0.9 and np.dot(saida(linhas[ib], fb), -u) > 0.9:
                if tem_vermelho is None or tem_vermelho(pa, pb):   # só liga se o PDF tem traço no caminho
                    pares.append((d, ia, fa, ib, fb))
        usados, juntar = set(), []
        for d, ia, fa, ib, fb in sorted(pares):
            if ia in usados or ib in usados:
                continue
            usados.update((ia, ib)); juntar.append((ia, fa, ib, fb))
        apagar = set()
        for ia, fa, ib, fb in juntar:
            A = linhas[ia] if fa else linhas[ia][::-1]
            B = linhas[ib][::-1] if fb else linhas[ib]
            linhas[ia] = np.vstack([A, B]); apagar.add(ib); mudou = True
        linhas = [L for k, L in enumerate(linhas) if k not in apagar]
    return linhas


def checador_vermelho(m, rect, T, minimo=0.9, folga=1.5):
    """Devolve f(a, b): o segmento a-b (em metros) passa por cima do traço vermelho do PDF?"""
    h, w = m.shape
    fora = cv2.distanceTransform((1 - (m > 0)).astype(np.uint8), cv2.DIST_L2, 3)
    m_px = np.hypot(*np.asarray(T[6] if len(T) > 6 else afim_de(*T[:3]))[:, 0]) * rect.width / w
    def f(a, b):
        n = max(2, int(np.hypot(*(b - a)) / max(0.5, m_px / 2)))
        Q = a + (b - a) * np.linspace(0, 1, n)[:, None]
        xp, yp = w2p(T, Q[:, 0], Q[:, 1])
        x = (xp - rect.x0) / rect.width * w; y = (yp - rect.y0) / rect.height * h
        if not ((x >= 0) & (x < w) & (y >= 0) & (y < h)).all():
            return False
        return float((fora[y.astype(int), x.astype(int)] <= folga).mean()) >= minimo
    return f


def tirar_vai_e_volta(linhas, raio):
    """Linha que vai até o fim de um beco e volta quase por cima de si mesma (grampo): corta no bico e
    tira da perna mais curta o pedaço que corre colado na outra."""
    def comp(P):
        return float(np.hypot(*np.diff(P, axis=0).T).sum()) if len(P) > 1 else 0.0
    def aparar(P, outra):
        # P começa no bico; tira o começo enquanto estiver colado na outra perna
        arv = cKDTree(amostrar(outra, 0.5))
        Q = amostrar(P, 0.5)
        d, _ = arv.query(Q)
        longe = np.nonzero(d > raio)[0]
        if not len(longe):
            return None
        return np.vstack([Q[longe[0]:longe[0] + 1], P[np.searchsorted(np.cumsum(np.r_[0, np.hypot(*np.diff(P, axis=0).T)]), longe[0] * 0.5, side="right"):]])
    saida, fila = [], [np.asarray(L, float) for L in linhas]
    while fila:
        L = fila.pop()
        achou = False
        for i, j in ((i, j) for i in range(1, len(L) - 1) for j in range(i, len(L) - 1)):
            # bico pode ter 1 vértice ou alguns, num trecho curto (ponta do beco)
            if comp(L[i:j + 1]) > max(10.0, 2 * raio):
                continue
            a, b = L[i] - L[i - 1], L[j + 1] - L[j]
            la, lb = np.hypot(*a), np.hypot(*b)
            if la < 1e-6 or lb < 1e-6 or float(np.dot(a, b)) / (la * lb) > -0.95:
                continue
            A, B = L[:i + 1][::-1], L[j:]                  # as duas pernas, saindo do bico
            if comp(A) < comp(B):
                A2 = aparar(A, B)
                novas = [B] + ([A2[::-1]] if A2 is not None and comp(A2) >= 1.0 else [])
            else:
                B2 = aparar(B, A)
                novas = [A[::-1]] + ([B2] if B2 is not None and comp(B2) >= 1.0 else [])
            fila += novas
            achou = True
            break
        if not achou:
            saida.append(L)
    return [L for L in saida if len(L) >= 2]


def tirar_degraus(linhas, tem_vermelho, curto):
    """Tira o "degrau": pedaço curto ligando duas linhas (ex.: retorno entre as pistas de uma avenida)
    que NÃO tem traço vermelho no PDF por baixo. Pedaço curto em cima do vermelho fica."""
    linhas = [np.asarray(L, float) for L in linhas]
    mudou = True
    while mudou:
        mudou = False
        for k, L in enumerate(linhas):
            if len(L) < 2 or float(np.hypot(*np.diff(L, axis=0).T).sum()) >= curto:
                continue
            outros = [M for j, M in enumerate(linhas) if j != k and len(M) >= 2]
            if not outros:
                continue
            arv = cKDTree(np.vstack([amostrar(M, 1.0) for M in outros]))
            if arv.query(L[0])[0] > 2.0 or arv.query(L[-1])[0] > 2.0:
                continue                               # ponta solta: não é degrau entre duas linhas
            if all(tem_vermelho(L[i], L[i + 1]) for i in range(len(L) - 1)):
                continue
            del linhas[k]; mudou = True
            break
    # degrau no meio de uma linha (pista -> retorno -> outra pista): segmento curto fora do vermelho
    # com curva forte nas duas pontas; corta a linha ali
    def vira(u, v):
        return float(np.dot(u, v) / max(1e-9, np.hypot(*u) * np.hypot(*v))) < 0.7    # > ~45°
    saida = []
    fila = list(linhas)
    while fila:
        L = fila.pop()
        cortou = False
        for i in range(1, len(L) - 2):
            seg = L[i + 1] - L[i]
            if np.hypot(*seg) >= curto or tem_vermelho(L[i], L[i + 1]):
                continue
            if vira(L[i] - L[i - 1], seg) and vira(seg, L[i + 2] - L[i + 1]):
                fila += [L[:i + 1], L[i + 1:]]
                cortou = True
                break
        if not cortou:
            saida.append(L)
    return [L for L in saida if len(L) >= 2]


def ligar_pelo_vermelho(linhas, m, rect, T, raio, perto=0.0):
    """Ponta solta: liga até a linha mais perto SE o PDF tem vermelho no caminho (falha/cruzamento).
    Não inventa ligação onde o PDF não tem traço."""
    linhas = [np.asarray(L, float) for L in linhas if len(L) >= 2]
    if len(linhas) < 2:
        return linhas
    h, w = m.shape
    fora = cv2.distanceTransform((1 - (m > 0)).astype(np.uint8), cv2.DIST_L2, 3)   # px até o vermelho
    def px(P):
        xp, yp = w2p(T, P[:, 0], P[:, 1])
        return (xp - rect.x0) / rect.width * w, (yp - rect.y0) / rect.height * h
    m_px = np.hypot(*np.asarray(T[6] if len(T) > 6 else afim_de(*T[:3]))[:, 0]) * rect.width / w
    def vermelho(a, b):
        n = max(2, int(np.hypot(*(b - a)) / max(0.5, m_px / 2)))
        Q = a + (b - a) * np.linspace(0, 1, n)[:, None]
        x, y = px(Q)
        ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if not ok.all():
            return False
        return float((fora[y.astype(int), x.astype(int)] <= 1.5).mean()) >= 0.9
    amostras = [amostrar(L, 2.0) for L in linhas]
    A = np.vstack(amostras); dono = np.concatenate([np.full(len(a), k) for k, a in enumerate(amostras)])
    arv = cKDTree(A)
    novas = []
    for k, L in enumerate(linhas):
        for fim in (False, True):
            p = L[-1] if fim else L[0]
            q = L[-2] if fim else L[1]
            v = p - q; nv = np.hypot(*v); v = v / nv if nv else v
            idx = arv.query_ball_point(p, raio)
            por_linha = {}
            for j in idx:
                if dono[j] == k:
                    continue
                d = float(np.hypot(*(A[j] - p)))
                if dono[j] not in por_linha or d < por_linha[dono[j]][0]:
                    por_linha[dono[j]] = (d, j)
            cand = sorted(por_linha.values())[:8]          # o ponto mais perto de cada linha vizinha
            if cand and cand[0][0] < 1.5:
                continue                                   # já encosta em outra linha
            for d, j in cand:
                u = (A[j] - p) / d
                if np.dot(v, u) < (0.3 if d > perto else -0.3):
                    continue                               # não volta para trás (no cruzamento, bem perto, pode)
                if vermelho(p, A[j]):
                    novas.append(np.vstack([p, A[j]]))
                    break
    return linhas + novas


def ligar_pontas(linhas, raio=25.0):
    """Ponta solta que para perto de outra linha (esquina) é ligada até ela."""
    if len(linhas) < 2:
        return linhas
    amostras, dono = [], []
    for k, L in enumerate(linhas):
        A = amostrar(L, 2.0) if len(L) > 1 else L
        amostras.append(A); dono.append(np.full(len(A), k))
    A = np.vstack(amostras); dono = np.concatenate(dono)
    arv = cKDTree(A)
    out = []
    for k, L in enumerate(linhas):
        L = np.asarray(L, float)
        for fim in (False, True):
            p = L[-1] if fim else L[0]
            q = L[-2] if fim else L[1]
            d, idx = arv.query(p, k=40, distance_upper_bound=raio)
            for dd, j in zip(np.atleast_1d(d), np.atleast_1d(idx)):
                if not np.isfinite(dd) or dd < 0.8:
                    continue
                if dono[j] == k:
                    continue
                alvo = A[j]
                v, w = p - q, alvo - p                     # só liga "para a frente", não para trás
                if np.dot(v, w) < 0 and dd > 3:
                    continue
                L = np.vstack([L, alvo]) if fim else np.vstack([alvo, L])
                break
        out.append(L)
    return out


def suavizar_traco(L, m_px):
    """Traço vindo dos pixels do PDF: tira o degrau (média móvel de ~6 px do traço) e deixa reto."""
    P = amostrar(np.asarray(L, float), 4.0)
    n = max(5, (int(6 * m_px / 4) // 2) * 2 + 1)
    P = alisar(P, n)
    tol = max(1.5, 0.7 * m_px)
    if len(P) >= 3:
        P = cv2.approxPolyDP(P.astype(np.float32).reshape(-1, 1, 2), tol, False).reshape(-1, 2).astype(float)
    return P


def tirar_pistas_duplas(linhas, m, para_px, larg_m, passo=2.0):
    """Avenida de duas pistas: a base tem uma linha para cada pista, mas o PDF tem UM traço cobrindo as duas.
    Tira os trechos que têm uma 'pista irmã' paralela ao lado com o meio entre elas vermelho no PDF
    (mesmo traço). Ruas paralelas de verdade têm traços separados (meio sem vermelho) e ficam."""
    if len(linhas) < 2:
        return linhas, []
    pts, dono, dirs = [], [], []
    for k, L in enumerate(linhas):
        d = np.gradient(L, axis=0) if len(L) > 1 else np.array([[1.0, 0.0]])
        d = d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        pts.append(L); dirs.append(d); dono.append(np.full(len(L), k))
    P = np.vstack(pts); D = np.vstack(dirs); O = np.concatenate(dono)
    arv = cKDTree(P)
    h, w = m.shape
    raio = 0.9 * larg_m                                  # as duas pistas cabem dentro do traço
    if raio < 6.0:
        return linhas, []
    dupla = np.zeros(len(P), bool)
    for i, viz in enumerate(arv.query_ball_point(P, raio)):
        for j in viz:
            if O[j] == O[i] or abs(float(np.dot(D[i], D[j]))) < 0.9:
                continue
            if np.hypot(*(P[j] - P[i])) < 3.0:
                continue                                  # mesma rua (pontas encostadas)
            meio = (P[i] + P[j]) / 2
            qx, qy = para_px(meio[None, :])
            x, y = int(qx[0]), int(qy[0])
            if 0 <= x < w and 0 <= y < h and m[y, x] > 0:
                dupla[i] = True
                break
    out, tirados = [], []
    ini = 0
    for k, L in enumerate(linhas):
        dk = dupla[ini:ini + len(L)]; ini += len(L)
        # tira só trechos duplos de pelo menos ~20 m (evita picotar nas esquinas)
        i = 0
        while i < len(L):
            j = i
            while j + 1 < len(L) and dk[j + 1] == dk[i]:
                j += 1
            trecho = L[i:j + 1]
            if dk[i] and (j - i) * passo >= 20:
                tirados.append(trecho)
            elif len(trecho) >= 2:
                out.append(trecho)
            i = j + 1
    # junta de volta pedaços vizinhos da mesma linha que sobraram
    return out, tirados


def vermelho_sem_linha(linhas, m, rect, T):
    """Quantos pixels do meio do traço vermelho do PDF ficaram sem linha por perto (buraco)."""
    h, w = m.shape
    mc = cv2.morphologyEx((m > 0).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    corte = int((LIMITE_MAPA_Y - rect.y0) / rect.height * h)
    mc[max(0, corte):] = 0
    esq = afinar(mc)
    if not esq.any():
        return 0
    m_px = np.hypot(*np.asarray(T[6] if len(T) > 6 else afim_de(*T[:3]))[:, 0]) * rect.width / w
    tol = max(8.0, 1.5 * m_px + 6.0) / m_px
    larg = mc.sum() / max(1, esq.sum())
    des = np.zeros_like(mc)
    for L in linhas:
        L = np.asarray(L, float)
        if len(L) < 2:
            continue
        xp, yp = w2p(T, L[:, 0], L[:, 1])
        cv2.polylines(des, [np.column_stack([(xp - rect.x0) / rect.width * w, (yp - rect.y0) / rect.height * h]).astype(np.int32)], False, 1, 1)
    dd = cv2.distanceTransform((1 - des).astype(np.uint8), cv2.DIST_L2, 3)
    return int(((dd > tol + larg) & (esq > 0)).sum())


def metros_duplos(linhas, m, rect, T, larg_m, passo=2.0):
    """Metros de linha que têm outra linha paralela ao lado dentro do mesmo traço vermelho (linha dupla)."""
    linhas = [np.asarray(L, float) for L in linhas if len(L) >= 2]
    if len(linhas) < 2:
        return 0.0
    h, w = m.shape
    mc = cv2.morphologyEx((m > 0).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    m_px = np.hypot(*np.asarray(T[6] if len(T) > 6 else afim_de(*T[:3]))[:, 0]) * rect.width / w
    P, D, O, C = [], [], [], []
    for k, L in enumerate(linhas):
        S = amostrar(L, passo)
        if len(S) < 2:
            continue
        d = np.gradient(S, axis=0); d = d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        P.append(S); D.append(d); O.append(np.full(len(S), k)); C.append(np.arange(len(S)) * passo)
    P = np.vstack(P); D = np.vstack(D); O = np.concatenate(O); C = np.concatenate(C)
    R = max(3.0, 3.0 * larg_m)                          # avenida de traço grosso também conta
    pares = cKDTree(P).query_pairs(R, output_type="ndarray")
    if not len(pares):
        return 0.0
    a, b = pares[:, 0], pares[:, 1]
    dist = np.hypot(*(P[a] - P[b]).T)
    ok = (dist > 1.5) & (np.abs((D[a] * D[b]).sum(1)) > 0.95)
    ok &= ~((O[a] == O[b]) & (np.abs(C[a] - C[b]) < 4 * dist + 6))
    v = (P[b] - P[a]) / np.maximum(dist, 1e-9)[:, None]
    ok &= np.abs((v * D[a]).sum(1)) < 0.5
    mid = (P[a] + P[b]) / 2
    xp, yp = w2p(T, mid[:, 0], mid[:, 1])
    x = np.clip(((xp - rect.x0) / rect.width * w).astype(int), 0, w - 1)
    y = np.clip(((yp - rect.y0) / rect.height * h).astype(int), 0, h - 1)
    ok &= mc[y, x] > 0
    return len(np.unique(np.concatenate([a[ok], b[ok]]))) * passo / 2


def fundir_duplas(linhas, m, rect, T, larg_m, passo=2.0):
    """Duas linhas paralelas dentro do MESMO traço vermelho do PDF (avenida de duas pistas, traço grosso):
    o PDF mostra uma linha só. Tira o trecho duplo (e os 'degraus' entre as duas) e põe a linha do meio
    do traço do PDF. Devolve (linhas, mudou)."""
    linhas = [np.asarray(L, float) for L in linhas if len(L) >= 2]
    if len(linhas) < 2:
        return linhas, False
    h, w = m.shape
    mc = cv2.morphologyEx((m > 0).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    m_px = np.hypot(*np.asarray(T[6] if len(T) > 6 else afim_de(*T[:3]))[:, 0]) * rect.width / w
    def px(P):
        xp, yp = w2p(T, P[:, 0], P[:, 1])
        return (xp - rect.x0) / rect.width * w, (yp - rect.y0) / rect.height * h
    amostras, dirs, dono, arco = [], [], [], []
    for k, L in enumerate(linhas):
        S = amostrar(L, passo)
        if len(S) < 2:
            S = L
        d = np.gradient(S, axis=0); d = d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        amostras.append(S); dirs.append(d); dono.append(np.full(len(S), k)); arco.append(np.arange(len(S)) * passo)
    P = np.vstack(amostras); D = np.vstack(dirs); O = np.concatenate(dono); C = np.concatenate(arco)
    qx, qy = px(P)
    xi = np.clip(qx.astype(int), 0, w - 1); yi = np.clip(qy.astype(int), 0, h - 1)
    larg_px = larg_m / m_px
    dt = cv2.distanceTransform(mc, cv2.DIST_L2, 3)
    rj = max(1, int(round(larg_px)))
    dtmax = cv2.dilate(dt, np.ones((2 * rj + 1, 2 * rj + 1), np.uint8))
    meia = dtmax[yi, xi]                                   # meia largura do traço ali (px)
    raios = np.clip(2.0 * meia * m_px * 0.95, 3.0, 3.0 * max(larg_m, 1.0))
    arv = cKDTree(P)
    pares = arv.query_pairs(float(raios.max()), output_type="ndarray")
    if not len(pares):
        return linhas, False
    a, b = pares[:, 0], pares[:, 1]
    dist = np.hypot(*(P[a] - P[b]).T)
    ok = (dist > 1.5) & (dist <= np.minimum(raios[a], raios[b])) & (np.abs((D[a] * D[b]).sum(1)) > 0.95)
    ok &= ~((O[a] == O[b]) & (np.abs(C[a] - C[b]) < 4 * dist + 6))
    v = (P[b] - P[a]) / np.maximum(dist, 1e-9)[:, None]
    ok &= np.abs((v * D[a]).sum(1)) < 0.5                  # lado a lado, não um atrás do outro
    mx, my = px((P[a] + P[b]) / 2)
    dentro = (mx >= 0) & (mx < w) & (my >= 0) & (my < h)
    ok &= dentro
    ok[dentro] &= mc[my[dentro].astype(int), mx[dentro].astype(int)] > 0
    dupla = np.zeros(len(P), bool)
    dupla[a[ok]] = True; dupla[b[ok]] = True
    # só trechos duplos de verdade (>= 40 m seguidos: avenida inteira; nas esquinas o encontro é curto e lá não mexe)
    cortar = np.zeros(len(P), bool)
    ini = 0
    for k, S in enumerate(amostras):
        dk = dupla[ini:ini + len(S)]
        i = 0
        while i < len(S):
            if not dk[i]:
                i += 1; continue
            j = i
            while j + 1 < len(S) and dk[j + 1]:
                j += 1
            if (j - i) * passo >= 40.0:
                cortar[ini + i:ini + j + 1] = True
            i = j + 1
        ini += len(S)
    if not cortar.any():
        return linhas, False
    zona = np.zeros_like(mc)
    for k in np.nonzero(cortar)[0]:
        cv2.circle(zona, (int(qx[k]), int(qy[k])), int(meia[k] + 2), 1, -1)
    zona &= mc
    out = []
    ini = 0
    for k, S in enumerate(amostras):
        ck = cortar[ini:ini + len(S)]; ini += len(S)
        if not ck.any():
            out.append(linhas[k]); continue
        i = 0
        while i < len(S):
            j = i
            while j + 1 < len(S) and ck[j + 1] == ck[i]:
                j += 1
            if not ck[i] and j > i:
                out.append(S[i:j + 1])
            i = j + 1
    # pedaços que ficaram inteiros dentro da faixa dupla (degraus entre as pistas): saem
    zd = cv2.dilate(zona, np.ones((3, 3), np.uint8))
    fica = []
    for L in out:
        Q = amostrar(L, 1.0) if len(L) > 1 else L
        x, y = px(Q)
        ok_ = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if ok_.all() and (zd[y.astype(int), x.astype(int)] > 0).all():
            continue
        fica.append(L)
    for L in vias_da_camada(zona, rect, T):
        if len(L) >= 2:
            L = suavizar_traco(L, m_px)
            if len(L) >= 2 and float(np.hypot(*np.diff(L, axis=0).T).sum()) >= 5.0:
                fica.append(L)
    return fica, True


def vias_hibrido(mascara, rect, T, base):
    """Quais ruas: a camada vermelha limpa do PDF. Desenho: a própria rua da base (lisa, em cima da rua,
    ligada nas esquinas). Onde a base não tem a rua, usa o traço do PDF alisado."""
    s, tx, ty = T[:3]
    m = cv2.morphologyEx(mascara, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    h, w = m.shape
    m_px = s * rect.width / w                          # metros por pixel da camada
    esq_img = afinar(m)
    esq = max(1, int(esq_img.sum()))
    larg_px = m.sum() / esq                            # largura do traço em pixels
    # distância até o MEIO do traço (no mapa de longe o traço é mais largo que a distância entre ruas)
    tol_m = max(8.0, 1.5 * m_px + 6.0)
    tol_px = tol_m / m_px
    min_run = max(15.0, 2.6 * tol_m)                   # tira o toco das ruas que só cruzam o traço
    max_falha = max(10.0, 2.0 * tol_m)
    dist = cv2.distanceTransform((1 - (esq_img > 0)).astype(np.uint8), cv2.DIST_L2, 3)
    corte = (LIMITE_MAPA_Y - rect.y0) / rect.height * h

    def para_px(P):
        xp, yp = w2p(T, P[:, 0], P[:, 1])
        return (xp - rect.x0) / rect.width * w, (yp - rect.y0) / rect.height * h

    cx, cy = p2w(T, [rect.x0, rect.x1, rect.x0, rect.x1], [rect.y0, rect.y0, rect.y1, rect.y1])
    X0, X1, Y0, Y1 = cx.min(), cx.max(), cy.min(), cy.max()
    dentro = np.where((base.pts[:, 0] >= X0) & (base.pts[:, 0] <= X1) & (base.pts[:, 1] >= Y0) & (base.pts[:, 1] <= Y1))[0]
    linhas = []
    coberto = np.zeros_like(m)
    passo = 2.0
    for seg in np.unique(base.dono[dentro]):
        P = amostrar(base.segs[seg][1], passo)
        px, py = para_px(P)
        ok = (px >= 0) & (px < w - 1) & (py >= 0) & (py < min(h - 1, corte))
        on = np.zeros(len(P), bool)
        on[ok] = dist[py[ok].astype(int), px[ok].astype(int)] <= tol_px
        # fecha falhas curtas no meio da mesma rua
        idx = np.nonzero(on)[0]
        for a, b in zip(idx[:-1], idx[1:]):
            if 1 < b - a and (b - a) * passo <= max_falha:
                on[a:b] = True
        i = 0
        while i < len(P):
            if not on[i]:
                i += 1; continue
            j = i
            while j + 1 < len(P) and on[j + 1]:
                j += 1
            # trecho que é o segmento inteiro (entre duas esquinas) vale mesmo curto
            inteiro = i == 0 and j == len(P) - 1
            if (j - i) * passo >= (min_run if not inteiro else 8.0):
                linhas.append(P[i:j + 1])
                qx, qy = para_px(P[i:j + 1])
                cv2.polylines(coberto, [np.column_stack([qx, qy]).astype(np.int32)], False, 1,
                              thickness=int(larg_px + 2 * min(tol_px, max(2.0, 4.0 / m_px)) + 1))
            i = j + 1
    larg_m = larg_px * m_px
    linhas, tirados = tirar_pistas_duplas(linhas, m, para_px, larg_m)
    # faixa das pistas tiradas: lá o traço do PDF é usado inteiro (as transversais não podem picotar a
    # linha do meio); só não pode repetir uma rua que ficou e corre ao longo da avenida
    zona = np.zeros_like(m)
    for L in tirados:
        qx, qy = para_px(L)
        cv2.polylines(zona, [np.column_stack([qx, qy]).astype(np.int32)], False, 1,
                      thickness=int(larg_px + 1))
    if tirados:
        Pt = np.vstack(tirados)
        Dt = np.vstack([np.gradient(L, axis=0) if len(L) > 1 else np.array([[1.0, 0.0]]) for L in tirados])
        Dt = Dt / np.maximum(np.hypot(Dt[:, 0], Dt[:, 1]), 1e-9)[:, None]
        arv_t = cKDTree(Pt)
        for L in linhas:
            if len(L) < 2:
                continue
            d = np.gradient(L, axis=0); d = d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
            dist_t, idx_t = arv_t.query(L)
            ao_longo = (dist_t <= larg_m) & (np.abs((d * Dt[idx_t]).sum(1)) > 0.7)
            qx, qy = para_px(L)
            for i in range(len(L) - 1):
                if ao_longo[i] and ao_longo[i + 1]:
                    cv2.line(zona, (int(qx[i]), int(qy[i])), (int(qx[i + 1]), int(qy[i + 1])), 0,
                             thickness=int(larg_px + 2 * min(tol_px, max(2.0, 4.0 / m_px)) + 1))
    linhas = [L for L in linhas if len(L) >= 2 and (len(L) - 1) * passo >= 8.0]
    coberto = np.zeros_like(m)
    for L in linhas:
        qx, qy = para_px(L)
        cv2.polylines(coberto, [np.column_stack([qx, qy]).astype(np.int32)], False, 1,
                      thickness=int(larg_px + 2 * min(tol_px, max(2.0, 4.0 / m_px)) + 1))
    # vermelho que nenhuma rua da base cobriu (avenida de pista dupla, rua que não está na base):
    # usa o traço do PDF pelo meio, alisado
    sobra = (m > 0).astype(np.uint8) & (1 - coberto)
    sobra = cv2.morphologyEx(sobra, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    sobra |= (m > 0).astype(np.uint8) & zona
    if sobra.sum() > larg_px * (10.0 / m_px):
        for L in vias_da_camada(sobra, rect, T):
            if len(L) >= 2 and float(np.hypot(*np.diff(L, axis=0).T).sum()) >= max(10.0, tol_m):
                linhas.append(suavizar_traco(L, m_px))
    # as ruas cobrem o traço do PDF quase todo? Se não, o setor inteiro usa o traço do PDF,
    # para não misturar e quebrar a linha.
    des = np.zeros_like(m)
    for L in linhas:
        qx, qy = para_px(L)
        cv2.polylines(des, [np.column_stack([qx, qy]).astype(np.int32)], False, 1, 1)
    dd = cv2.distanceTransform((1 - des).astype(np.uint8), cv2.DIST_L2, 3)
    esq_ok = esq_img.copy(); esq_ok[int(corte):] = 0
    if esq_ok.any() and float((dd[esq_ok > 0] <= tol_px + 1).mean()) < 0.97:
        return None
    return linhas


PISTAS_COLADAS = False      # ligado só no setor em que o traço normal sai em "escada" (ver extrair)


def tapar_frestas(m, largura_max=2.5):
    """Tapa os buracos FINOS dentro do traço (ex.: avenida de duas pistas desenhada como dois traços colados).
    Buraco largo (quarteirão entre duas ruas paralelas) continua aberto."""
    m = (m > 0).astype(np.uint8)
    m1 = m
    if PISTAS_COLADAS:
        # fresta de 1 px (vermelho colado dos dois lados): fecha; isso também fecha as pontas
        # por onde a fresta entre duas pistas se abre para fora
        p = np.pad(m, 1)
        um = ((p[1:-1, :-2] & p[1:-1, 2:]) | (p[:-2, 1:-1] & p[2:, 1:-1]) |
              (p[:-2, :-2] & p[2:, 2:]) | (p[:-2, 2:] & p[2:, :-2]))
        m1 = (m | um).astype(np.uint8)
    # 2) buraco fechado e fino: tapa; buraco largo continua aberto
    fundo = (1 - m1).astype(np.uint8)
    n, rot, est, _ = cv2.connectedComponentsWithStats(fundo, 4)
    h, w = m1.shape
    dist = cv2.distanceTransform(fundo, cv2.DIST_L2, 3)
    out = m1.copy()
    for k in range(1, n):
        x, y, ww, hh, area = est[k]
        if x == 0 or y == 0 or x + ww >= w or y + hh >= h:
            continue                                   # é o fundo de fora, não buraco
        sel = rot[y:y + hh, x:x + ww] == k
        if float(dist[y:y + hh, x:x + ww][sel].max()) <= largura_max:
            out[y:y + hh, x:x + ww][sel] = 1
    return out


def vias_da_camada(mascara, rect, T):
    """Vetoriza o próprio traço vermelho do PDF (sem depender da base de ruas): fica igual ao PDF."""
    s, tx, ty = T[:3]
    h, w = mascara.shape
    m = tapar_frestas((mascara > 0).astype(np.uint8))
    ys, xs = np.nonzero(m)
    if not len(xs):
        return []
    x0, y0 = max(0, xs.min() - 3), max(0, ys.min() - 3)
    esq = afinar(m[y0:ys.max() + 4, x0:xs.max() + 4])
    linhas, grau = tracar_grafo(esq)
    larg = m.sum() / max(1, int(esq.sum()))          # grossura do traço em pixels
    boas = []
    for L in linhas:
        a, b = grau.get(tuple(L[0].astype(int)), 0), grau.get(tuple(L[-1].astype(int)), 0)
        if len(L) < 10 and (a == 1) != (b == 1):
            continue                      # "fiapo" do esqueleto numa ponta
        if np.hypot(*(L[0] - L[-1])) <= 2 and len(L) < 4 * larg:
            continue                      # laço pequeno (nó) onde dois traços se juntam
        boas.append(L)
    boas = emendar(boas)
    sx, sy = rect.width / w, rect.height / h
    out = []
    for L in boas:
        px = rect.x0 + (L[:, 0] + x0 + 0.5) * sx
        py = rect.y0 + (L[:, 1] + y0 + 0.5) * sy
        ok = py < LIMITE_MAPA_Y
        if ok.sum() < 2:
            continue
        out.append(np.column_stack(p2w(T, px[ok], py[ok])))
    return out


def contar_bicos(linhas):
    """Quantas voltas para trás (> 100°) em trecho curto há nas linhas (zigue-zague/escada)."""
    n = 0
    for L in linhas:
        P = np.asarray(L, float)
        if len(P) < 3:
            continue
        s_ = np.diff(P, axis=0); c = np.hypot(s_[:, 0], s_[:, 1])
        for i in range(1, len(s_)):
            if c[i - 1] > 1e-6 and c[i] > 1e-6 and np.dot(s_[i - 1], s_[i]) / (c[i - 1] * c[i]) < -0.17                     and min(c[i - 1], c[i]) < 40:
                n += 1
    return n


def extrair(jpg, T, base, camada=None):
    """Extrai as vias; se sair "escada" (avenida de duas pistas com fresta fina entre os traços no PDF),
    refaz fechando a fresta de 1 px e fica com o resultado de menos bicos."""
    global PISTAS_COLADAS
    PISTAS_COLADAS = False
    r = _extrair(jpg, T, base, camada)
    nb = contar_bicos(r[0])
    if camada is not None and nb > 0:
        PISTAS_COLADAS = True
        try:
            r2 = _extrair(jpg, T, base, camada)
        finally:
            PISTAS_COLADAS = False
        if contar_bicos(r2[0]) < nb:
            r = r2
    return r


def _extrair(jpg, T, base, camada=None):
    s, tx, ty = T[:3]
    verm, azul = mascaras(jpg)
    H, W = verm.shape
    verm_d = cv2.dilate(verm, np.ones((5, 5), np.uint8))

    def para_px(P):
        xp, yp = w2p(T, P[:, 0], P[:, 1])
        return xp * ESCALA_IMG, yp * ESCALA_IMG

    # Vias: trechos de rua da base que passam sobre o vermelho
    _cx, _cy = p2w(T, [0, W / ESCALA_IMG, 0, W / ESCALA_IMG], [0, 0, H / ESCALA_IMG, H / ESCALA_IMG])
    x0w, x1w, y0w, y1w = _cx.min(), _cx.max(), _cy.min(), _cy.max()
    dentro = np.where((base.pts[:, 0] >= x0w) & (base.pts[:, 0] <= x1w) &
                      (base.pts[:, 1] >= y0w) & (base.pts[:, 1] <= y1w))[0]
    linhas = []
    coberto = np.zeros_like(verm)
    if camada is not None:
        linhas = None if (len(T) > 5 and T[5] > 8) else vias_hibrido(camada[0], camada[1], T, base)
        if linhas is None:
            # página em que a base de ruas não encaixa bem no PDF (ruas faltando na base ou desenho diferente):
            # usa o próprio traço vermelho do PDF, alisado (contínuo e igual ao PDF)
            m, r = camada
            linhas = [suavizar_traco(L, s * r.width / m.shape[1]) for L in vias_da_camada(m, r, T) if len(L) >= 2]
            linhas = [L for L in linhas if float(np.hypot(*np.diff(L, axis=0).T).sum()) >= 10]
        cobertura = 1.0
    for seg in [] if camada is not None else np.unique(base.dono[dentro]):
        P = amostrar(base.segs[seg][1], 2.0)
        px, py = para_px(P)
        ok = (px >= 0) & (px < W) & (py >= 0) & (py < H)
        on = np.zeros(len(P), bool)
        on[ok] = verm_d[py[ok].astype(int), px[ok].astype(int)] > 0
        # junta sequências contínuas sobre o vermelho (mín. 12 m)
        i = 0
        while i < len(P):
            if not on[i]:
                i += 1; continue
            j = i
            while j + 1 < len(P) and on[j + 1]:
                j += 1
            if (j - i) * 2.0 >= 12:
                trecho = P[i:j + 1]
                linhas.append(trecho)
                qx, qy = para_px(trecho)
                cv2.polylines(coberto, [np.column_stack([qx, qy]).astype(np.int32)], False, 1, thickness=26)
            i = j + 1
    # vermelho que não caiu em nenhuma rua da base (rua nova/fora da base): vetoriza o próprio traço
    sobra = verm & (1 - cv2.dilate(coberto, np.ones((9, 9), np.uint8)))
    sobra = cv2.morphologyEx(sobra, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    if camada is None and sobra.sum() > 400:
        n, rot, est, _ = cv2.connectedComponentsWithStats(sobra, 8)
        for k in range(1, n):
            x, y, w, h, area = est[k]
            if area < 400 or max(w, h) < 50:
                continue
            esq = afinar(rot[y:y + h, x:x + w] == k)
            for L in tracar(esq):
                L = L + np.array([x, y], dtype=np.float32)
                Xw, Yw = p2w(T, L[:, 0] / ESCALA_IMG, L[:, 1] / ESCALA_IMG)
                linhas.append(np.column_stack([Xw, Yw]))
                cv2.polylines(coberto, [L.astype(np.int32)], False, 1, thickness=26)
    if camada is None:
        cobertura = float((coberto & verm).sum() / max(1, verm.sum()))

    # Área: contorno da mancha azul (o vermelho por cima também conta)
    poligonos = []
    if azul.sum() > 2000:
        m = (azul > 0).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((31, 31), np.uint8))
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
        cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in cs:
            if cv2.contourArea(c) < 20000:
                continue
            c = cv2.approxPolyDP(c, 3.0, True).reshape(-1, 2).astype(float)
            Xw, Yw = p2w(T, c[:, 0] / ESCALA_IMG, c[:, 1] / ESCALA_IMG)
            poligonos.append(np.column_stack([Xw, Yw]))

    # simplifica as linhas (tolerância ~1,5 m)
    simples = []
    _ver = checador_vermelho(tapar_frestas(camada[0]), camada[1], T, minimo=0.7) if camada is not None else None
    for L in linhas:
        c = cv2.approxPolyDP(L.astype(np.float32).reshape(-1, 1, 2), 1.5, False).reshape(-1, 2)
        if camada is not None:
            c = tirar_bicos(c, tem_vermelho=_ver)
        if len(c) >= 2:
            simples.append(c)
    if camada is not None:
        _m, _r = camada
        larg_m = _m.sum() / max(1, int(afinar(_m).sum())) * (_r.width / _m.shape[1]) * s
        simples = fechar_falhas(simples, max(40.0, 2.5 * larg_m), checador_vermelho(tapar_frestas(_m), _r, T))
        simples = ligar_pelo_vermelho(simples, tapar_frestas(_m), _r, T, max(60.0, 3 * larg_m), perto=larg_m)
        simples = [tirar_bicos(c, tem_vermelho=_ver) if len(c) > 2 else c for c in simples]
        simples = tirar_vai_e_volta(simples, max(2.0, 0.5 * larg_m))
        simples = tirar_degraus(simples, checador_vermelho(_m, _r, T, minimo=1.0, folga=1.2), max(15.0, 1.5 * larg_m))
        # linha dupla que sobrou dentro do mesmo traço vermelho: vira a linha do meio do traço
        antes = simples
        simples, mudou = fundir_duplas(simples, _m, _r, T, larg_m)
        if mudou:
            simples = [cv2.approxPolyDP(np.asarray(c, np.float32).reshape(-1, 1, 2), 1.0, False).reshape(-1, 2).astype(float) for c in simples]
            simples = fechar_falhas(simples, max(40.0, 2.5 * larg_m), checador_vermelho(tapar_frestas(_m), _r, T))
            simples = ligar_pelo_vermelho(simples, tapar_frestas(_m), _r, T, max(60.0, 3 * larg_m), perto=larg_m)
            simples = [tirar_bicos(c, tem_vermelho=_ver) if len(c) > 2 else c for c in simples]
            simples = tirar_vai_e_volta(simples, max(2.0, 0.5 * larg_m))
            simples = tirar_degraus(simples, checador_vermelho(_m, _r, T, minimo=1.0, folga=1.2), max(15.0, 1.5 * larg_m))
            # a troca não pode abrir buraco: se ficou traço do PDF sem linha em cima, volta ao que era
            # e tem de melhorar de verdade: bem menos linha dupla e nenhum bico novo; senão volta ao que era
            if (vermelho_sem_linha(simples, _m, _r, T) > vermelho_sem_linha(antes, _m, _r, T) or
                    metros_duplos(simples, _m, _r, T, larg_m) > 0.7 * metros_duplos(antes, _m, _r, T, larg_m) or
                    contar_bicos(simples) > contar_bicos(antes)):
                simples = antes
    return simples, poligonos, cobertura


def zoom_para(larg_m, alt_m):
    # nível de zoom do Google que cabe a área numa tela de celular (~360x600 px)
    m_por_px = max(larg_m / 340, alt_m / 520, 1e-6)
    z = math.log2(156543.03 * math.cos(math.radians(LAT0)) / m_por_px)
    return int(max(13, min(18, math.floor(z))))


def kml(nome_doc, setores, op):
    linhas = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
              f"<name>{escape(nome_doc)}</name>",
              '<Style id="via"><LineStyle><color>ff2a2ae0</color><width>4</width></LineStyle></Style>',
              # varrição: as mesmas cores da legenda do PDF
              '<Style id="ambos"><LineStyle><color>ff9a3a09</color><width>4</width></LineStyle></Style>',
              '<Style id="sarjeta"><LineStyle><color>ff3333ff</color><width>4</width></LineStyle></Style>',
              '<Style id="area"><LineStyle><color>ffb4783c</color><width>1.5</width></LineStyle>'
              '<PolyStyle><color>66e6b48c</color></PolyStyle></Style>']
    for st in setores:
        h = st["h"]
        desc = [f"{k.title()}: {v}" for k, v in h.items() if k not in ("PLANO",)]
        desc_txt = escape("\n".join(desc))
        nome = escape(("Setor " if op == "domiciliar" else "") + h["SETOR"])
        for poly in st["poligonos"]:
            coords = " ".join(f"{lon},{lat},0" for lat, lon in poly + poly[:1])
            linhas.append(f"<Placemark><name>{nome} (área)</name><description>{desc_txt}</description>"
                          f"<styleUrl>#area</styleUrl><Polygon><outerBoundaryIs><LinearRing><coordinates>{coords}"
                          f"</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>")
        tipos = st.get("tipos")
        grupos = ([("ambos", " (ambos os lados)", [L for L, t in zip(st["linhas"], tipos) if t == "a"]),
                   ("sarjeta", " (sarjeta da calçada)", [L for L, t in zip(st["linhas"], tipos) if t == "s"])]
                  if tipos else [("via", "", st["linhas"])])
        for estilo, sufixo, Ls in grupos:
            if not Ls:
                continue
            partes = "".join("<LineString><tessellate>1</tessellate><coordinates>" +
                             " ".join(f"{lon},{lat},0" for lat, lon in L) +
                             "</coordinates></LineString>" for L in Ls)
            linhas.append(f"<Placemark><name>{nome}{escape(sufixo)}</name><description>{desc_txt}</description>"
                          f"<styleUrl>#{estilo}</styleUrl><MultiGeometry>{partes}</MultiGeometry></Placemark>")
    linhas.append("</Document></kml>")
    return "\n".join(linhas)


def salvar_kmz(caminho, nome_doc, setores, op):
    import zipfile
    with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", kml(nome_doc, setores, op))


def exportar_mymaps():
    """Gera os KMZ para o Google My Maps a partir de dados.js + geo_setores.json."""
    import glob
    s = open(os.path.join(SITE, "dados.js"), encoding="utf-8").read()
    D = json.loads(s[len("window.DADOS = "):-2])
    geo = json.load(open(os.path.join(ROOT, "geo_setores.json"), encoding="utf-8"))
    os.makedirs(SAIDA, exist_ok=True)
    for velho in glob.glob(os.path.join(SAIDA, "*.km[lz]")) + glob.glob(os.path.join(SAIDA, "*", "*.km[lz]")):
        os.remove(velho)
    for op, _, nome_doc in OPS:
        if op not in D:
            continue
        setores = []
        for p in D[op]:
            g = geo.get(op, {}).get(p["h"]["SETOR"])
            if g and (g["linhas"] or g["poligonos"]):
                setores.append({"h": p["h"], "linhas": g["linhas"], "poligonos": g["poligonos"], "tipos": g.get("tipos")})
        arq = "MyMaps_" + chave(nome_doc).replace(" ", "_").title() + ".kmz"
        salvar_kmz(os.path.join(SAIDA, arq), nome_doc, setores, op)
        print(arq, len(setores), "setores", os.path.getsize(os.path.join(SAIDA, arq)) // 1024, "KB")
        if op == "mutirao":
            pasta = os.path.join(SAIDA, "mutirao_por_area")
            os.makedirs(pasta, exist_ok=True)
            areas = sorted({st["h"].get("ÁREA") for st in setores}, key=lambda a: int(a))
            for a in areas:
                sub = [st for st in setores if st["h"].get("ÁREA") == a]
                salvar_kmz(os.path.join(pasta, f"Mutirao_Area_{int(a):02d}.kmz"), f"Mutirão — Área {a}", sub, op)


def main():
    s = open(os.path.join(SITE, "dados.js"), encoding="utf-8").read()
    D = json.loads(s[len("window.DADOS = "):-2])
    base = Base()
    base_shape = None
    os.makedirs(SAIDA, exist_ok=True)
    geo_todos = {}
    rel = []
    if SO:                                   # refaz só alguns setores e mantém os outros
        geo_todos = json.load(open(os.path.join(ROOT, "geo_setores.json"), encoding="utf-8"))
    for op, arquivo, nome_doc in OPS:
        if op not in D:
            continue
        doc = fitz.open(os.path.join(ROOT, arquivo))
        paginas_mapa = [i for i in range(doc.page_count) if "VIA ATENDIDA" not in doc[i].get_text()]
        assert len(paginas_mapa) == len(D[op]), (op, len(paginas_mapa), len(D[op]))
        setores = []
        geo_todos.setdefault(op, {})
        for p, i in zip(D[op], paginas_mapa):
            setor = p["h"]["SETOR"]
            if SO and setor not in SO:
                continue
            page = doc[i]
            assert setor in page.get_text(), (op, setor, i)
            T = georref(page, base)
            if not T:
                rel.append([op, setor, "", "", "", "", "não georreferenciado"])
                print(op, setor, "FALHOU", flush=True)
                continue
            # aceita se os nomes conferem OU se as ruas cinzas do PDF caem em cima das ruas reais
            # (em mapa de longe o texto fica 50-100 m acima da rua e o teste dos nomes falha à toa)
            if T[4] < 0.35 and T[5] > 8:
                rel.append([op, setor, f"{T[4]:.0%}", f"{T[3]:.0%}", "", 0, "não georreferenciado (nomes não conferem)"])
                print(op, setor, f"nomes={T[4]:.0%} NAO CONFERE", flush=True)
                continue
            vias_exatas = None
            if op == "varricao":
                # traços vetoriais do próprio PDF: o desenho é exatamente o do mapa
                tracos = tracos_varricao(page, T)
                if base_shape is None:
                    base_shape = Base(shape=True)
                lig, _ = ligar_tracos(tracos, p.get("vias") or [], base_shape)
                linhas = [P for _, P in tracos]
                tipos = [t for t, _ in tracos]
                polys, cob = [], 1.0
                vias_exatas = {str(i): [[latlon(x, y) for x, y in tracos[k][1]]] for i, k in sorted(lig.items())}
            else:
                camada = camada_vermelha(doc, page)
                linhas, polys, cob = extrair(os.path.join(SITE, p["img"]), T, base, camada)
            ll_linhas = [[latlon(x, y) for x, y in L] for L in linhas]
            ll_polys = [[latlon(x, y) for x, y in P] for P in polys]
            todos = [q for L in linhas for q in L] + [q for P in polys for q in P]
            if todos:
                A = np.array(todos)
                (xa, ya), (xb, yb) = A.min(0), A.max(0)
                centro = latlon((xa + xb) / 2, (ya + yb) / 2)
                z = zoom_para(xb - xa, yb - ya)
            else:
                centro, z = None, None
            st = {"h": p["h"], "linhas": ll_linhas, "poligonos": ll_polys}
            setores.append(st)
            geo_todos[op][setor] = {"c": centro, "z": z, "linhas": ll_linhas, "poligonos": ll_polys,
                                    "t": [round(float(v), 6) for v in np.asarray(T[6]).ravel()] + [round(T[5], 1)]}   # encaixe afim (conferência)
            if vias_exatas is not None:
                geo_todos[op][setor]["tipos"] = tipos            # 'a' ambos os lados / 's' sarjeta
                geo_todos[op][setor]["vias"] = vias_exatas       # traço de cada via da tabela
                print(op, setor, f"vias ligadas {len(vias_exatas)}/{len(p.get('vias') or [])}", flush=True)
            p["geo"] = {"c": centro, "z": z} if centro else None
            situ = "ok" if (T[4] >= 0.8 or T[5] <= 4) else "conferir"
            rel.append([op, setor, f"{T[4]:.0%}", f"{T[3]:.0%}", f"{T[5]:.1f} m", len(ll_linhas), situ])
            print(op, setor, f"nomes={T[4]:.0%} encaixe={T[3]:.0%} vias_cobertas={cob:.0%}", situ, flush=True)

    with open(os.path.join(ROOT, "geo_setores.json"), "w", encoding="utf-8") as f:
        json.dump(geo_todos, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(SITE, "dados.js"), "w", encoding="utf-8") as f:
        f.write("window.DADOS = " + json.dumps(D, ensure_ascii=False, separators=(",", ":")) + ";\n")
    with open(os.path.join(SAIDA, "relatorio_parcial.csv" if SO else "relatorio.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["operacao", "setor", "nomes_de_rua_conferem", "linhas_do_pdf_na_base", "distancia_mediana_ruas", "qtd_linhas", "situacao"])
        w.writerows(rel)
    nomear_linhas(base)
    exportar_mymaps()
    print("OK")


def nomear_linhas(base=None):
    """Grava em geo_setores.json o nome da rua de cada traço do desenho (pela base de ruas)."""
    base = base or Base()
    arq = os.path.join(ROOT, "geo_setores.json")
    geo = json.load(open(arq, encoding="utf-8"))
    for op, setores in geo.items():
        for setor, g in setores.items():
            nomes = []
            for L in g.get("linhas", []):
                P = np.array([(lon * KX, lat * KY) for lat, lon in L])
                if len(P) > 1:
                    P = amostrar(P, 5.0)
                d, idx = base.arvore.query(P)
                votos = {}
                for dist, i in zip(d, idx):
                    if dist < 8:
                        ni = base.segs[base.dono[i]][0]
                        votos[ni] = votos.get(ni, 0) + 1
                nomes.append(base.nomes_originais[max(votos, key=votos.get)] if votos else "")
            g["nomes"] = nomes
    json.dump(geo, open(arq, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("nomes das ruas gravados")


if __name__ == "__main__":
    if "--so-kml" in sys.argv:
        exportar_mymaps()
    elif "--nomes" in sys.argv:
        nomear_linhas()
    else:
        main()
