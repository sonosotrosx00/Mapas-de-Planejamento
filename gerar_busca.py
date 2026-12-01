"""Gera site/geo/busca.json para a consulta por endereço do site:
  - ruas: nome e traçado de cada rua do shape de ruas da operação (v3_Mapa_Belem_v06_10_2026)
  - bairros: limites dos bairros (IBGE, Censo 2022), para achar o trecho da rua pelo bairro do CEP
  - coleta: área de cada setor da coleta domiciliar. Fonte: a base do QGIS
      (base_planejamento/planejamento_belem.gpkg, camada coleta_setores), que é onde as áreas são
      mantidas; sem a base, o shape COLETA_BELEM (UTM 22S/SIRGAS 2000).

Uso:  python gerar_busca.py
"""
import json, math, os, sqlite3, struct
import cv2
import numpy as np
import gerar_geo as g

ROOT = os.path.dirname(os.path.abspath(__file__))


def simplificar(P, tol):
    if len(P) <= 2:
        return P
    return cv2.approxPolyDP(P.astype(np.float32).reshape(-1, 1, 2), tol, False).reshape(-1, 2).astype(float)


# ---- shape COLETA_BELEM (polígonos dos setores da coleta domiciliar, UTM zona 22 Sul) ----
def utm_para_latlon(E, N, zona=22, sul=True):
    a=6378137.0; f=1/298.257222101; k0=0.9996; e2=f*(2-f); ep2=e2/(1-e2)
    x=E-500000.0; y=N-(10000000.0 if sul else 0)
    M=y/k0; mu=M/(a*(1-e2/4-3*e2**2/64-5*e2**3/256))
    e1=(1-math.sqrt(1-e2))/(1+math.sqrt(1-e2))
    p1=mu+(3*e1/2-27*e1**3/32)*math.sin(2*mu)+(21*e1**2/16-55*e1**4/32)*math.sin(4*mu)+(151*e1**3/96)*math.sin(6*mu)+(1097*e1**4/512)*math.sin(8*mu)
    N1=a/math.sqrt(1-e2*math.sin(p1)**2); T1=math.tan(p1)**2; C1=ep2*math.cos(p1)**2; R1=a*(1-e2)/(1-e2*math.sin(p1)**2)**1.5; D=x/(N1*k0)
    lat=p1-(N1*math.tan(p1)/R1)*(D**2/2-(5+3*T1+10*C1-4*C1**2-9*ep2)*D**4/24+(61+90*T1+298*C1+45*T1**2-252*ep2-3*C1**2)*D**6/720)
    lon=(D-(1+2*T1+C1)*D**3/6+(5-2*C1+28*T1-3*C1**2+8*ep2+24*T1**2)*D**5/120)/math.cos(p1)
    return math.degrees(lat), (zona*6-183)+math.degrees(lon)
def ler_coleta(F):
    d=open(F+".dbf","rb"); hd=d.read(32); n=struct.unpack("<I",hd[4:8])[0]; hl,rl=struct.unpack("<HH",hd[8:12]); campos=[]
    while True:
        c=d.read(32)
        if c[0]==0x0D: break
        campos.append((c[:11].split(bytes([0]))[0].decode("utf-8"), c[16]))
    d.seek(hl); at=[]
    for _ in range(n):
        r=d.read(rl); pos=1; o={}
        for nm,ln in campos: o[nm]=r[pos:pos+ln].decode("utf-8","replace").strip(); pos+=ln
        at.append(o)
    s=open(F+".shp","rb").read(); pos=100; gs=[]
    while pos<len(s):
        _,ln=struct.unpack(">ii",s[pos:pos+8]); c=s[pos+8:pos+8+ln*2]; pos+=8+ln*2
        if struct.unpack("<i",c[:4])[0]==0: gs.append([]); continue
        np_,npt=struct.unpack("<ii",c[36:44]); partes=list(struct.unpack(f"<{np_}i",c[44:44+4*np_]))
        pts=struct.unpack(f"<{2*npt}d",c[44+4*np_:44+4*np_+16*npt]); pts=[(pts[2*i],pts[2*i+1]) for i in range(npt)]
        gs.append([[utm_para_latlon(*p) for p in pts[a:b]] for a,b in zip(partes,partes[1:]+[npt])])
    return at, gs



BASE_GPKG = os.path.join(ROOT, "base_planejamento", "planejamento_belem.gpkg")


def _wkb_poligonos(b, o=0):
    """WKB (Polygon / MultiPolygon, com ou sem Z/M) -> lista de anéis [(lat, lon), ...]."""
    fim = "<" if b[o] == 1 else ">"
    tipo = struct.unpack_from(fim + "I", b, o + 1)[0]
    o += 5
    dim = 2
    if tipo & 0x80000000 or 1000 <= tipo % 0x80000000 < 2000:      # Z
        dim = 3
    if 3000 <= tipo < 4000:                                          # ZM
        dim = 4
    if 2000 <= tipo < 3000:                                          # M
        dim = 3
    base = (tipo & 0x0FFFFFFF) % 1000
    aneis = []
    if base == 3:
        n = struct.unpack_from(fim + "I", b, o)[0]; o += 4
        for _ in range(n):
            m = struct.unpack_from(fim + "I", b, o)[0]; o += 4
            pts = struct.unpack_from(fim + "%dd" % (m * dim), b, o); o += 8 * m * dim
            aneis.append([(pts[i * dim + 1], pts[i * dim]) for i in range(m)])
        return aneis, o
    if base == 6:
        n = struct.unpack_from(fim + "I", b, o)[0]; o += 4
        for _ in range(n):
            a, o = _wkb_poligonos(b, o)
            aneis += a
        return aneis, o
    raise ValueError("geometria não suportada: %d" % tipo)


def ler_areas_gpkg(arq=BASE_GPKG, camada="coleta_setores"):
    """Áreas dos setores na base do QGIS: [(setor, [anéis (lat, lon)])]."""
    con = sqlite3.connect(arq)
    col = con.execute("select column_name from gpkg_geometry_columns where table_name=?", (camada,)).fetchone()[0]
    out = []
    cols = [r[1] for r in con.execute(f'pragma table_info("{camada}")')]
    extra = all(c in cols for c in ("no_pdf", "dias", "horario", "turno", "frequencia", "tipo"))
    sql = f'select setor, "{col}"' + (", no_pdf, dias, horario, turno, frequencia, tipo" if extra else "") + f' from "{camada}" where "{col}" is not null'
    for linha in con.execute(sql):
        setor, blob = linha[0], linha[1]
        flags = blob[3]
        env = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(flags >> 1) & 7]
        aneis, _ = _wkb_poligonos(blob, 8 + env)
        info = None
        # setor que não está no PDF (ex.: 17.01 e 17.02, difícil acesso): a consulta usa os dados da base
        # (vindos do shape COLETA_BELEM): dias, horário, turno, frequência e tipo
        if extra and str(linha[2]).strip().lower() in ("não", "nao", "n"):
            info = {"dias": linha[3], "horario": linha[4], "turno": linha[5], "frequencia": linha[6], "tipo": linha[7]}
        out.append((setor, aneis, info))
    con.close()
    return out


def main():
    nomes, segs = g.ler_shape_ruas()
    por_nome = {}
    for k, P in segs:
        Q = simplificar(P, 1.5)                      # metros
        por_nome.setdefault(k, []).append([[round(float(y) / g.KY, 5), round(float(x) / g.KX, 5)] for x, y in Q])
    ruas = [[nomes[k], Ls] for k, Ls in sorted(por_nome.items(), key=lambda t: nomes[t[0]])]
    t = open(os.path.join(ROOT, "cache_cbl", "bairros_belem.js"), encoding="utf-8").read()
    bairros = []
    for f in json.loads(t[t.index("{"):t.rindex("}") + 1])["features"]:
        geo = f["geometry"]
        polys = [geo["coordinates"]] if geo["type"] == "Polygon" else geo["coordinates"]
        out = []
        for pol in polys:
            aneis = []
            for anel in pol:
                A = np.array([(x * g.KX, y * g.KY) for x, y in anel])
                A = simplificar(A, 5.0)
                aneis.append([[round(float(y) / g.KY, 5), round(float(x) / g.KX, 5)] for x, y in A])
            out.append(aneis)
        bairros.append([f["properties"]["bairro"], out])
    coleta = []
    arq_c = os.path.join(ROOT, "COLETA_BELEM", "COLETA_BELEM")
    if os.path.exists(BASE_GPKG):
        fonte, areas = "base do QGIS", ler_areas_gpkg()
    elif os.path.exists(arq_c + ".shp"):
        fonte, areas = "shape COLETA_BELEM", [(a["Setor"], aneis, None) for a, aneis in zip(*ler_coleta(arq_c))]
    else:
        fonte, areas = "nenhuma", []
    for setor, aneis, info in areas:
        out = []
        for anel in aneis:
            A = np.array([(lo * g.KX, la * g.KY) for la, lo in anel])
            A = simplificar(A, 2.0)
            out.append([[round(float(y) / g.KY, 5), round(float(x) / g.KX, 5)] for x, y in A])
        coleta.append([setor, out] + ([info] if info else []))
    print("áreas da coleta:", fonte)
    arq = os.path.join(ROOT, "site", "geo", "busca.json")
    with open(arq, "w", encoding="utf-8") as f:
        json.dump({"ruas": ruas, "bairros": bairros, "coleta": coleta}, f, ensure_ascii=False, separators=(",", ":"))
    print(len(ruas), "ruas,", len(bairros), "bairros,", len(coleta), "setores de coleta,", os.path.getsize(arq) // 1024, "KB")


if __name__ == "__main__":
    main()
