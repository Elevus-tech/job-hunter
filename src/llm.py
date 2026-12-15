import asyncio
import json
import os
from typing import TypeVar

import httpx
from openai import APIError, APIStatusError, AsyncOpenAI
from pydantic import BaseModel

from configuracao import chave_gemini
from gemini import ENDPOINT, headers_gemini, modelo_gemini, texto_gemini
from ollama_local import modelo_ollama
from ollama_portatil import iniciar_portatil, url_ollama


MODELO_OPENAI_PADRAO = "gpt-6-luna"
ClienteLLM = AsyncOpenAI | httpx.AsyncClient

Resposta = TypeVar("Resposta", bound=BaseModel)


class RespostaIncompletaError(RuntimeError):
    """O modelo atingiu o limite de geração antes de terminar a resposta."""


class ClienteGemini(httpx.AsyncClient):
    pass


def criar_cliente_llm(etapa: str, *, provedor: str | None = None) -> tuple[ClienteLLM, str]:
    provedor = provedor or os.getenv("LLM_PROVIDER", "ollama").strip().lower()
    if provedor == "gemini":
        return ClienteGemini(headers=headers_gemini(chave_gemini()), timeout=90.0), modelo_gemini()
    if provedor == "ollama":
        return httpx.AsyncClient(
            base_url=url_ollama(),
            timeout=httpx.Timeout(180.0, connect=5.0),
            trust_env=False,
        ), modelo_ollama()
    if provedor == "openai":
        chave = os.getenv("OPENAI_API_KEY", "").strip()
        if not chave:
            raise ValueError("Variável OPENAI_API_KEY não configurada no arquivo .env.")
        modelo = os.getenv(f"OPENAI_MODEL_{etapa}", "").strip() or MODELO_OPENAI_PADRAO
        return AsyncOpenAI(api_key=chave, timeout=60.0), modelo
    raise ValueError("Defina LLM_PROVIDER como ollama, gemini ou openai no arquivo .env.")


async def verificar_modelo_llm(client: ClienteLLM, modelo: str) -> None:
    if isinstance(client, httpx.AsyncClient) and not isinstance(client, ClienteGemini):
        await asyncio.to_thread(iniciar_portatil)
        await chamar_ollama(client, "/api/show", {"model": modelo}, modelo)


async def chamar_ollama(
    client: httpx.AsyncClient, caminho: str, dados: dict, modelo: str
) -> dict:
    try:
        resposta = await client.post(caminho, json=dados)
        resposta.raise_for_status()
    except httpx.ConnectError:
        raise RuntimeError("Ollama indisponível. Abra o Ollama ou use Preparar modelo em Configurações.") from None
    except httpx.TimeoutException:
        raise RuntimeError(f"O Ollama excedeu o tempo de resposta para {modelo}.") from None
    except httpx.HTTPStatusError as erro:
        if erro.response.status_code == 404:
            raise RuntimeError(f"Modelo Ollama ausente. Use Preparar modelo em Configurações ou execute: ollama pull {modelo}") from None
        raise RuntimeError(f"Ollama retornou HTTP {erro.response.status_code} para {modelo}.") from None
    except httpx.RequestError as erro:
        raise RuntimeError(f"Falha na chamada ao Ollama: {type(erro).__name__}.") from None
    return resposta.json()


async def gerar_resposta_estruturada(
    client: ClienteLLM,
    modelo: str,
    instrucoes: str,
    dados: dict,
    schema: type[Resposta],
) -> Resposta:
    conteudo = json.dumps(dados, ensure_ascii=False)
    if isinstance(client, ClienteGemini):
        try:
            resposta = await client.post(ENDPOINT, json={
                "model": modelo, "store": False, "system_instruction": instrucoes, "input": conteudo,
                "response_format": {"type": "text", "mime_type": "application/json", "schema": schema.model_json_schema()},
            })
        except httpx.TimeoutException:
            raise RuntimeError("O Gemini excedeu o tempo de resposta. Tente novamente.") from None
        except httpx.RequestError:
            raise RuntimeError("Não foi possível receber uma resposta do Gemini.") from None
        return schema.model_validate_json(texto_gemini(resposta))
    if isinstance(client, httpx.AsyncClient):
        resultado = await chamar_ollama(
            client,
            "/api/chat",
            {
                "model": modelo,
                "messages": [
                    {"role": "system", "content": instrucoes},
                    {"role": "user", "content": conteudo},
                ],
                "format": schema.model_json_schema(),
                "stream": False,
                "think": False,
                "options": {"temperature": 0, "num_ctx": 8192},
            },
            modelo,
        )
        if not resultado.get("done") or resultado.get("done_reason") == "length":
            raise RespostaIncompletaError(f"O modelo {modelo} retornou uma resposta incompleta.")
        return schema.model_validate_json(resultado["message"]["content"])

    try:
        resposta = await client.responses.parse(
            model=modelo,
            input=[
                {"role": "developer", "content": instrucoes},
                {"role": "user", "content": conteudo},
            ],
            text_format=schema,
            store=False,
        )
    except APIStatusError as erro:
        codigo = f" ({erro.code})" if erro.code else ""
        raise RuntimeError(f"OpenAI retornou HTTP {erro.status_code}{codigo} para {modelo}.") from None
    except APIError as erro:
        raise RuntimeError(f"Falha na chamada à OpenAI para {modelo}: {type(erro).__name__}.") from None
    if resposta.status != "completed" or resposta.output_parsed is None:
        raise RuntimeError(
            f"O modelo {modelo} não entregou uma resposta estruturada "
            f"(status: {resposta.status})."
        )
    return resposta.output_parsed
