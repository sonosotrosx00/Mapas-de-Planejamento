"""Servidor para testar o site no computador (como a hospedagem real: entrega arquivos em pedaços,
o que o mapa próprio mapa/belem.pmtiles precisa).

Uso:  python servidor_local.py [porta]      (padrão 5510)  ->  http://localhost:5510
"""
import os, re, sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class ComPedacos(SimpleHTTPRequestHandler):
    def send_head(self):
        rng = self.headers.get("Range")
        caminho = self.translate_path(self.path)
        m = re.match(r"bytes=(\d*)-(\d*)$", rng or "")
        if not m or not os.path.isfile(caminho):
            return super().send_head()
        tam = os.path.getsize(caminho)
        ini = int(m.group(1)) if m.group(1) else max(0, tam - int(m.group(2)))
        fim = int(m.group(2)) if m.group(1) and m.group(2) else tam - 1
        fim = min(fim, tam - 1)
        if ini > fim:
            self.send_error(416); return None
        f = open(caminho, "rb")
        f.seek(ini)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(caminho))
        self.send_header("Content-Range", f"bytes {ini}-{fim}/{tam}")
        self.send_header("Content-Length", str(fim - ini + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self._resto = fim - ini + 1
        return f

    def copyfile(self, origem, destino):
        resto = getattr(self, "_resto", None)
        if resto is None:
            return super().copyfile(origem, destino)
        while resto > 0:
            bloco = origem.read(min(65536, resto))
            if not bloco:
                break
            destino.write(bloco)
            resto -= len(bloco)
        self._resto = None


if __name__ == "__main__":
    porta = int(sys.argv[1]) if len(sys.argv) > 1 else 5510
    pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site")
    print(f"http://localhost:{porta}")
    ThreadingHTTPServer(("", porta), partial(ComPedacos, directory=pasta)).serve_forever()
