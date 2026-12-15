import json
import os
import tempfile
from pathlib import Path

from database import BASE_DIR

PROFILE_PATH = BASE_DIR / "profile" / "master_profile.json"
TERMOS_PATH = BASE_DIR / "data" / "palavras.json"
GEMINI_PATH = BASE_DIR / "data" / "gemini.key"
PALAVRAS_PADRAO = ["desenvolvedor", "python", "php", "wordpress", "sistemas", "suporte técnico", "assistente ti"]


def gravar_local(caminho: Path, texto: str) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=caminho.parent, delete=False) as arquivo:
            temporario = Path(arquivo.name)
            arquivo.write(texto)
        os.replace(temporario, caminho)
    finally:
        if temporario is not None:
            temporario.unlink(missing_ok=True)


def palavras_chave() -> list[str]:
    if not TERMOS_PATH.is_file():
        return PALAVRAS_PADRAO.copy()
    return json.loads(TERMOS_PATH.read_text(encoding="utf-8"))


def salvar_palavras(texto: str) -> None:
    termos = {}
    for linha in texto.replace(",", "\n").splitlines():
        termo = " ".join(linha.split())
        if termo:
            termos.setdefault(termo.casefold(), termo)
    if not 1 <= len(termos) <= 30 or any(len(termo) > 80 for termo in termos.values()):
        raise ValueError("Informe de 1 a 30 palavras-chave com até 80 caracteres cada.")
    gravar_local(TERMOS_PATH, json.dumps(list(termos.values()), ensure_ascii=False, indent=2) + "\n")


def chave_gemini() -> str:
    if GEMINI_PATH.is_file():
        return GEMINI_PATH.read_text(encoding="utf-8").strip()
    return os.getenv("GEMINI_API_KEY", "").strip()


def salvar_chave(chave: str) -> None:
    chave = chave.strip()
    if len(chave) > 512 or any(letra.isspace() for letra in chave):
        raise ValueError("Confira o formato da chave do Gemini.")
    gravar_local(GEMINI_PATH, chave)
