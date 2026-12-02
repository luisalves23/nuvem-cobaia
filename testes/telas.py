"""Sobe o servidor REAL numa pasta temporária, envia arquivos pela interface e tira prints das telas.

Uso: python testes/telas.py PASTA_DE_FOTOS SAIDA_DOS_PRINTS
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTA = 8066


def main():
    fotos_dir, saida = sys.argv[1], sys.argv[2]
    os.makedirs(saida, exist_ok=True)
    dados = tempfile.mkdtemp(prefix="nuvem-teste-", dir=os.path.join(RAIZ, ".."))
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "servidor.app:app", "--port", str(PORTA)], cwd=RAIZ,
                           env=dict(os.environ, NUVEM_DADOS=dados), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    erros = []
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", PORTA), 0.3).close()
                break
            except OSError:
                time.sleep(0.2)
        arquivos = [os.path.join(fotos_dir, f) for f in sorted(os.listdir(fotos_dir))][:8]
        with sync_playwright() as p:
            nav = p.chromium.launch(channel="chrome", headless=True)
            for nome_tela, vp, escuro in (("celular", {"width": 390, "height": 844}, False),
                                          ("desktop", {"width": 1440, "height": 900}, True)):
                ctx = nav.new_context(viewport=vp, color_scheme="dark" if escuro else "light",
                                      device_scale_factor=2 if nome_tela == "celular" else 1)
                pg = ctx.new_page()
                pg.on("pageerror", lambda e: erros.append(f"{nome_tela}: {e}"))
                pg.on("console", lambda m: erros.append(f"{nome_tela} console: {m.text}") if m.type == "error" else None)
                pg.goto(f"http://127.0.0.1:{PORTA}/")
                pg.wait_for_timeout(1500)
                pg.screenshot(path=os.path.join(saida, f"{nome_tela}-01-inicio.png"))
                if nome_tela == "celular":
                    campos = pg.locator("input")
                    campos.nth(0).fill("luis")
                    campos.nth(1).fill("teste123")
                    pg.keyboard.press("Enter")
                    pg.wait_for_timeout(1500)
                    pg.screenshot(path=os.path.join(saida, f"{nome_tela}-02-galeria-vazia.png"))
                    pg.click("#btn-fab-enviar")
                    pg.wait_for_timeout(800)
                    pg.screenshot(path=os.path.join(saida, f"{nome_tela}-03-enviar.png"))
                    pg.set_input_files("#input-arquivos", arquivos)
                    pg.wait_for_timeout(1200)
                    pg.screenshot(path=os.path.join(saida, f"{nome_tela}-04-escolher-modo.png"))
                    pg.click("#btn-iniciar-envio")
                    pg.wait_for_timeout(3000)
                    pg.screenshot(path=os.path.join(saida, f"{nome_tela}-05-enviando.png"))
                    pg.wait_for_timeout(45000)
                    pg.screenshot(path=os.path.join(saida, f"{nome_tela}-05b-concluido.png"))
                    pg.keyboard.press("Escape")
                    pg.wait_for_timeout(1500)
                else:
                    campos = pg.locator("input")
                    if campos.count() >= 2:
                        campos.nth(0).fill("luis")
                        campos.nth(1).fill("teste123")
                        pg.keyboard.press("Enter")
                        pg.wait_for_timeout(2500)
                pg.screenshot(path=os.path.join(saida, f"{nome_tela}-06-galeria.png"), full_page=False)
                img = pg.locator("#galeria-grupos img")
                if img.count():
                    img.first.click()
                    pg.wait_for_timeout(3000)
                    pg.screenshot(path=os.path.join(saida, f"{nome_tela}-07-visualizador.png"))
                    pg.click("#vis-btn-info")
                    pg.wait_for_timeout(1200)
                    pg.screenshot(path=os.path.join(saida, f"{nome_tela}-08-info.png"))
                ctx.close()
            nav.close()
    finally:
        srv.terminate()
        srv.wait()
        shutil.rmtree(dados, ignore_errors=True)
    print("\n".join(erros) or "sem erros de JavaScript")


if __name__ == "__main__":
    main()
