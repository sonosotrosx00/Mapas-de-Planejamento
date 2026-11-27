"""Monta a base do planejamento para o QGIS (fonte única dos serviços), a partir do que o projeto já tem.

Gera base_planejamento/camadas/*.geojson (WGS 84), que o QGIS junta no GeoPackage
base_planejamento/planejamento_belem.gpkg:

  coleta_setores     área de cada setor da coleta domiciliar (shape COLETA_BELEM) + dados do PDF
  coleta_vias        vias atendidas de cada setor da coleta domiciliar (desenho tirado do PDF)
  coleta_trechos     cada via da tabela do PDF com o seu trecho (via, trecho inicial, trecho final)
  mutirao_vias / mutirao_trechos     o mesmo para o mutirão
  varricao_trechos   cada via da varrição (traço exato do PDF), com o lado (ambos / sarjeta)
  areas              as 10 áreas novas (KML)
  bairros            limites dos bairros (IBGE, Censo 2022)

Fontes: site/dados.js (dados dos PDFs), geo_setores.json (desenhos), COLETA_BELEM, KML das áreas.
Uso:  python gerar_base_qgis.py
"""
import json, os, re

import gerar_busca as gb

ROOT = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(ROOT, "base_planejamento", "camadas")

CAMPOS = {                      # nome do campo no PDF -> nome do campo na base
    "SETOR": "setor", "PLANO": "plano", "ÁREA": "area", "EQUIPE": "equipe", "FREQUÊNCIA": "frequencia",
    "DIAS DE SERVIÇO": "dias", "SEMANA DE EXECUÇÃO": "semana", "TURNO": "turno", "HORÁRIO": "horario",
}


def turno(h):
    if h.get("TURNO"):
        return h["TURNO"].upper()
    m = re.match(r"(\d{1,2})", h.get("HORÁRIO", ""))
    return "DIURNO" if m and 5 <= int(m.group(1)) < 17 else "NOTURNO"


def atributos(op, p):
    h = p["h"]
    a = {"servico": op}
    for k, v in CAMPOS.items():
        if k in h:
            a[v] = h[k]
    a["turno"] = turno(h)
    if op != "mutirao" and p.get("an"):
        a["area"] = str(p["an"])
    a["bairros"] = ", ".join(p.get("bairros") or [])
    a["n_vias"] = len(p.get("vias") or [])
    return a


def linha(L):
    return [[round(lo, 7), round(la, 7)] for la, lo in L]


def feicao(props, tipo, coords):
    return {"type": "Feature", "properties": props, "geometry": {"type": tipo, "coordinates": coords}}


def salvar(nome, feats):
    with open(os.path.join(SAIDA, nome + ".geojson"), "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False)
    print(f"{nome}: {len(feats)}")


def main():
    os.makedirs(SAIDA, exist_ok=True)
    s = open(os.path.join(ROOT, "site", "dados.js"), encoding="utf-8").read()
    D = json.loads(s[len("window.DADOS = "):-2])
    geo = json.load(open(os.path.join(ROOT, "geo_setores.json"), encoding="utf-8"))

    # coleta domiciliar: áreas do COLETA_BELEM com os dados do PDF
    planos = {p["h"]["SETOR"]: p for p in D["domiciliar"]}
    at, aneis = gb.ler_coleta(os.path.join(ROOT, "COLETA_BELEM", "COLETA_BELEM"))
    feats = []
    for a, g in zip(at, aneis):
        p = planos.get(a["Setor"])
        props = atributos("domiciliar", p) if p else {"servico": "domiciliar", "setor": a["Setor"], "frequencia": a["Frequencia"],
                                                      "dias": a["Dia"], "turno": a["Turno"], "horario": a["Horário"]}
        props["tipo"] = a["Tipo"]
        props["no_pdf"] = "sim" if p else "não"
        coords = [linha(anel) for anel in g]
        for c in coords:
            if c[0] != c[-1]:
                c.append(c[0])
        feats.append(feicao(props, "Polygon", coords))
    salvar("coleta_setores", feats)

    for op, prefixo in (("domiciliar", "coleta"), ("mutirao", "mutirao"), ("varricao", "varricao")):
        vias, trechos = [], []
        for p in D[op]:
            st = p["h"]["SETOR"]
            G = geo.get(op, {}).get(st)
            if not G:
                continue
            base = atributos(op, p)
            nomes = G.get("nomes") or []
            tipos = G.get("tipos") or []
            if op != "varricao":
                for i, L in enumerate(G["linhas"]):
                    if len(L) >= 2:
                        vias.append(feicao(dict(base, rua=nomes[i] if i < len(nomes) else ""), "LineString", linha(L)))
            for k, Ls in (G.get("vias") or {}).items():
                v = (p["vias"][int(k)] + ["", "", "", ""])[:4]
                props = dict(base, ordem=int(k) + 1, via=v[0], trecho_inicial=v[1], trecho_final=v[2])
                if op == "varricao":
                    props["lado"] = "Sarjeta da calçada" if "SARJETA" in v[3].upper() else "Ambos os lados"
                Ls = [L for L in Ls if len(L) >= 2]
                if Ls:
                    trechos.append(feicao(props, "MultiLineString", [linha(L) for L in Ls]))
        if vias:
            salvar(prefixo + "_vias", vias)
        salvar(prefixo + "_trechos", trechos)

    # áreas novas (KML) e bairros (IBGE)
    import xml.etree.ElementTree as ET
    k = "{http://www.opengis.net/kml/2.2}"
    areas = []
    for pm in ET.parse(os.path.join(ROOT, "Mapa de Localização das Novas Áreas.kml")).getroot().iter(k + "Placemark"):
        n = int(re.sub(r"\D", "", pm.find(k + "name").text))
        polys = []
        for c in pm.iter(k + "coordinates"):
            anel = [[float(t.split(",")[0]), float(t.split(",")[1])] for t in c.text.split()]
            if anel[0] != anel[-1]:
                anel.append(anel[0])
            polys.append([anel])
        areas.append(feicao({"area": n}, "MultiPolygon", polys))
    salvar("areas", sorted(areas, key=lambda f: f["properties"]["area"]))
    t = open(os.path.join(ROOT, "cache_cbl", "bairros_belem.js"), encoding="utf-8").read()
    bairros = [feicao({"bairro": f["properties"]["bairro"]}, f["geometry"]["type"], f["geometry"]["coordinates"])
               for f in json.loads(t[t.index("{"):t.rindex("}") + 1])["features"]]
    salvar("bairros", bairros)


if __name__ == "__main__":
    main()
