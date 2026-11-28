"""Gera a base de endereços da consulta "Coleta no seu bairro" a partir do CNEFE do IBGE (Cadastro Nacional
de Endereços para Fins Estatísticos, Censo 2022): todos os endereços de Belém com número e coordenada.

Fonte (dados abertos do IBGE):
  https://ftp.ibge.gov.br/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/Censo_Demografico_2022/
      Arquivos_CNEFE/CSV/Municipio/15_PA/1501402_BELEM.zip   ->  dados_ibge/1501402_BELEM.zip

Saída:
  site/geo/end/ruas.json   uma linha por rua: [tipo, nome, bairro (localidade), [CEPs], arquivo, posição]
  site/geo/end/NN.json     números de cada rua: [[número, lat*1e5, lon*1e5], ...] (64 arquivos; o site
                           baixa só o da rua procurada)
  site/geo/end/ceps.json   CEP -> ruas que o usam: {"66010000": [[rua, endereços, menor nº, maior nº], ...]}
                           (rua = posição em ruas.json; a que tem mais endereços primeiro). É o que a busca
                           por CEP usa: o site não depende de serviço de fora (ViaCEP/Correios).

Uso:  python gerar_enderecos.py
"""
import collections, csv, io, json, os, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
ZIP = os.path.join(ROOT, "dados_ibge", "1501402_BELEM.zip")
SAIDA = os.path.join(ROOT, "site", "geo", "end")
PARTES = 64


def main():
    ruas, ceps = collections.defaultdict(dict), collections.defaultdict(set)
    por_cep = collections.defaultdict(lambda: collections.defaultdict(list))   # cep -> rua -> números
    with zipfile.ZipFile(ZIP) as z:
        nome_csv = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
        with z.open(nome_csv) as f:
            for r in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1", newline=""), delimiter=";"):
                if not r["LATITUDE"] or not r["NOM_SEGLOGR"].strip():
                    continue
                chave = (r["NOM_TIPO_SEGLOGR"].strip(), " ".join((r["NOM_TITULO_SEGLOGR"] + " " + r["NOM_SEGLOGR"]).split()),
                         r["DSC_LOCALIDADE"].strip())
                try:
                    n = int(r["NUM_ENDERECO"])
                except ValueError:
                    n = 0                                   # "SN" (sem número)
                # o primeiro ponto de cada número (prédios têm várias unidades no mesmo número)
                ruas[chave].setdefault(n, (round(float(r["LATITUDE"]) * 1e5), round(float(r["LONGITUDE"]) * 1e5)))
                ceps[chave].add(r["CEP"])
                por_cep[r["CEP"]][chave].append(n)
    os.makedirs(SAIDA, exist_ok=True)
    indice, partes = [], [[] for _ in range(PARTES)]
    for i, (k, nums) in enumerate(sorted(ruas.items())):
        p = i % PARTES
        indice.append([k[0], k[1], k[2], sorted(ceps[k]), p, len(partes[p])])
        partes[p].append([[n, a, b] for n, (a, b) in sorted(nums.items())])
    with open(os.path.join(SAIDA, "ruas.json"), "w", encoding="utf-8") as f:
        json.dump(indice, f, ensure_ascii=False, separators=(",", ":"))
    pos = {k: i for i, k in enumerate(sorted(ruas))}
    indice_cep = {}
    for cep in sorted(por_cep):
        linhas = []
        for chave, nums in por_cep[cep].items():
            com_num = [n for n in nums if n] or [0]
            linhas.append([pos[chave], len(nums), min(com_num), max(com_num)])
        linhas.sort(key=lambda x: (-x[1], x[0]))
        indice_cep[cep] = linhas
    with open(os.path.join(SAIDA, "ceps.json"), "w", encoding="utf-8") as f:
        json.dump(indice_cep, f, separators=(",", ":"))
    for p, conteudo in enumerate(partes):
        with open(os.path.join(SAIDA, f"{p:02d}.json"), "w", encoding="utf-8") as f:
            json.dump(conteudo, f, separators=(",", ":"))
    print(len(indice), "ruas,", sum(len(v) for v in ruas.values()), "números com coordenada,", len(indice_cep), "CEPs")


if __name__ == "__main__":
    main()
