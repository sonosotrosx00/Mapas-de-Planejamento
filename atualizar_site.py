"""Atualiza o site depois de mexer na base do QGIS (base_planejamento/planejamento_belem.gpkg).

Fluxo:
  1. No QGIS, edite a camada "Setores (área)" da coleta domiciliar (desenhar/ajustar área, mudar o
     número do setor no campo "setor") e salve as edições.
  2. Rode:   python atualizar_site.py            (refaz os dados do site e os arquivos para o SGI)
     ou:     python atualizar_site.py --subir    (faz isso e já publica: envia para o GitHub, e a
                                                   hospedagem — Cloudflare/Vercel — atualiza sozinha)

O que é refeito:
  - site/geo/busca.json         áreas dos setores usadas na "Coleta no seu bairro"
  - exportar_sgi/*              arquivos das áreas para cadastrar no SGI (Mosaro)
"""
import subprocess, sys

import gerar_busca
import gerar_sgi


def main():
    print("== dados do site (áreas da coleta)")
    gerar_busca.main()
    print("== arquivos para o SGI")
    gerar_sgi.main()
    if "--subir" in sys.argv:
        print("== publicando")
        arquivos = ["site/geo/busca.json", "exportar_sgi", "base_planejamento/planejamento_belem.gpkg"]
        subprocess.run(["git", "add"] + arquivos, check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            print("nada mudou; nada a publicar")
            return
        subprocess.run(["git", "commit", "-m", "Atualiza áreas da coleta (base do QGIS)"], check=True)
        subprocess.run(["git", "push"], check=True)
        print("publicado: a hospedagem atualiza o site em alguns minutos")
    else:
        print("pronto. Para publicar: python atualizar_site.py --subir")


if __name__ == "__main__":
    main()
