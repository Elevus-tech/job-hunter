import argparse
import asyncio
import os
import sys
import webbrowser
from pathlib import Path
from threading import Timer


def main():
    parser = argparse.ArgumentParser(description="Job Hunter · Elevus Tech")
    parser.add_argument("--porta", type=int, default=5051)
    parser.add_argument("--sem-navegador", action="store_true")
    parser.add_argument("--login", choices=("catho", "infojobs"))
    args = parser.parse_args()

    pasta_usuario = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Elevus Tech" / "Job Hunter"
    os.environ.setdefault("JOB_HUNTER_HOME", str(pasta_usuario))
    os.environ.setdefault("HEADLESS", "true")
    if getattr(sys, "frozen", False):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(sys._MEIPASS) / "playwright-browsers"))

    if args.login:
        from auth_helper import capturar_sessao
        asyncio.run(capturar_sessao(args.login))
        return

    from waitress import create_server
    from painel import criar_app
    servidor = create_server(criar_app(), host="127.0.0.1", port=args.porta)
    url = f"http://127.0.0.1:{args.porta}"
    print(f"Painel local: {url}", flush=True)
    if not args.sem_navegador:
        Timer(0.3, webbrowser.open, args=(url,)).start()
    servidor.run()


if __name__ == "__main__":
    main()
