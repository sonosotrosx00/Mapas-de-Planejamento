# Continuar o projeto em outro computador

## 1. O que copiar
- **Código e dados do site:** `git clone https://github.com/sonosotrosx00/Mapas-de-Planejamento.git`
- **Arquivos que NÃO vão para o GitHub** (copie a pasta do projeto inteira num pendrive/nuvem, ou só estes):
  | Arquivo / pasta | Para quê |
  |---|---|
  | `Mapa Coleta - Operação.pdf`, `Mapa Mutirão - Operação.pdf`, `Mapa Coleta - Varrição.pdf` | fonte dos planos (gerar_site.py / gerar_geo.py) |
  | `v3_Mapa_Belem_v06_10_2026/` (shape de ruas, 90 MB) | base de ruas (gerar_geo.py, gerar_busca.py) |
  | `dados_ibge/1501402_BELEM.zip` (CNEFE/IBGE) | endereços da consulta (gerar_enderecos.py); pode baixar de novo do IBGE |
  | `ferramentas/pmtiles/` | só para refazer o mapa próprio (pode baixar de novo) |
  | `Planilha Varricao.xlsx` | não é usada pelo site |
- **Conversa com o Claude:** o zip exportado (`session-export-….zip`, na pasta Downloads).

## 2. Instalar (Windows)
- Python 3 e: `pip install pymupdf pillow numpy scipy opencv-python-headless openpyxl`
- Git; QGIS (para a base do planejamento).

## 3. Rodar o site no computador
`python servidor_local.py` → http://localhost:5510 (este servidor entrega o mapa próprio em pedaços; o `python -m http.server` não).

## 4. Scripts (o que cada um faz)
| Script | Faz |
|---|---|
| `gerar_site.py [--data]` | lê os PDFs → `site/dados.js` e imagens dos mapas |
| `gerar_geo.py [--so=setor,…]` | desenho de cada setor (linhas) → `geo_setores.json`, arquivos do My Maps |
| `mapear_vias.py` | trecho de cada via da tabela (botão "Mapa") |
| `gerar_busca.py` | ruas, bairros e áreas da coleta para a consulta → `site/geo/busca.json` |
| `gerar_enderecos.py` | endereços do IBGE (CNEFE) para a consulta → `site/geo/end/` (inclui `ceps.json`, a busca por CEP) |
| `gerar_sgi.py` | áreas da coleta para cadastrar no SGI (Mosaro) → `exportar_sgi/` |
| `gerar_base_qgis.py` | monta as camadas da base do QGIS (só para recriar do zero) |
| `atualizar_site.py [--subir]` | depois de editar áreas no QGIS: refaz busca.json e exportar_sgi (e publica) |

Ordem completa (do zero): `gerar_site.py --data` → `gerar_geo.py` → `mapear_vias.py` → `gerar_site.py --data` → `gerar_busca.py` → `gerar_enderecos.py`.

## 5. Onde as coisas estão
- **Site:** `site/` (página única `index.html`). Consulta do morador: `#/endereco` ("Coleta no seu bairro").
- **Base oficial das áreas:** `base_planejamento/planejamento_belem.gpkg` (abrir `planejamento_belem.qgz` no QGIS). É a fonte das áreas da coleta; não recriar com o gerar_base_qgis.py depois de editar.
- **Mapa próprio:** `site/mapa/belem.pmtiles` (recorte do OpenStreetMap via Protomaps), desenhado pelo
  MapLibre GL (placa de vídeo; `site/vendor/maplibre/`, `site/vendor/pmtiles/`) dentro do Leaflet. Estilo em
  `site/mapa/estilo.json` (gerado do pacote npm `@protomaps/basemaps` 5.7.2, sabor "light", lang "pt"; fundo
  trocado para #e2dfda), letras em `site/mapa/fontes/` e ícones em `site/mapa/sprites/` (de
  protomaps.github.io/basemaps-assets). Aparelho sem WebGL usa o desenho antigo (`vendor/protomaps-leaflet`).
  Ao trocar algo em `vendor/` ou `mapa/`, suba o número em `site/versao.js` (o app instalado guarda esses arquivos).
  `vendor/maplibre/leaflet-maplibre-gl.js` tem uma correção nossa (não atualizar sem refazê-la): ignora eventos
  de um mapa já fechado. Na visão geral, os setores são desenhados pelo MapLibre (um desenho por setor), não
  pelo Leaflet: milhares de linhas no Leaflet travavam o celular. Ao trocar de tela, os mapas são fechados
  (`fecharMapasDaTela`): o celular só aguenta poucos mapas WebGL abertos.
- **Localização ("Usar minha localização"):** espera o GPS melhorar (até 8 s) e recusa leituras com erro acima
  de 2 km ou fora de Belém (computador sem GPS), pedindo para digitar o endereço ou tocar no mapa.
- **Publicação:** hoje Vercel; plano de mudar para a Cloudflare Pages (`PUBLICAR_CLOUDFLARE.md`).

## 6. Decisões já tomadas
- Só mostrar dados do PDF / KML / planilhas / shapes do usuário; nada calculado sem perguntar.
- Horários: os do PDF (o shape COLETA_BELEM tem outros).
- Setores 17.01 e 17.02 (só no shape COLETA_BELEM): fora, por enquanto.
- Consulta por endereço: só coleta domiciliar (mutirão/varrição podem voltar em `SERVICOS_CONSULTA`).
- Varrição: área e turno da planilha "Belém Varrição Setores.xlsx".
- Sem serviços de fora para funcionar: a busca por CEP usa o CEP do cadastro do IBGE (`site/geo/end/ceps.json`), não o ViaCEP.
  O que ainda é de fora são só botões opcionais: Google (Como chegar, Street View, My Maps), Esri (satélite), WhatsApp.

## 7. Pendências
- Mosaro: pedir importação das áreas (`exportar_sgi/`), exportação e acesso à API.
- Cloudflare: criar a conta da empresa e ligar ao GitHub (`PUBLICAR_CLOUDFLARE.md`).
- Endereços que não estão nem no IBGE nem no shape: a pessoa escolhe o bairro e toca no mapa.
