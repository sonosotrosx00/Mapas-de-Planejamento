"""Acha, para cada via da tabela de cada setor, o trecho exato da linha desenhada (para o botão "Mapa").

Fontes, nesta ordem:
  1. nome da rua na base de ruas (cache_cbl/ruas.js), comparando o nome sem o tipo (Rua, Passagem...);
  2. nome da rua escrito no próprio mapa do PDF (posição e direção do texto);
  3. trecho inicial e trecho final: corta a via entre as duas ruas que cruzam; se a via não foi achada,
     pega o caminho da linha desenhada que vai de uma rua até a outra.
Grava em geo_setores.json, em cada setor, "vias": {índice da via: [linhas]}.

Uso: python mapear_vias.py            (depois do gerar_geo.py; depois rode gerar_site.py --data)
     python mapear_vias.py 01.11 01.27 (só alguns setores, para teste: mostra o resultado e não grava)
"""
import json, os, sys
from difflib import SequenceMatcher
from functools import lru_cache
import numpy as np
import pymupdf as fitz
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

import cv2
import gerar_geo as g

TIPOS = {"rua", "avenida", "travessa", "passagem", "alameda", "vila", "estrada", "rodovia", "conjunto", "beco",
         "viela", "quadra", "av", "tv", "r", "pass", "al", "trav", "psg", "de", "da", "do", "das", "dos", "e"}
FIM = ("fim do logradouro", "fim", "final")


GENERICOS = ("acesso", "rua sem nome", "sem nome", "ponte", "viela", "beco")


def principal(nome):
    """Nome sem o complemento entre parênteses, exceto quando o nome é genérico ("Acesso (P/ ...)")."""
    nome = str(nome or "")
    antes = nome.split("(")[0]
    return nome if g.chave(antes) in GENERICOS else antes


def palavras(nome):
    nome = principal(nome)
    return [t for t in g.chave(nome).split() if len(t) > 1 and t not in TIPOS]


@lru_cache(maxsize=None)
def mesma(a, b):
    if not a or not b:
        return False
    if g.chave(principal(a)) == g.chave(principal(b)):
        return True
    pa, pb = set(palavras(a)), set(palavras(b))
    if not pa or not pb:
        return False
    # erro de digitação entre o PDF e a base ("Virgílio"/"Virgillo", "Ferreira"/"Fereira"):
    # palavra parecida (>= 85%) conta como igual; números e palavras curtas têm de ser iguais
    def igual(x, y):
        if x == y:
            return True
        if len(x) < 5 or len(y) < 5 or x.isdigit() or y.isdigit():
            return False
        return SequenceMatcher(None, x, y).ratio() >= 0.85
    pb_l = list(pb)
    usados = set()
    comum = 0
    for x in pa:
        for k, y in enumerate(pb_l):
            if k not in usados and igual(x, y):
                usados.add(k); comum += 1
                break
    return comum / (len(pa) + len(pb) - comum) >= 0.6


def rotulos_mapa(page):
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            t = "".join(s["text"] for s in l["spans"]).strip()
            x0, y0, x1, y1 = l["bbox"]
            tam = max(s["size"] for s in l["spans"]) if l["spans"] else 0
            if len(t) >= 3 and y1 < g.LIMITE_MAPA_Y and tam <= 12:
                out.append((t, ((x0 + x1) / 2, (y0 + y1) / 2), l["dir"], tam))
    return out


def mapear_setor(base, page, G, vias):
    A = np.array(G["t"][:6]).reshape(2, 3)
    s = float(np.hypot(*A[:, 0]))
    T = (s, 0, 0, 0, 0, G["t"][6], A)
    linhas = [np.array([(lo * g.KX, la * g.KY) for la, lo in L]) for L in G["linhas"] if len(L) >= 2]
    if not linhas:
        return {}
    # nós: a linha desenhada amostrada a cada 4 m
    N, dono, pos, D = [], [], [], []
    for k, L in enumerate(linhas):
        P = g.amostrar(L, 4.0)
        d = np.gradient(P, axis=0)
        d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        N.append(P); D.append(d); dono += [k] * len(P); pos += list(range(len(P)))
    N = np.vstack(N); D = np.vstack(D); dono = np.array(dono); pos = np.array(pos)
    arv = cKDTree(N)
    # grafo: vizinhos na mesma linha + encostos entre linhas (esquinas)
    ii, jj, ww = [], [], []
    for a in range(len(N) - 1):
        if dono[a] == dono[a + 1]:
            ii.append(a); jj.append(a + 1); ww.append(float(np.hypot(*(N[a + 1] - N[a]))))
    for a, b in arv.query_pairs(6.0):
        if dono[a] != dono[b]:
            ii.append(a); jj.append(b); ww.append(float(np.hypot(*(N[b] - N[a]))) + 0.5)
    grafo = coo_matrix((ww + ww, (ii + jj, jj + ii)), shape=(len(N), len(N))).tocsr()

    # base de ruas desta área
    xa, ya = N.min(0) - 800
    xb, yb = N.max(0) + 800
    sel = np.where((base.pts[:, 0] > xa) & (base.pts[:, 0] < xb) & (base.pts[:, 1] > ya) & (base.pts[:, 1] < yb))[0]
    nomes_base = np.array([base.segs[base.dono[i]][0] for i in sel]) if len(sel) else np.array([], int)
    # cada nó da linha desenhada recebe o nome da rua da base MAIS PERTO (mesma direção, até 12 m);
    # assim uma rua paralela ao lado não "pega" o nome da outra
    nome_no = np.full(len(N), -1)
    if len(sel):
        dist, idx = cKDTree(base.pts[sel]).query(N, k=12, distance_upper_bound=12.0)
        for k in range(len(N)):
            for dd, j in zip(dist[k], idx[k]):
                if not np.isfinite(dd):
                    break
                if abs(float(np.dot(D[k], base.dir[sel[j]]))) > 0.8:
                    nome_no[k] = nomes_base[j]
                    break
    rots = rotulos_mapa(page)
    cache = {}
    rotulo = {}                                            # nós onde o nome da rua está escrito no PDF

    def crescer(sementes, pode):
        """anda pela linha a partir das sementes, seguindo a mesma direção, só por nós permitidos"""
        vistos = set(sementes); fila = list(sementes)
        while fila:
            k = fila.pop()
            for j in grafo.indices[grafo.indptr[k]:grafo.indptr[k + 1]]:
                if j not in vistos and abs(float(np.dot(D[j], D[k]))) > 0.9 and pode(j):
                    vistos.add(j); fila.append(j)
        return vistos

    def achar(nome):
        """(pontos de referência da rua no mundo, nós desenhados dessa rua)"""
        if nome in cache:
            return cache[nome]
        ref, nos, rot_nos = [], set(), set()
        ids = set(ni for ni in set(nomes_base.tolist()) if mesma(nome, base.nomes_originais[ni]))
        if ids:
            ref.append(base.pts[sel[np.isin(nomes_base, list(ids))]])
            nos = set(np.nonzero(np.isin(nome_no, list(ids)))[0].tolist())
        for t, (cx, cy), (dx, dy), tam in rots:
            if not mesma(nome, t):
                continue
            c = np.array(g.p2w(T, cx, cy), float)
            p2 = np.array(g.p2w(T, cx + dx, cy + dy), float)
            d = (p2 - c) / max(1e-9, float(np.hypot(*(p2 - c))))
            R = max(30.0, 1.5 * tam * s)
            sementes = [k for k in arv.query_ball_point(c, R)
                        if abs(float(np.dot(D[k], d))) > 0.8 and (nome_no[k] < 0 or nome_no[k] in ids)]
            if sementes:                                   # só o nó mais perto do nome escrito
                sementes = [min(sementes, key=lambda k: np.hypot(*(N[k] - c)))]
                nos |= set(sementes); rot_nos |= set(sementes)
            ref.append(c[None, :])
        if nos:                                            # completa onde a base não tem nome
            nos = crescer(nos, lambda j: nome_no[j] < 0 or nome_no[j] in ids)
            ref.append(N[sorted(nos)])
        out = (np.vstack(ref) if ref else None, nos)
        cache[nome] = out
        rotulo[nome] = rot_nos
        return out

    def caminho(fontes, alvos, dentro=None):
        if not fontes or not alvos:
            return None
        Gm = grafo
        if dentro is not None:                             # andar fora da via custa mais
            C = grafo.tocoo()
            fora = ~(np.isin(C.row, list(dentro)) & np.isin(C.col, list(dentro)))
            Gm = coo_matrix((np.where(fora, C.data * 4, C.data), (C.row, C.col)), shape=C.shape).tocsr()
        dist, pred, _ = dijkstra(Gm, indices=sorted(fontes), return_predecessors=True, min_only=True)
        alvos = [a for a in alvos if np.isfinite(dist[a])]
        if not alvos:
            return None
        b = min(alvos, key=lambda a: dist[a])
        if dist[b] > 3000:
            return None
        cam = [b]
        while pred[cam[-1]] >= 0:
            cam.append(int(pred[cam[-1]]))
        return cam[::-1]

    def pesos(dentro):
        C = grafo.tocoo()
        fora = ~(np.isin(C.row, list(dentro)) & np.isin(C.col, list(dentro)))
        return coo_matrix((np.where(fora, C.data * 4, C.data), (C.row, C.col)), shape=C.shape).tocsr()

    def caminho_pela_via(A_, B_, S):
        """caminho da rua inicial até a final que obrigatoriamente passa pela via (nós S)"""
        if not A_ or not B_ or not S:
            return None
        Gm = pesos(S)
        da, pa, _ = dijkstra(Gm, indices=sorted(A_), return_predecessors=True, min_only=True)
        db, pb, _ = dijkstra(Gm, indices=sorted(B_), return_predecessors=True, min_only=True)
        cand = [k for k in S if np.isfinite(da[k]) and np.isfinite(db[k])]
        if not cand:
            return None
        k = min(cand, key=lambda x: da[x] + db[x])
        if da[k] + db[k] > 4000:
            return None
        ida = [k]
        while pa[ida[-1]] >= 0:
            ida.append(int(pa[ida[-1]]))
        volta = [k]
        while pb[volta[-1]] >= 0:
            volta.append(int(pb[volta[-1]]))
        return ida[::-1] + volta[1:]

    def caminho_na_via(A_, B_, S, minimo=15.0):
        """da esquina A até a esquina B pela via; esquinas a menos de `minimo` m uma da outra não servem"""
        Gm = pesos(S)
        da, pa, _ = dijkstra(Gm, indices=sorted(A_), return_predecessors=True, min_only=True)
        alvos = [b for b in B_ if np.isfinite(da[b]) and minimo <= da[b] <= 3000]
        if not alvos:
            return None
        b = min(alvos, key=lambda x: da[x])
        cam = [b]
        while pa[cam[-1]] >= 0:
            cam.append(int(pa[cam[-1]]))
        return cam[::-1]

    def perto(ref, nos=None, r=30.0):
        if ref is None:
            return set()
        d, _ = cKDTree(ref).query(N, distance_upper_bound=r)
        ok = set(np.nonzero(np.isfinite(d))[0].tolist())
        return ok & nos if nos is not None else ok

    def enxuta(idx):
        """lista de nós -> linha [lat, lon] simplificada (tolerância 1 m)"""
        P = N[idx].astype(np.float32).reshape(-1, 1, 2)
        P = cv2.approxPolyDP(P, 1.0, False).reshape(-1, 2) if len(idx) > 2 else N[idx]
        return [list(g.latlon(*q)) for q in P]

    def em_linhas(nos):
        """nós -> linhas (pedaços seguidos da mesma linha desenhada)"""
        nos = sorted(nos, key=lambda k: (dono[k], pos[k]))
        out, atual = [], []
        for k in nos:
            if atual and (dono[k] != dono[atual[-1]] or pos[k] != pos[atual[-1]] + 1):
                if len(atual) >= 2:
                    out.append(atual)
                atual = []
            atual.append(k)
        if len(atual) >= 2:
            out.append(atual)
        return [enxuta(c) for c in out]

    def de_caminho(cam):
        return [enxuta(list(cam))] if cam and len(cam) >= 2 else []

    def comprimento(ls):
        tot = 0.0
        for L in ls:
            P = np.array([(lo * g.KX, la * g.KY) for la, lo in L])
            tot += float(np.hypot(*np.diff(P, axis=0).T).sum()) if len(P) > 1 else 0.0
        return tot

    def encosta(ls, ref, r=45.0):
        """alguma ponta do trecho fica perto da rua de referência?"""
        if ref is None:
            return True
        arvr = cKDTree(ref)
        for L in ls:
            for la, lo in (L[0], L[-1]):
                if np.isfinite(arvr.query([lo * g.KX, la * g.KY], distance_upper_bound=r)[0]):
                    return True
        return False

    def pontas_ok(ls, ref_a, ref_b, r=25.0):
        """com as duas referências: uma ponta perto de cada uma (pontas diferentes)"""
        ends = [np.array([L[k][1] * g.KX, L[k][0] * g.KY]) for L in ls for k in (0, -1)]
        def perto_de(p, ref):
            return np.isfinite(cKDTree(ref).query(p, distance_upper_bound=r)[0])
        if ref_a is not None and ref_b is not None:
            return any(perto_de(e1, ref_a) and perto_de(e2, ref_b)
                       for x, e1 in enumerate(ends) for y, e2 in enumerate(ends) if x != y)
        for ref in (ref_a, ref_b):
            if ref is not None and not any(perto_de(e, ref) for e in ends):
                return False
        return True

    def reto(cam):
        """caminho sem voltas (comprimento até 1,35x a distância em linha reta)"""
        P = N[cam]
        L = float(np.hypot(*np.diff(P, axis=0).T).sum())
        return L <= 1.35 * float(np.hypot(*(P[-1] - P[0]))) + 20

    res = {}
    for i, v in enumerate(vias):
        nome, ini, fim = (list(v) + ["", "", ""])[:3]
        _, S = achar(nome)
        # trecho com o mesmo nome da via (ramal da própria rua) não serve para cortar
        ref_i = achar(ini)[0] if ini and g.chave(ini) not in FIM and not mesma(ini, nome) else None
        ref_f = achar(fim)[0] if fim and g.chave(fim) not in FIM and not mesma(fim, nome) else None
        ls = []
        if ref_i is not None and ref_f is not None and mesma(ini, fim):
            # sai e volta para a mesma rua (passagem em "U" ou beco): o pedaço da via que encosta nela
            ref_f = None
        if ref_i is not None and ref_f is not None:
            # de uma rua até a outra, preferindo andar pela via (nós com o nome dela)
            # começa/termina na esquina: o mais perto possível da rua do trecho inicial/final
            A_ = perto(ref_i, r=8.0) or perto(ref_i, r=25.0)
            B_ = perto(ref_f, r=8.0) or perto(ref_f, r=25.0)
            cam = caminho_pela_via(A_, B_, S) if S else caminho(A_, B_)
            if cam and len(cam) >= 3:
                na_via = sum(1 for k in cam if k in S) / len(cam) if S else 0.0
                if (S and na_via >= 0.3) or (not S and reto(cam)):
                    ls = de_caminho(cam)
            if not ls and S and (A_ & S) and (B_ & S):
                # as ruas inicial e final se encontram perto da via: em vez do atalho entre elas, anda pela
                # via da esquina com a rua inicial até a esquina com a rua final
                cam = caminho_na_via(A_ & S, B_ & S, S)
                if cam and len(cam) >= 3 and sum(1 for k in cam if k in S) / len(cam) >= 0.9:
                    ls = de_caminho(cam)
                    if comprimento(ls) < 40:
                        ls = []                            # pedaço curto demais para ter certeza
        elif S:
            # um lado só (o outro é "fim do logradouro"/a própria rua) ou nenhum: o pedaço da via que encosta nele
            sub = grafo[sorted(S)][:, sorted(S)]
            ncomp, rot = connected_components(sub, directed=False)
            lista = sorted(S)
            comps = [set(lista[k] for k in np.nonzero(rot == c)[0]) for c in range(ncomp)]
            lado = perto(ref_i, S) or perto(ref_f, S)
            escolhidos = [c for c in comps if c & lado] if lado else ([max(comps, key=len)] if comps else [])
            # mais de um pedaço separado encostando na mesma rua: não dá para saber qual é; fica sem botão
            if len(escolhidos) > 1:
                # o pedaço onde o nome da via está escrito no PDF
                com_nome = [c for c in escolhidos if c & rotulo.get(nome, set())]
                if len(com_nome) == 1:
                    escolhidos = com_nome
            ls = em_linhas(escolhidos[0]) if len(escolhidos) == 1 else []
        # trava: o trecho tem de ir do trecho inicial ao final (quando se sabe onde ficam) e ter tamanho
        # razoável; senão a via fica sem o botão, em vez de mostrar errado
        if ls and comprimento(ls) >= 15 and pontas_ok(ls, ref_i, ref_f):
            res[str(i)] = ls
    # duas vias de nomes diferentes no MESMO trecho: não dá para saber qual está certa; as duas ficam sem botão
    def amostras(ls):
        return np.vstack([g.amostrar(np.array([(lo * g.KX, la * g.KY) for la, lo in L]), 2.0) for L in ls])
    chaves = list(res)
    A_ = {k: amostras(res[k]) for k in chaves}
    tirar = set()
    for x in range(len(chaves)):
        for y in range(x + 1, len(chaves)):
            a, b = chaves[x], chaves[y]
            na, nb = vias[int(a)][0], vias[int(b)][0]
            if g.chave(na) == g.chave(nb):
                continue
            da, _ = cKDTree(A_[b]).query(A_[a]); db, _ = cKDTree(A_[a]).query(A_[b])
            if min(float((da < 3).mean()), float((db < 3).mean())) > 0.5:
                tirar.update((a, b))
    for k in tirar:
        del res[k]
    return res


def main():
    so = [a for a in sys.argv[1:] if not a.startswith("-")]
    s = open(os.path.join(g.SITE, "dados.js"), encoding="utf-8").read()
    D = json.loads(s[len("window.DADOS = "):-2])
    arq_geo = os.path.join(g.ROOT, "geo_setores.json")
    geo = json.load(open(arq_geo, encoding="utf-8"))
    base = g.Base()
    tot = achadas = 0
    for op, arquivo, _ in g.OPS:
        if op not in D:
            continue
        doc = fitz.open(os.path.join(g.ROOT, arquivo))
        paginas = [i for i in range(doc.page_count) if "VIA ATENDIDA" not in doc[i].get_text()]
        for p, pg in zip(D[op], paginas):
            st = p["h"]["SETOR"]
            if so and st not in so:
                continue
            G = geo.get(op, {}).get(st)
            if not G or "t" not in G:
                continue
            if "tipos" in G:
                # varrição: cada via já tem o seu traço exato, tirado do próprio PDF (gerar_geo.py)
                n = len(p.get("vias") or [])
                tot += n; achadas += len(G.get("vias") or {})
                continue
            r = mapear_setor(base, doc[pg], G, p.get("vias") or [])
            G["vias"] = r
            if so and os.environ.get("MV_SAIDA"):            # teste: guarda à parte
                teste = json.load(open(os.environ["MV_SAIDA"], encoding="utf-8")) if os.path.exists(os.environ["MV_SAIDA"]) else {}
                teste.setdefault(op, {})[st] = r
                json.dump(teste, open(os.environ["MV_SAIDA"], "w", encoding="utf-8"))
            n = len(p.get("vias") or [])
            tot += n; achadas += len(r)
            faltam = [p["vias"][i][0] for i in range(n) if str(i) not in r]
            print(op, st, f"{len(r)}/{n}", ("faltam: " + "; ".join(faltam[:6])) if faltam else "", flush=True)
    print(f"vias com mapa: {achadas}/{tot} ({achadas / max(1, tot):.0%})")
    if not so:
        json.dump(geo, open(arq_geo, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print("gravado em geo_setores.json")


if __name__ == "__main__":
    main()
