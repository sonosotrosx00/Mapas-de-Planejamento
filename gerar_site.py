"""Gera os dados (site/dados.js) e os mapas (site/mapas/) a partir dos PDFs.

Uso:  python gerar_site.py            (dados + mapas; pula imagens que já existem)
      python gerar_site.py --data     (só os dados)
      python gerar_site.py --refazer  (recria todas as imagens)
Depois rode:  python gerar_geo.py     (geometria para o My Maps)

Para cada setor são gerados:
  mapas/<op>/<setor>.jpg    mapa em alta resolução (3368 px) — ampliar e baixar
  mapas/<op>/<setor>-p.jpg  prévia leve (1400 px) — mostrada na página do setor
O PDF do setor é montado no próprio aparelho (mapa + página com as vias).

Requer: pip install pymupdf pillow
"""
import hashlib, json, math, os, re, sys
from corrigir_vias import corrigir_via, corrigir_rotulo, NOMES_ERRADOS_NA_ORIGEM


def _nomes_certos():
    """Todos os nomes de via já corrigidos (site/dados.js): um pedaço de rótulo que aparece num nome certo
    não é trocado (ex.: "Vicente" de "Passagem São Vicente")."""
    try:
        t = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site", "dados.js"), encoding="utf-8").read()
        D = json.loads(t[t.index("{"):t.rindex("}") + 1])
        return sorted({c for op in D for p in D[op] for v in p["vias"] for c in v if isinstance(c, str) and c})
    except Exception:
        return []


NOMES_CERTOS = _nomes_certos()
import pymupdf as fitz
from PIL import Image

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "site")
ONLY_DATA = "--data" in sys.argv
REFAZER = "--refazer" in sys.argv

OPS = [
    ("domiciliar", "Mapa Coleta - Operação.pdf", {"<": "ti", "=": "tt", "[": "tí", "]": "tí"}),
    ("mutirao", "Mapa Mutirão - Operação.pdf", {"2": "ti", "=": "tt", "[": "tí", "]": "tí"}),
    ("varricao", "Mapa Coleta - Varrição.pdf", {"2": "ti", "3": "tt", "I": "tí"}),
]

# colunas da tabela de vias: onde cada célula começa (x, pt) e onde cada coluna termina
COLUNAS = {
    "domiciliar": ([58.5, 286.0, 513.5], [283, 510]),
    "mutirao": ([58.5, 286.0, 513.5], [283, 510]),
    # varrição tem a coluna LADO (texto centralizado, sem início fixo)
    "varricao": ([44.3, 271.8, 499.3, None], [269, 497, 726]),
}

# Correções de texto do cabeçalho (o PDF vem sem acento / com erro)
CORRIGE_CAMPO = [
    (r"\bIMPAR\b", "ÍMPAR"),
    (r"\bDIARIA\b", "DIÁRIA"),
    (r"\bOPERACIONAL DO SERVIÇOS\b", "OPERACIONAL DOS SERVIÇOS"),
]

# Nomes que vêm cortados na planilha que gerou o PDF (o resto do texto não existe no PDF).
# Completados a partir das outras colunas da mesma linha. Um nome cortado é trocado pelo
# nome completo que começa igual; se nenhum servir, ganha "…" no fim para indicar o corte.
NOMES_COMPLETOS = [
    "Rua Sem Nome (Entre Passagem Coronel Moisés e Passagem Ana Deusa)",
    "Rua Sem Nome (entre R. Quadra A Morada de Deus I x Pass. Piraiba de Assunção)",
    "Rua Sem Nome (Entre Rua Professor Nelson Ribeiro e Travessa Coronel Luíz Bentes)",
    "Rua Sem Nome (Entre Passagem Praina e R Sem Nome (Entre R Prof Nelson Ribeiro e Tv Coronel Luíz Bentes))",
    "Rua Sem Nome 1 - Praia Grande (entre a Av. Franklin de Menezes x R. Aristides Nobrega)",
    "Rua Sem Nome 2 - Praia Grande (entre a Av. Franklin de Menezes x R. Aristides Nobrega)",
    "Rua Sem Nome 3 - Praia Grande (entre a Av. Franklin de Menezes x R. Aristides Nobrega)",
    "Rua Sem Nome (Entre Canal Agua Cristal e Passagem Elcione Barbalho)",
    "Rua Sem Nome 1 (acesso pela R. Cel. Juvêncio Sarmento, alt. do n° 175)",
    "Rua Sem Nome 2 (acesso pela R. Cel. Juvêncio Sarmento, alt. do n° 175)",
    "Rua Sem Nome (Acesso pela Avenida Engenheiro Fernando Guilhon)",
    "Rua Sem Nome (Entre Passagem Cameta e Rua Professor Nelson Ribeiro)",
    "Rua Sem Nome (Entre Passagem Mena Barreto e Rua Sem Nome 2 (Acesso pela Passagem Mena Barreto))",
    "Rua Sem Nome (Entre R Sem N (Acs pela Est Acampamento) e R Sem N 2 (Acs pela Pass Mena Barreto))",
    "Rua Sem Nome 1 (Entre Alameda Dinan Coelho e Alameda Coronel Ernesto Coelho)",
    "Rua Sem Nome 2 (Entre Alameda Dinan Coelho e Alameda Coronel Ernesto Coelho)",
]


def completa(cel):
    if cel.count("(") == cel.count(")"):
        return cel
    c = [n for n in NOMES_COMPLETOS if n.startswith(cel)]
    if len(c) == 1:
        return c[0]
    return cel.rstrip() + "…"


def fix_line(spans, lig):
    out = ""
    for i, sp in enumerate(spans):
        t = sp["text"]
        if i > 0 and t and t[0] in lig:
            t = lig[t[0]] + t[1:]
        out += t
    return re.sub(r"\s+", " ", out).strip()


def lines(page, lig):
    res = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            if abs(l["dir"][0] - 1) > 0.01:
                continue
            s = fix_line(l["spans"], lig)
            if s:
                res.append((l["bbox"], s))
    return res


def header(page, lig):
    ls = lines(page, lig)
    labels = sorted((bb[0], s) for bb, s in ls if 565 < bb[1] < 575)
    vals = [(bb[0], s) for bb, s in ls if bb[1] > 578]
    h = {}
    for x, s in sorted(vals):
        cands = [lab for lx, lab in labels if lx <= x + 10]
        if not cands:
            continue
        lab = cands[-1]
        s = re.sub(r"^(EQUIPE|SEMANA):\s*", "", s)
        if lab == "LEGENDA":
            continue                                 # legenda das cores do mapa, não é dado do setor
        h[lab] = (h.get(lab, "") + " " + s).strip()
    for k in h:
        for a, b in CORRIGE_CAMPO:
            h[k] = re.sub(a, b, h[k])
    return h


def _ch(t):
    import unicodedata
    t = unicodedata.normalize("NFD", t).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def bairros(page):
    """Reserva para setor sem geometria: nomes de bairro impressos no mapa (texto grande, cinza claro).
    A fonte do PDF troca "ti" por ":" ("Fá:ma" = Fátima); só ficam nomes que existem na lista do IBGE."""
    oficiais = {}
    for nome, _ in BAIRROS_POL:
        oficiais[_ch(nome)] = nome
        m = re.search(r"\((.+)\)", nome)            # "Montese (Terra Firme)" também vale como "Terra Firme"
        if m:
            oficiais[_ch(m.group(1))] = nome
    linhas = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            sp = [s for s in l["spans"] if s["size"] > 20 and s["color"] == 0xB4B4B4 and s["bbox"][1] < 560]
            if sp:
                t = "".join(s["text"] for s in sp).replace(":", "ti").strip()
                linhas.append((l["bbox"][1], l["bbox"][0], t))
    linhas.sort()
    achados, usados = set(), set()
    for i, (y, x, t) in enumerate(linhas):
        if i in usados:
            continue
        if _ch(t) in oficiais:
            achados.add(oficiais[_ch(t)]); continue
        for j in range(i + 1, len(linhas)):         # nome quebrado em duas linhas
            y2, x2, t2 = linhas[j]
            if j not in usados and 0 < y2 - y < 40 and abs(x2 - x) < 80 and _ch(t + " " + t2) in oficiais:
                achados.add(oficiais[_ch(t + " " + t2)]); usados.add(j); break
    return sorted(achados)


def table(page, lig, op="domiciliar"):
    """Linhas da tabela de vias. Letras que 'vazam' da célula para a coluna vizinha
    (texto contínuo, sem espaço) continuam na célula de origem."""
    inicio, limites = COLUNAS[op]
    ncol = len(inicio)
    rows = {}
    for b in page.get_text("rawdict")["blocks"]:
        for l in b.get("lines", []):
            if abs(l["dir"][0] - 1) > 0.01 or l["bbox"][1] < 25:
                continue
            y = round(l["bbox"][1])
            key = next((k for k in rows if abs(k - y) <= 2), y)
            r = rows.setdefault(key, [""] * ncol)
            col_ant, x1_ant = None, None
            for si, sp in enumerate(l["spans"]):
                for ci, ch in enumerate(sp["chars"]):
                    c = ch["c"]
                    if si > 0 and ci == 0 and c in lig:
                        c = lig[c]
                    x0, x1 = ch["bbox"][0], ch["bbox"][2]
                    col = sum(1 for lim in limites if x0 >= lim)
                    # cada célula começa exatamente no início da coluna (ex.: x = 286,0 / 513,5);
                    # letra fora desse ponto, colada na anterior, é continuação que "vazou"
                    if (col_ant is not None and col > col_ant and inicio[col] is not None
                            and abs(x0 - inicio[col]) > 0.3):
                        col = col_ant
                    r[col] += c
                    col_ant, x1_ant = col, x1
    out = []
    for k in sorted(rows):
        r = [re.sub(r"\s+", " ", x.replace("=", "tt").replace("ﬁ", "fi").replace("ﬂ", "fl")).strip() for x in rows[k]]
        if op == "varricao":
            # na fonte da varrição "ti" sai como 2 e "tt" como 3 no meio da palavra (Gen2l, Bi3encourt)
            r = [re.sub(r"(?<=[A-Za-zÀ-ú])3(?=[a-zà-ú])", "tt", re.sub(r"(?<=[A-Za-zÀ-ú])2(?=[a-zà-ú])", "ti", x)) for x in r]
        r = [completa(x) for x in r]
        if any(r):
            out.append(r)
    return out


FONTE_CALIBRI = r"C:\Windows\Fonts\calibri.ttf"


def corrigir_rotulos(page, trocas):
    """Troca, no próprio mapa do PDF, os rótulos de rua com nome errado (ex.: "Passagem Lindoleo Color"):
    apaga só as letras daquele rótulo (o desenho fica) e escreve o nome certo no mesmo lugar, com a mesma
    fonte, tamanho, cor e inclinação. Devolve quantos rótulos trocou."""
    alvos = []
    for b in page.get_text("rawdict")["blocks"]:
        for l in b.get("lines", []):
            texto = "".join(ch["c"] for s in l["spans"] for ch in s["chars"])
            certo = corrigir_rotulo(texto, trocas)
            if not certo or certo == texto.strip():
                continue
            s0 = l["spans"][0]
            alvos.append((l, s0, certo))
    if not alvos:
        return 0
    for l, s0, certo in alvos:
        for s in l["spans"]:
            for ch in s["chars"]:
                page.add_redact_annot(fitz.Rect(ch["bbox"]))
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)
    usar_calibri = os.path.exists(FONTE_CALIBRI)
    if usar_calibri:
        page.insert_font(fontname="calibri_corr", fontfile=FONTE_CALIBRI)
    for l, s0, certo in alvos:
        dx, dy = l["dir"]
        ang = math.degrees(math.atan2(-dy, dx))            # sentido da linha (y do PDF cresce para baixo)
        c = s0["color"]
        cor = ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255
        orig = fitz.Point(s0["origin"])
        page.insert_text(orig, certo, fontsize=s0["size"], fontname="calibri_corr" if usar_calibri else "helv",
                         color=cor, morph=(orig, fitz.Matrix(ang)))
    return len(alvos)


def salvar_jpg(pix_img, caminho, largura=None, qualidade=85):
    im = pix_img
    if largura:
        alt = round(im.height * largura / im.width)
        im = im.resize((largura, alt), Image.LANCZOS)
    # grava num arquivo temporário e troca (o Windows às vezes trava o arquivo por um instante: tenta de novo)
    import time
    tmp = caminho + ".tmp"
    for tentativa in range(10):
        try:
            im.save(tmp, "JPEG", quality=qualidade, optimize=True, progressive=True)
            os.replace(tmp, caminho)
            break
        except OSError:
            if tentativa == 9:
                raise
            time.sleep(1)


# Limites dos bairros (IBGE, Censo 2022) — cache_cbl/bairros_belem.js, do mapadeplanejamento.vercel.app
BAIRROS_POL = []
_arq_b = os.path.join(ROOT, "cache_cbl", "bairros_belem.js")
if os.path.exists(_arq_b):
    _t = open(_arq_b, encoding="utf-8").read()
    for _f in json.loads(_t[_t.index("{"):_t.rindex("}") + 1])["features"]:
        _geo = _f["geometry"]
        _polys = [_geo["coordinates"]] if _geo["type"] == "Polygon" else _geo["coordinates"]
        BAIRROS_POL.append((_f["properties"]["bairro"], [[[(y, x) for x, y in anel] for anel in pol] for pol in _polys]))


def _dentro(pt, anel):
    y, x = pt
    d = False
    j = len(anel) - 1
    for i in range(len(anel)):
        yi, xi = anel[i]; yj, xj = anel[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            d = not d
        j = i
    return d


def bairro_do_ponto(pt):
    for nome, polys in BAIRROS_POL:
        for pol in polys:
            if _dentro(pt, pol[0]) and not any(_dentro(pt, b) for b in pol[1:]):
                return nome
    return None


def bairros_pela_geometria(geo):
    """Bairros por onde passam as vias atendidas (pelo menos 10% da extensão ou 300 m).
    Trechos em cima da divisa entre dois bairros (rua que separa os bairros) não contam,
    para o bairro vizinho não entrar só por causa da rua de divisa."""
    if not BAIRROS_POL or not geo:
        return None
    ext, divisa = {}, {}
    folga = 30 / 111000                      # 30 m para cada lado da via
    for L in geo.get("linhas", []):
        for a, b in zip(L[:-1], L[1:]):
            dy, dx = b[0] - a[0], b[1] - a[1]
            comp = (dy * dy + dx * dx) ** 0.5
            if not comp:
                continue
            n = max(1, int(comp * 111000 / 20))      # pedaços de ~20 m
            ny, nx = -dx / comp * folga, dy / comp * folga
            for k in range(n):
                t = (k + .5) / n
                m = (a[0] + dy * t, a[1] + dx * t)
                nome = bairro_do_ponto(m)
                if not nome:
                    continue
                lados = {bairro_do_ponto((m[0] + ny, m[1] + nx)), bairro_do_ponto((m[0] - ny, m[1] - nx))}
                if lados == {nome}:
                    ext[nome] = ext.get(nome, 0) + comp * 111000 / n
                else:                        # rua de divisa: conta os dois lados
                    for lado in (lados | {nome}) - {None}:
                        divisa[lado] = divisa.get(lado, 0) + comp * 111000 / n
    # setor que anda mais em rua de divisa do que dentro dos bairros (ex.: só uma avenida que separa
    # bairros): os bairros dos dois lados entram
    if sum(divisa.values()) / 2 > sum(ext.values()):
        for k, v in divisa.items():
            ext[k] = ext.get(k, 0) + v
    if not ext:
        for P in geo.get("poligonos", []):
            for pt in P:
                nome = bairro_do_ponto(pt)
                if nome:
                    ext[nome] = ext.get(nome, 0) + 1
    total = sum(ext.values())
    if not total:
        return None
    return sorted(n for n, v in ext.items() if v / total >= 0.10 or (geo.get("linhas") and v >= 300))


# As 10 áreas novas (arquivo KML na pasta do projeto)
AREAS = []
_arq_a = os.path.join(ROOT, "Mapa de Localização das Novas Áreas.kml")
if os.path.exists(_arq_a):
    import xml.etree.ElementTree as ET
    _k = "{http://www.opengis.net/kml/2.2}"
    for _pm in ET.parse(_arq_a).getroot().iter(_k + "Placemark"):
        _n = int(re.sub(r"\D", "", _pm.find(_k + "name").text))
        _aneis = []
        for _c in _pm.iter(_k + "coordinates"):
            _aneis.append([(float(t.split(",")[1]), float(t.split(",")[0])) for t in _c.text.split()])
        AREAS.append((_n, _aneis))
    AREAS.sort()


def area_do_setor(geo):
    """Área nova onde fica a maior parte do setor (pela extensão das vias) e as outras
    áreas por onde ele também passa (10% ou mais), ex.: (7, {8: 36})."""
    if not AREAS or not geo:
        return None, {}
    ext = {}
    for L in geo.get("linhas", []):
        for a, b in zip(L[:-1], L[1:]):
            m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            comp = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
            for n, aneis in AREAS:
                if any(_dentro(m, an) for an in aneis):
                    ext[n] = ext.get(n, 0) + comp
                    break
    if not ext:
        for P in geo.get("poligonos", []):
            for pt in P:
                for n, aneis in AREAS:
                    if any(_dentro(pt, an) for an in aneis):
                        ext[n] = ext.get(n, 0) + 1
                        break
    total = sum(ext.values())
    if not total:
        return None, {}
    principal = max(ext, key=ext.get)
    outras = {n: round(v / total * 100) for n, v in ext.items() if n != principal and v / total >= 0.10}
    return principal, outras


# Varrição: planilha oficial dos setores (área e turno de cada setor; o PDF não traz esses campos)
VARR_PLANILHA = {}
_arq_v = os.path.join(ROOT, "Belém Varrição Setores.xlsx")
if os.path.exists(_arq_v):
    import openpyxl
    _ws = openpyxl.load_workbook(_arq_v, data_only=True, read_only=True).worksheets[0]
    _linhas = list(_ws.iter_rows(values_only=True))
    for _r in _linhas[1:]:
        if _r and _r[0]:
            VARR_PLANILHA[str(_r[0]).strip()] = dict(zip(_linhas[0], _r))

def setores_so_area():
    """Setores da coleta domiciliar que estão só no shape de áreas (COLETA_BELEM, levado para a base do QGIS)
    e não no PDF — ex.: 17.01 e 17.02, de difícil acesso. Entram na lista com os dados do shape (dias, horário,
    turno, frequência) e o desenho da área; não têm mapa do PDF nem lista de vias."""
    try:
        import gerar_busca
        areas = gerar_busca.ler_areas_gpkg()
    except Exception as e:
        print("setores só com área: base do QGIS não lida:", e)
        return []
    out = []
    for setor, aneis, info in areas:
        if not info:
            continue
        g = {"linhas": [], "poligonos": [[[la, lo] for la, lo in a] for a in aneis]}
        GEO.setdefault("domiciliar", {})[setor] = g
        todos = [q for a in aneis for q in a]
        c = [round(sum(q[0] for q in todos) / len(todos), 6), round(sum(q[1] for q in todos) / len(todos), 6)]
        h = {"PLANO": "Difícil acesso", "SETOR": setor, "FREQUÊNCIA": (info.get("frequencia") or "").replace("DIARIA", "DIÁRIA"),
             "DIAS DE SERVIÇO": info.get("dias") or "", "TURNO": (info.get("turno") or "").upper(), "HORÁRIO": info.get("horario") or ""}
        plano = {"h": h, "bairros": bairros_pela_geometria(g), "vias": [], "soArea": True, "tipo": info.get("tipo") or "",
                 "geo": {"c": c, "z": 16}}
        an, _ = area_do_setor(g)
        if an:
            plano["an"] = an
        out.append(plano)
        print("domiciliar (só área)", setor, flush=True)
    return out


# geometria (centro/zoom para o My Maps), se já foi gerada pelo gerar_geo.py
GEO = {}
if os.path.exists(os.path.join(ROOT, "geo_setores.json")):
    GEO = json.load(open(os.path.join(ROOT, "geo_setores.json"), encoding="utf-8"))

data = {}
for op, fname, lig in OPS:
    d = fitz.open(os.path.join(ROOT, fname))
    os.makedirs(os.path.join(OUT, "mapas", op), exist_ok=True)
    plans = []
    i = 0
    while i < d.page_count:
        p = d[i]
        h = header(p, lig)
        assert "SETOR" in h, (fname, i, h)
        vias = []
        j = i + 1
        while j < d.page_count and "VIA ATENDIDA" in d[j].get_text():
            vias += table(d[j], lig, op)
            j += 1
        vias = [[corrigir_via(c) for c in v] for v in vias]
        setor = h["SETOR"]
        slug = re.sub(r"[^A-Za-z0-9]+", "-", setor).strip("-")
        img = f"mapas/{op}/{slug}.jpg"
        prev = f"mapas/{op}/{slug}-p.jpg"
        if not ONLY_DATA:
            # nome de rua errado escrito no mapa do PDF: corrige o rótulo e refaz a imagem
            trocou = corrigir_rotulos(p, NOMES_CERTOS)
            precisa = REFAZER or trocou or not os.path.exists(os.path.join(OUT, img)) or not os.path.exists(os.path.join(OUT, prev))
            if precisa:
                pix = p.get_pixmap(matrix=fitz.Matrix(4, 4))
                im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                if REFAZER or trocou or not os.path.exists(os.path.join(OUT, img)):
                    salvar_jpg(im, os.path.join(OUT, img))
                salvar_jpg(im, os.path.join(OUT, prev), largura=1400, qualidade=80)
        md5 = hashlib.md5()
        for arq in (img, prev):
            if os.path.exists(os.path.join(OUT, arq)):
                md5.update(open(os.path.join(OUT, arq), "rb").read())
        g = GEO.get(op, {}).get(setor)
        # bairros: pela geometria do setor (limites do IBGE); sem geometria, pelos nomes impressos no mapa
        bai = bairros_pela_geometria(g) or bairros(p)
        bai = ["Vila (Mosqueiro)" if b == "Vila" else b for b in bai]
        plano = {"h": h, "bairros": bai, "vias": vias, "img": img, "prev": prev, "v": md5.hexdigest()[:8]}
        if g and g.get("c"):
            plano["geo"] = {"c": g["c"], "z": g["z"]}
        an, _ = area_do_setor(g)          # área onde está a maior parte das vias do setor (KML das áreas)
        if op == "varricao" and setor in VARR_PLANILHA:
            x = VARR_PLANILHA[setor]          # varrição: área e turno oficiais, da planilha dos setores
            if x.get("ÁREA") not in (None, ""):
                an = int(x["ÁREA"])
            if x.get("TURNO"):
                h["TURNO"] = str(x["TURNO"]).strip().upper()
        if an:
            plano["an"] = an
        if g and g.get("linhas"):
            # extensão das vias marcadas no mapa (km) e um ponto sobre a rua para o "Como chegar"
            def _m(a, b):
                return math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(math.radians(a[0]))) * 111195
            comps = [sum(_m(a, b) for a, b in zip(L[:-1], L[1:])) for L in g["linhas"]]
            plano["km"] = round(sum(comps) / 1000, 1)
            maior = g["linhas"][comps.index(max(comps))]
            plano["ir"] = [round(maior[0][0], 6), round(maior[0][1], 6)]
        plans.append(plano)
        print(op, i, setor, len(vias), flush=True)
        i = j
    if op == "domiciliar":
        plans += setores_so_area()
    data[op] = plans

# geometria de cada setor para o mapa interativo do site (carregada só quando usada)
if GEO:
    os.makedirs(os.path.join(OUT, "geo"), exist_ok=True)
    for op, setores in GEO.items():
        arr = lambda L: [[round(a, 5), round(b, 5)] for a, b in L]
        out = {k: {"l": [arr(L) for L in v.get("linhas", [])], "p": [arr(P) for P in v.get("poligonos", [])], "n": v.get("nomes", []),
                   # trecho de cada via da tabela (botão "Mapa"), feito pelo mapear_vias.py
                   "v": {i: [arr(L) for L in Ls] for i, Ls in (v.get("vias") or {}).items()},
                   # varrição: tipo de cada linha ('a' ambos os lados / 's' sarjeta), para as cores da legenda
                   **({"t": v["tipos"]} if v.get("tipos") else {})}
               for k, v in setores.items()}
        with open(os.path.join(OUT, "geo", op + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, separators=(",", ":"))

# contorno das 10 áreas para a visão geral
if AREAS:
    os.makedirs(os.path.join(OUT, "geo"), exist_ok=True)
    with open(os.path.join(OUT, "geo", "areas.json"), "w", encoding="utf-8") as f:
        def _km2(anel):
            lat0 = sum(p[0] for p in anel) / len(anel)
            kx, ky = 111320 * math.cos(math.radians(lat0)), 110574
            q = [(p[1] * kx, p[0] * ky) for p in anel]
            return abs(sum(q[i][0] * q[i - 1][1] - q[i - 1][0] * q[i][1] for i in range(len(q)))) / 2 / 1e6
        json.dump([{"n": n, "km2": round(sum(_km2(a) for a in aneis), 2),
                    "p": [[[round(a, 5), round(b, 5)] for a, b in anel] for anel in aneis]} for n, aneis in AREAS],
                  f, separators=(",", ":"))

from corrigir_vias import corrigir_dados
print("nomes de vias unificados (acento/maiúscula):", corrigir_dados(data))
with open(os.path.join(OUT, "dados.js"), "w", encoding="utf-8") as f:
    f.write("window.DADOS = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n")
print("OK")
