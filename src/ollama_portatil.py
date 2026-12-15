import atexit
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from threading import Lock

import httpx

from database import BASE_DIR


URL_LOCAL = "http://127.0.0.1:11434"
VERSAO = "v0.40.22"
ARQUIVO = "ollama-windows-amd64.zip"
URL_PACOTE = f"https://github.com/ollama/ollama/releases/download/{VERSAO}/{ARQUIVO}"
SHA256 = "8c07d3b7cdc20d8d5a5e129b44f2001e1bd55a06623c448ddcfa91673103f0a8"
TAMANHO = 1_770_695_005
PASTA = BASE_DIR / "data" / f"ollama-{VERSAO}"
_mutex = Lock()
_processo = None


def url_ollama() -> str:
    return os.getenv("OLLAMA_BASE_URL") or URL_LOCAL


def suporta_portatil() -> bool:
    return (sys.platform == "win32" and bool(getattr(sys, "frozen", False))
            and platform.machine().upper() in {"AMD64", "X86_64"} and url_ollama() == URL_LOCAL)


def ollama_ativo() -> bool:
    try:
        resposta = httpx.get(f"{url_ollama().rstrip('/')}/api/version", timeout=2, trust_env=False)
        resposta.raise_for_status()
        return bool(resposta.json().get("version"))
    except (httpx.HTTPError, ValueError):
        return False


def baixar_portatil(atualizar) -> None:
    PASTA.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(PASTA.parent).free < 6_000_000_000:
        raise RuntimeError("Libere pelo menos 6 GB para preparar o Ollama, além do espaço para o modelo.")
    with tempfile.TemporaryDirectory(dir=PASTA.parent) as temporario:
        pacote = Path(temporario) / ARQUIVO
        soma = hashlib.sha256()
        recebidos = 0
        try:
            with httpx.stream("GET", URL_PACOTE, follow_redirects=True, timeout=45) as resposta, pacote.open("wb") as saida:
                resposta.raise_for_status()
                for bloco in resposta.iter_bytes(chunk_size=1024 * 1024):
                    recebidos += len(bloco)
                    if recebidos > TAMANHO:
                        raise RuntimeError("O pacote do Ollama tem um tamanho inesperado.")
                    soma.update(bloco)
                    saida.write(bloco)
                    atualizar("Baixando o Ollama portátil", 100 * recebidos // TAMANHO)
        except httpx.HTTPError:
            raise RuntimeError("Não foi possível baixar o Ollama do GitHub. Confira sua conexão e tente novamente.") from None
        if recebidos != TAMANHO or soma.hexdigest() != SHA256:
            raise RuntimeError("A verificação do pacote do Ollama falhou. Tente baixar novamente.")

        atualizar("Extraindo o Ollama portátil", None)
        destino = Path(temporario) / "extraido"
        with zipfile.ZipFile(pacote) as arquivo:
            arquivo.extractall(destino)
        if not (destino / "ollama.exe").is_file():
            raise RuntimeError("O pacote do Ollama não contém o executável esperado.")
        try:
            destino.rename(PASTA)
        except FileExistsError:
            if not (PASTA / "ollama.exe").is_file():
                raise


def encerrar_portatil() -> None:
    if _processo is not None and _processo.poll() is None:
        _processo.terminate()


def iniciar_portatil(*, baixar=False, atualizar=None) -> bool:
    if not suporta_portatil():
        return False
    global _processo
    with _mutex:
        if ollama_ativo():
            return True
        executavel = PASTA / "ollama.exe"
        if not executavel.is_file():
            if not baixar:
                return False
            baixar_portatil(atualizar)
        if _processo is None or _processo.poll() is not None:
            ambiente = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1"}
            with (PASTA.parent / "ollama.log").open("ab") as log:
                _processo = subprocess.Popen([str(executavel), "serve"], cwd=PASTA, env=ambiente,
                                             stdout=log, stderr=subprocess.STDOUT,
                                             creationflags=subprocess.CREATE_NO_WINDOW)
        if atualizar:
            atualizar("Iniciando o Ollama", None)
        limite = time.monotonic() + 25
        while time.monotonic() < limite:
            if ollama_ativo():
                return True
            if _processo.poll() is not None:
                break
            time.sleep(.25)
        raise RuntimeError("O Ollama portátil não iniciou. Confira o arquivo ollama.log na pasta de dados.")


atexit.register(encerrar_portatil)
