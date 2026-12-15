import json
import os
import re

import httpx

from configuracao import gravar_local
from database import BASE_DIR


API_GEMINI = "https://generativelanguage.googleapis.com/v1beta"
ENDPOINT = f"{API_GEMINI}/interactions"
MODELO_PADRAO = "gemini-3.1-flash-lite"
MODELO_PATH = BASE_DIR / "data" / "gemini-modelo.txt"
NOME_MODELO = re.compile(r"gemini-[a-z0-9][a-z0-9.-]{0,118}")
MODELO_ESPECIALIZADO = re.compile(r"-(?:embedding|image|video|live|audio|tts|translate|robotics|omni|computer-use)(?:-|$)")


def modelo_gemini() -> str:
    if MODELO_PATH.is_file():
        return MODELO_PATH.read_text(encoding="utf-8").strip()
    return os.getenv("GEMINI_MODEL", "").strip() or MODELO_PADRAO


def headers_gemini(chave: str) -> dict:
    if not chave:
        raise ValueError("Conecte o Gemini em Configurações antes de continuar.")
    return {"x-goog-api-key": chave, "Api-Revision": "2026-05-20"}


def dados_gemini(resposta: httpx.Response) -> dict:
    try:
        resposta.raise_for_status()
        resultado = resposta.json()
    except httpx.HTTPStatusError as erro:
        status = erro.response.status_code
        mensagens = {
            401: "O Gemini não aceitou a chave. Confira a configuração da API.",
            403: "O Google recusou o acesso. Confira as permissões da chave e do projeto.",
            404: "O modelo não está disponível para esta chave ou para a API usada pelo painel.",
            429: "O Gemini atingiu o limite de requisições ou de cota deste projeto.",
            503: "O modelo Gemini está temporariamente indisponível. Tente novamente ou escolha outro modelo.",
        }
        raise RuntimeError(mensagens.get(status, f"Gemini retornou HTTP {status}. Confira a chave, o modelo e a cota.")) from None
    except ValueError:
        raise RuntimeError("O Gemini retornou uma resposta inválida.") from None
    if not isinstance(resultado, dict):
        raise RuntimeError("O Gemini retornou uma resposta inválida.")
    return resultado


def texto_gemini(resposta: httpx.Response) -> str:
    resultado = dados_gemini(resposta)

    if resultado.get("status") == "completed":
        for etapa in reversed(resultado.get("steps", [])):
            if etapa.get("type") == "model_output":
                texto = "".join(p.get("text", "") for p in etapa.get("content", []) if p.get("type") == "text")
                if texto:
                    return texto
    raise RuntimeError("O Gemini não retornou texto completo.")


def consultar_gemini(chave: str, dados: dict, *, modelo: str | None = None, timeout: float = 90.0) -> str:
    try:
        resposta = httpx.post(ENDPOINT, headers=headers_gemini(chave),
                              json={"model": modelo or modelo_gemini(), "store": False, **dados}, timeout=timeout)
    except httpx.TimeoutException:
        raise RuntimeError("O Gemini excedeu o tempo de resposta. Tente novamente.") from None
    except httpx.RequestError:
        raise RuntimeError("Não foi possível receber uma resposta do Gemini.") from None
    return texto_gemini(resposta)


def listar_modelos_gemini(chave: str) -> list[dict]:
    headers = headers_gemini(chave)
    modelos = {}
    params = {"pageSize": 100}
    paginas = set()
    try:
        with httpx.Client(headers=headers, timeout=12) as cliente:
            while True:
                dados = dados_gemini(cliente.get(f"{API_GEMINI}/models", params=params))
                for item in dados.get("models", []):
                    nome = item.get("name", "").removeprefix("models/")
                    if (NOME_MODELO.fullmatch(nome) and "generateContent" in item.get("supportedGenerationMethods", [])
                            and not MODELO_ESPECIALIZADO.search(nome)):
                        modelos[nome] = {"id": nome, "nome": item.get("displayName") or nome}
                proxima = dados.get("nextPageToken")
                if not proxima or proxima in paginas:
                    break
                paginas.add(proxima)
                params["pageToken"] = proxima
    except httpx.RequestError:
        raise RuntimeError("Não foi possível consultar o catálogo do Gemini. Tente novamente.") from None
    return sorted(modelos.values(), key=lambda modelo: modelo["id"], reverse=True)


def testar_modelo_gemini(chave: str, modelo: str) -> None:
    if not NOME_MODELO.fullmatch(modelo) or MODELO_ESPECIALIZADO.search(modelo):
        raise ValueError("Escolha um modelo Gemini compatível com texto.")
    texto = consultar_gemini(chave, {
        "input": 'Retorne {"disponivel": true}.',
        "response_format": {"type": "text", "mime_type": "application/json", "schema": {
            "type": "object", "properties": {"disponivel": {"type": "boolean"}}, "required": ["disponivel"],
        }},
    }, modelo=modelo, timeout=30)
    try:
        if json.loads(texto) == {"disponivel": True}:
            return
    except ValueError:
        pass
    raise RuntimeError("O modelo respondeu, mas falhou no teste de saída estruturada.")


def salvar_modelo_gemini(modelo: str) -> None:
    gravar_local(MODELO_PATH, modelo)
