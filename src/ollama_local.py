import json
import os
from threading import Lock, Thread

import httpx

from configuracao import gravar_local
from database import BASE_DIR
from ollama_portatil import iniciar_portatil, ollama_ativo, url_ollama


MODELOS = {
    "qwen3.5:2b": {"perfil": "Leve", "download": "2,7–3,1 GB", "ram": "8 GB", "vram": "4 GB"},
    "qwen3.5:4b": {"perfil": "Equilibrado", "download": "3,3–4,0 GB", "ram": "12 GB (16 GB recomendados)", "vram": "6 GB"},
    "qwen3.5:9b": {"perfil": "Mais capaz", "download": "6,6–7,6 GB", "ram": "16 GB (24 GB recomendados)", "vram": "12 GB"},
}
MODELO_PADRAO = "qwen3.5:4b"
MODELO_PATH = BASE_DIR / "data" / "ollama-modelo.txt"
_mutex = Lock()
_estado = {"rodando": False, "mensagem": "", "percentual": None}


def modelo_ollama() -> str:
    if MODELO_PATH.is_file():
        return MODELO_PATH.read_text(encoding="utf-8").strip()
    return os.getenv("OLLAMA_MODEL", "").strip() or MODELO_PADRAO


def salvar_modelo_ollama(modelo: str) -> None:
    if modelo not in MODELOS:
        raise ValueError("Escolha um dos modelos exibidos em Configurações.")
    gravar_local(MODELO_PATH, modelo)


def status_ollama() -> dict:
    with _mutex:
        estado = _estado.copy()
    if estado["rodando"]:
        return estado
    modelo = modelo_ollama()
    if estado.get("modelo") != modelo:
        estado.update(mensagem="", percentual=None)
    try:
        resposta = httpx.get(f"{url_ollama().rstrip('/')}/api/tags", timeout=2, trust_env=False)
        resposta.raise_for_status()
        nomes = {item["name"] for item in resposta.json().get("models", [])}
    except (httpx.HTTPError, ValueError):
        if estado["percentual"] == 100:
            estado.update(mensagem="", percentual=None)
        return {**estado, "conectado": False, "instalado": False}
    return {**estado, "conectado": True, "instalado": modelo in nomes}


def preparar_modelo(modelo: str) -> bool:
    with _mutex:
        if _estado["rodando"]:
            return False
        salvar_modelo_ollama(modelo)
        _estado.update(rodando=True, mensagem="Conferindo o Ollama…", percentual=None, modelo=modelo)
        Thread(target=_preparar, args=(modelo,), daemon=True).start()
        return True


def _atualizar(mensagem, percentual) -> None:
    with _mutex:
        _estado.update(mensagem=mensagem, percentual=percentual)


def _baixar_modelo(modelo: str) -> None:
    url = url_ollama().rstrip("/")
    with httpx.Client(timeout=httpx.Timeout(120, connect=5), trust_env=False) as cliente:
        resposta = cliente.post(f"{url}/api/show", json={"model": modelo})
        if resposta.is_success:
            return
        if resposta.status_code != 404:
            resposta.raise_for_status()
        _atualizar(f"Baixando {modelo}", None)
        progresso = {}
        with cliente.stream("POST", f"{url}/api/pull", json={"model": modelo}) as resposta:
            resposta.raise_for_status()
            for linha in resposta.iter_lines():
                if not linha:
                    continue
                evento = json.loads(linha)
                if "error" in evento:
                    raise RuntimeError(f"O Ollama não concluiu o download de {modelo}. Confira a conexão e o espaço livre.")
                if evento.get("status") == "success":
                    return
                if evento.get("digest") and evento.get("total"):
                    progresso[evento["digest"]] = (evento.get("completed", 0), evento["total"])
                    concluido = sum(item[0] for item in progresso.values())
                    total = sum(item[1] for item in progresso.values())
                    _atualizar(f"Baixando {modelo}", min(99, concluido * 100 // total))
    raise RuntimeError(f"O download de {modelo} foi interrompido. Tente novamente.")


def _preparar(modelo: str) -> None:
    try:
        if not ollama_ativo() and not iniciar_portatil(baixar=True, atualizar=_atualizar):
            raise RuntimeError("Abra o Ollama no computador e tente novamente. O link de instalação está nesta página.")
        _baixar_modelo(modelo)
        _atualizar(f"{modelo} pronto para usar.", 100)
    except RuntimeError as erro:
        _atualizar(str(erro), None)
    except (OSError, httpx.HTTPError, ValueError):
        _atualizar("Falha ao preparar o Ollama. Confira a conexão e o espaço livre e tente novamente.", None)
    finally:
        with _mutex:
            _estado["rodando"] = False
