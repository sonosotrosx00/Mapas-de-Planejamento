"""Gera os arquivos das áreas dos setores da coleta domiciliar para cadastrar no SGI (Mosaro):
  exportar_sgi/setores_coleta.geojson   (WGS 84, o formato mais comum de importação)
  exportar_sgi/setores_coleta.kml       (abre no Google Earth / My Maps / QGIS)
  exportar_sgi/setores_coleta_simplificado.*  (mesmas áreas com menos pontos, para desenhar à mão:
      o contorno muda no máximo 3 m, dentro da rua de divisa)
  exportar_sgi/pontos_por_setor.csv     (quantos pontos cada área tem, nas duas versões)

Área: a base do QGIS (base_planejamento/planejamento_belem.gpkg, camada coleta_setores); sem ela, o
shape COLETA_BELEM (convertido de UTM 22S para latitude/longitude).
Dados de cada setor (frequência, dias, turno, horário): os do PDF (site/dados.js).
Setores que não estão no PDF (17.01 e 17.02) ficam de fora.

Uso:  python gerar_sgi.py
"""
import json, os, re
from xml.sax.saxutils import escape

import cv2
import numpy as np

import gerar_busca as gb
import gerar_geo as g

ROOT = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(ROOT, "exportar_sgi")


def turno(h):
    if h.get("TURNO"):
        return h["TURNO"].capitalize()
    m = re.match(r"(\d{1,2})", h.get("HORÁRIO", ""))
    return "Diurno" if m and 5 <= int(m.group(1)) < 17 else "Noturno"


def simplificar(anel, tol):
    """Douglas-Peucker em metros; o anel continua fechado e com pelo menos 3 pontos."""
    A = np.array([(lo * g.KX, la * g.KY) for la, lo in anel], np.float32).reshape(-1, 1, 2)
    Q = cv2.approxPolyDP(A, tol, True).reshape(-1, 2)
    if len(Q) < 3:
        return anel
    return [(float(y) / g.KY, float(x) / g.KX) for x, y in Q]


def salvar(feats, base):
    with open(os.path.join(SAIDA, base + ".geojson"), "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False)
    k = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
         "<name>Setores da coleta domiciliar</name>",
         '<Style id="area"><LineStyle><color>ff63a33f</color><width>2</width></LineStyle><PolyStyle><color>557fd19b</color></PolyStyle></Style>']
    for ft in feats:
        p = ft["properties"]
        dados = "".join(f'<Data name="{n}"><value>{escape(str(v))}</value></Data>' for n, v in p.items())
        aneis_kml = ft["geometry"]["coordinates"]
        fora_kml = " ".join(f"{lo},{la},0" for lo, la in aneis_kml[0])
        buracos = "".join("<innerBoundaryIs><LinearRing><coordinates>" + " ".join(f"{lo},{la},0" for lo, la in b) +
                          "</coordinates></LinearRing></innerBoundaryIs>" for b in aneis_kml[1:])
        k.append(f"<Placemark><name>{escape(p['Nome'])}</name><styleUrl>#area</styleUrl><ExtendedData>{dados}</ExtendedData>"
                 f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{fora_kml}</coordinates></LinearRing></outerBoundaryIs>{buracos}</Polygon></Placemark>")
    k.append("</Document></kml>")
    with open(os.path.join(SAIDA, base + ".kml"), "w", encoding="utf-8") as f:
        f.write("\n".join(k))


def main():
    s = open(os.path.join(ROOT, "site", "dados.js"), encoding="utf-8").read()
    planos = {p["h"]["SETOR"]: p["h"] for p in json.loads(s[len("window.DADOS = "):-2])["domiciliar"]}
    if os.path.exists(gb.BASE_GPKG):
        lidas = gb.ler_areas_gpkg()
        atributos, aneis = [{"Setor": st} for st, _ in lidas], [a for _, a in lidas]
    else:
        atributos, aneis = gb.ler_coleta(os.path.join(ROOT, "COLETA_BELEM", "COLETA_BELEM"))
    feats, simples, fora, contagem = [], [], [], []
    for a, aneis_setor in sorted(zip(atributos, aneis), key=lambda t: t[0]["Setor"]):
        h = planos.get(a["Setor"])
        if not h:
            fora.append(a["Setor"]); continue
        props = {"Nome": a["Setor"], "Frequencia": h.get("FREQUÊNCIA", "").capitalize(),
                 "Dias": h.get("DIAS DE SERVIÇO", "").capitalize(), "Turno": turno(h),
                 "Horario": h.get("HORÁRIO", "").replace(" H", " h").replace("ÀS", "às")}
        def feicao(lista):
            # GeoJSON: [longitude, latitude]; primeiro anel = contorno, os outros = buracos
            coords = [[[round(lo, 7), round(la, 7)] for la, lo in anel] for anel in lista]
            for c in coords:
                if c[0] != c[-1]:
                    c.append(c[0])
            return {"type": "Feature", "properties": dict(props), "geometry": {"type": "Polygon", "coordinates": coords}}
        f1 = feicao(aneis_setor)
        f2 = feicao([simplificar(an, 3.0) for an in aneis_setor])
        feats.append(f1); simples.append(f2)
        contagem.append((a["Setor"], sum(len(c) - 1 for c in f1["geometry"]["coordinates"]),
                         sum(len(c) - 1 for c in f2["geometry"]["coordinates"])))
    os.makedirs(SAIDA, exist_ok=True)
    salvar(feats, "setores_coleta")
    salvar(simples, "setores_coleta_simplificado")
    with open(os.path.join(SAIDA, "pontos_por_setor.csv"), "w", encoding="utf-8-sig") as f:
        f.write("setor;pontos_original;pontos_simplificado\n")
        f.writelines(f"{st};{n1};{n2}\n" for st, n1, n2 in contagem)
    print(len(feats), "setores exportados;", "fora (sem PDF):", ", ".join(fora) or "nenhum")


if __name__ == "__main__":
    main()
