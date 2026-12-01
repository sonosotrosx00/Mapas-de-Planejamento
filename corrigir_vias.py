"""Corrige erros de digitação/extração nos nomes das vias.
Uso:  python corrigir_vias.py        -> corrige site/dados.js (idempotente)
Também é importado por gerar_site.py (função corrigir_via) para não perder as correções ao regerar."""
import json, re, sys, unicodedata

LIG = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}

TROCAS = {
    "Passagem São Marços": "Passagem São Marcos", "Passagem São Março": "Passagem São Marcos",
    "Rua Boa Esperanca": "Rua Boa Esperança", "Rua do Olaria": "Rua da Olaria",
    "Rua da Cosampa": "Rua da Cosanpa", "Rua Paulo Fontelles": "Rua Paulo Fonteles",
    "Rua Paulo Fonteles l": "Rua Paulo Fonteles",
    "Rua Douque de Caxias": "Rua Duque de Caxias", "Passagem Oiliveira": "Passagem Oliveira",
    "Passagem Fereira": "Passagem Ferreira", "Passagem Virgillo de Mendonça": "Passagem Virgílio de Mendonça",
    "Passagem Vitório Régia": "Passagem Vitória Régia", "Passagem Angelin": "Passagem Angelim",
    "Passagem Feu Em Deus": "Passagem Fé em Deus", "Passagem Paul Darco": "Passagem Pau D’Arco",
    "Passagem José Miranda Caste Branco": "Passagem José Miranda Castelo Branco",
    "Passagem Waldemar Enrique": "Passagem Valdemar Henrique", "Passagem Sao Thiago": "Passagem São Tiago",
    "Passagem Sâo Luís": "Passagem São Luís", "Passagem Santa María": "Passagem Santa Maria",
    "Passagem São Luis": "Passagem São Luís", "Viela São Luis": "Viela São Luís",
}

# Nomes errados na ORIGEM (shape de ruas da operação e, por consequência, nos PDFs): corrigidos em tudo —
# tabelas de vias, base de ruas (busca/mapeamento) e rótulos escritos nas imagens dos mapas.
# Conferido com os Correios (ViaCEP) e com o cadastro de endereços do IBGE (CNEFE 2022).
NOMES_ERRADOS_NA_ORIGEM = {
    # v2.0: os 72 nomes da "Auditoria nomes de vias.xlsx" em que o IBGE (CNEFE 2022) e os Correios concordam
    # e o PDF difere (mesma rua: casas do IBGE em cima do trecho desenhado). Nenhum dos nomes errados existe
    # como rua no IBGE em outro lugar de Belém, então a troca vale para a cidade toda.
    'Alameda Admirante': 'Alameda Almirante', # domiciliar:04.34
    'Alameda Celino': 'Alameda Celina', # mutirao:MT07452306
    'Alameda Dom Jesus': 'Alameda Bom Jesus', # domiciliar:03.37
    'Alameda Felicitade': 'Alameda Felicidade', # mutirao:MT03900702
    'Alameda Nascer du Sol': 'Alameda Nascer do Sol', # mutirao:MT04901006
    'Alameda Pedro Voz de Caminha': 'Alameda Pero Vaz de Caminha', # domiciliar:02.60, mutirao:MT03900704
    'Alameda das Margaidas': 'Alameda das Margaridas', # domiciliar:03.01
    'Alameda das Orquidias': 'Alameda das Orquídeas', # domiciliar:03.01
    'Avenida Engenheiro Vitor da Silva': 'Avenida Engenheiro Victor da Silva', # domiciliar:04.20, mutirao:MT06901718
    'Avenida Pagominas': 'Avenida Paragominas', # domiciliar:04.30, mutirao:MT06251504
    'Estrada Nostra Senhora de Fátima': 'Estrada Nossa Senhora de Fátima', # domiciliar:01.63
    'Parque Zorgbi': 'Parque Zogbi', # domiciliar:01.51, mutirao:MT03900711
    'Passagem Alberto Engelhardo': 'Passagem Alberto Engelhard', # domiciliar:01.27, mutirao:MT09903003
    'Passagem Bandeirantes': 'Passagem Bandeirante', # domiciliar:02.30, mutirao:MT07902415
    'Passagem Carmem Silvia': 'Passagem Carmem Silva', # domiciliar:01.69
    'Passagem Colabal': 'Passagem Goiabal', # mutirao:MT07902410
    'Passagem Damarias': 'Passagem Damares', # domiciliar:02.38, mutirao:MT04901018
    'Passagem Doutor Dardi': 'Passagem Doutor Dadir', # mutirao:MT07902417
    'Passagem Doutor Luíz Régis': 'Passagem Doutor Luís Régis', # mutirao:MT07902417
    'Passagem Eduardo Angelin': 'Passagem Eduardo Angelim', # domiciliar:04.32, mutirao:MT06901706
    'Passagem Elizeu': 'Passagem Eliseu', # mutirao:MT09903011
    'Passagem Estélio Maroja': 'Passagem Stélio Maroja', # domiciliar:02.24, mutirao:MT07902405, mutirao:MT07902406
    'Passagem Federico': 'Passagem Frederico', # varricao:VM121707, varricao:VM131807
    'Passagem Gauleia': 'Passagem Galiléia', # mutirao:MT04901013
    'Passagem Iribapuera': 'Passagem Ibirapuera', # domiciliar:04.26
    'Passagem Jolim': 'Passagem Joly', # domiciliar:01.09, mutirao:MT08902815
    'Passagem Lambaris': 'Passagem Lambari', # domiciliar:01.21, mutirao:MT09903007
    'Passagem Lindoleo Color': 'Passagem Lindolfo Collor', # domiciliar:05.29, mutirao:MT10603407, varricao:VM121409
    'Passagem Louzana': 'Passagem Louzânia', # mutirao:MT10603407
    'Passagem Maria dos Santos': 'Passagem Maria dos Anjos', # domiciliar:05.31, varricao:VM122010
    'Passagem Marilane': 'Passagem Marilene', # domiciliar:01.09, mutirao:MT08902815
    'Passagem Mena Barreto': 'Passagem Nena Barreto', # domiciliar:04.10, mutirao:MT07902411
    'Passagem Márcio Cristina': 'Passagem Márcia Cristina', # domiciliar:01.25, mutirao:MT10603409
    'Passagem Nossa Senhora da Coneição': 'Passagem Nossa Senhora da Conceição', # domiciliar:02.42, mutirao:MT04901015
    'Passagem Nossa Senhora da Graça': 'Passagem Nossa Senhora das Graças', # domiciliar:04.36, mutirao:MT05901304, mutirao:MT05901305
    'Passagem Paes e Souza': 'Passagem Paes de Souza', # mutirao:MT08902812, varricao:VM121008
    'Passagem Ressistência': 'Passagem Resistência', # domiciliar:04.28, mutirao:MT06901702
    'Passagem Sargent Bastos': 'Passagem Sargento Bastos', # domiciliar:01.63
    'Passagem Sinome': 'Passagem Simone', # mutirao:MT09903007
    'Passagem São Antônio': 'Passagem Santo Antônio', # domiciliar:03.03, mutirao:MT05901308
    'Passagem Vicente': 'Passagem Valente', # mutirao:MT08902807
    'Passagem dos Inocente': 'Passagem dos Inocentes', # domiciliar:01.57
    'Passagem Área Branca': 'Passagem Areia Branca', # domiciliar:04.24
    'Praça Barão do Guajará': 'Praça Barão de Guajará', # varricao:VM112107, varricao:VM210807
    'Rua Abacabeira': 'Rua Bacabeira', # mutirao:MT04901014
    'Rua Abelardo Conndurú': 'Rua Abelardo Conduru', # domiciliar:01.67, mutirao:MT01300203
    'Rua Anita Garibalde': 'Rua Anita Garibaldi', # mutirao:MT09903014
    'Rua Betana': 'Rua Betânia', # mutirao:MT03900709
    'Rua Cabo Luiz Gonzaga': 'Rua Cabo Luís Gonzaga', # mutirao:MT03900706
    'Rua Camila Salgado': 'Rua Camilo Salgado', # domiciliar:01.65, domiciliar:01.67
    'Rua Chicos Mendes': 'Rua Chico Mendes', # domiciliar:01.37, mutirao:MT06601609
    'Rua Cláudio Bodalo': 'Rua Cláudio Bordalo', # domiciliar:02.36, mutirao:MT07902417
    'Rua Doroth': 'Rua Dorothy', # mutirao:MT04901014, mutirao:MT04901015
    'Rua Joaquim Rezende': 'Rua Joaquim Resende', # domiciliar:01.57, mutirao:MT03900706, mutirao:MT03900707
    'Rua José Hassegawa': 'Rua José Assegawa', # domiciliar:01.31, mutirao:MT06901714
    'Rua Jovensio Silva': 'Rua Juvêncio Silva', # mutirao:MT01250101, varricao:VM123101, varricao:VM191201
    'Rua Luiz Azevedo': 'Rua Luís Azevedo', # domiciliar:01.57, mutirao:MT03900706, mutirao:MT03900707
    'Rua Macaúba': 'Rua Macacaúba', # domiciliar:01.23, mutirao:MT09903005
    'Rua Max': 'Rua Marx', # mutirao:MT09903014
    'Rua Olávio Nunes': 'Rua Olavo Nunes', # mutirao:MT05901304
    'Rua Padre Manuel Raiol': 'Rua Padre Manoel Raiol', # domiciliar:02.68, mutirao:MT01300201
    'Rua Paes e Souza': 'Rua Paes de Souza', # mutirao:MT08302704
    'Rua Pampulha': 'Rua Pampulhas', # mutirao:MT07452303
    'Rua Páprica': 'Rua Paricá', # domiciliar:01.23, mutirao:MT09903005
    'Rua Rodrigues Pinages': 'Rua Rodrigues Pinajé', # mutirao:MT01300204
    'Rua Rosso Danin': 'Rua Roso Danin', # domiciliar:01.13, mutirao:MT09252902, mutirao:MT09903005, varricao:VM131209, varricao:VM131309
    'Rua da Contorno': 'Rua do Contorno', # domiciliar:02.44
    'Rua Âgnelo Custódio': 'Rua Ângelo Custódio', # domiciliar:04.04, mutirao:MT08252601, varricao:VM130108
    'Travessa 3 de Março': 'Travessa Três de Maio', # mutirao:MT10603402, varricao:VM113610
    'Travessa Deputado Daba': 'Travessa Deputado Babá', # domiciliar:05.35, mutirao:MT03600603
    'Travessa das Girasois': 'Travessa dos Girassóis', # mutirao:MT04901002
    'Vila Tiradentesqq': 'Vila Tiradentes', # mutirao:MT08902812
}
TROCAS.update(NOMES_ERRADOS_NA_ORIGEM)
for _a, _b in list(TROCAS.items()):                 # trocas em cadeia (A -> B -> C) vão direto para C
    while _b in TROCAS and TROCAS[_b] != _b:
        _b = TROCAS[_b]
    TROCAS[_a] = _b

# o mesmo nome errado citado dentro da descrição de outra via, ex.: "Rua Sem Nome (acesso pela R. Betana, ...)"
# (só nomes que não se confundem com outras ruas)
NAS_REFERENCIAS = {"Pq. Zorgbi": "Pq. Zogbi", "Mena Barreto": "Nena Barreto", "R. Abacabeira": "R. Bacabeira",
                   "R. Betana": "R. Betânia", "Deputado Daba": "Deputado Babá"}


def corrigir_nome_origem(n):
    """Nome errado vindo do shape/PDF: o nome inteiro e as citações dentro dos parênteses."""
    n = NOMES_ERRADOS_NA_ORIGEM.get(n, n)
    if isinstance(n, str) and "(" in n:
        i = n.index("(")
        cauda = n[i:]
        for a, b in NAS_REFERENCIAS.items():
            cauda = cauda.replace(a, b)
        n = n[:i] + cauda
    return n


def _diferenca(errado, certo):
    """errado = P + meio_errado + S; certo = P + meio_certo + S"""
    i = 0
    while i < min(len(errado), len(certo)) and errado[i] == certo[i]:
        i += 1
    j = 0
    while j < min(len(errado), len(certo)) - i and errado[-1 - j] == certo[-1 - j]:
        j += 1
    return i, len(errado) - j, certo[i:len(certo) - j]


def corrigir_rotulo(t, corretos=()):
    """Texto de um rótulo do mapa do PDF -> texto certo (ou None se não precisa trocar).
    Trata também rótulos cortados na borda do mapa ("ssagem Lambaris") e o nome sem o tipo ("Cláudio Bodalo"),
    desde que o pedaço contenha o erro e não apareça em nenhum nome certo (`corretos`)."""
    t = t.strip()
    if len(t) < 6:
        return None
    if t in NOMES_ERRADOS_NA_ORIGEM:
        return NOMES_ERRADOS_NA_ORIGEM[t]
    novo = corrigir_nome_origem(t)
    if novo != t:
        return novo
    if any(t in c for c in corretos):
        return None
    achados = []
    for k, v in NOMES_ERRADOS_NA_ORIGEM.items():
        a = k.find(t)
        if a < 0:
            continue
        i, f, meio = _diferenca(k, v)
        if a <= i and a + len(t) >= f:              # o pedaço contém a parte errada inteira
            achados.append(k[a:i] + meio + k[f:a + len(t)])
    return achados[0] if len(set(achados)) == 1 else None


def _norm(s):
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower()

def corrigir_via(n):
    if not isinstance(n, str):
        return n
    for a, b in LIG.items():
        n = n.replace(a, b)
    n = n.replace("BiZencourt", "Bittencourt").replace("D'", "D’").rstrip("_ ").strip()
    for a, b in (("Passsagem ", "Passagem "), ("Passage ", "Passagem "), ("Massagem ", "Passagem "), ("Vía ", "Via "),
                 ("Primera ", "Primeira "), ("Quadro ", "Quadra "), ("Av. ", "Avenida "), ("Qd ", "Quadra "), ("CJ ", "Conjunto ")):
        if n.startswith(a):
            n = b + n[len(a):]
    n = re.sub(r"\bWe (\d)", r"WE \1", n)
    n = re.sub(r"\bSn (\d)", r"SN \1", n)
    n = re.sub(r"^(Quadra) e$", r"\1 E", n)
    n = re.sub(r"Fé Em Deus", "Fé em Deus", n)
    n = re.sub(r"^(Rua|Viela|Passagem|Travessa|Alameda|Avenida) sem nome", r"\1 Sem Nome", n)
    return corrigir_nome_origem(TROCAS.get(n, n))

def _canon(nomes):
    """Entre variantes só de acento/caixa, usa a mais acentuada (e, no empate, a mais frequente)."""
    cont = {}
    for n in nomes:
        cont[n] = cont.get(n, 0) + 1
    grupos = {}
    for n in cont:
        grupos.setdefault(_norm(n), []).append(n)
    mapa = {}
    for vs in grupos.values():
        melhor = max(vs, key=lambda v: (sum(ord(c) > 127 for c in v), cont[v]))
        for v in vs:
            mapa[v] = melhor
    return mapa

def corrigir_dados(D):
    celulas = [c for op in D for p in D[op] for v in p["vias"] for c in v]
    for op in D:
        for p in D[op]:
            p["vias"] = [[corrigir_via(c) for c in v] for v in p["vias"]]
    mapa = _canon([c for op in D for p in D[op] for v in p["vias"] for c in v])
    n = 0
    for op in D:
        for p in D[op]:
            novo = [[mapa.get(c, c) for c in v] for v in p["vias"]]
            p["vias"] = novo
    depois = [c for op in D for p in D[op] for v in p["vias"] for c in v]
    return sum(a != b for a, b in zip(celulas, depois))

if __name__ == "__main__":
    arq = sys.argv[1] if len(sys.argv) > 1 else "site/dados.js"
    t = open(arq, encoding="utf-8").read()
    ini = t.index("{"); fim = t.rindex("}") + 1
    D = json.loads(t[ini:fim])
    print("células alteradas:", corrigir_dados(D))
    open(arq, "w", encoding="utf-8").write(t[:ini] + json.dumps(D, ensure_ascii=False, separators=(",", ":")) + t[fim:])
