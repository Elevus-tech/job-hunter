import os
import random
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit
from dotenv import load_dotenv
from playwright.async_api import BrowserContext
from database import BASE_DIR
from configuracao import gravar_local

load_dotenv(BASE_DIR / ".env")

AUTH_DIR = BASE_DIR / "data" / "auth_state"


def executavel_chromium() -> dict:
    caminho = os.getenv("CHROMIUM_EXECUTABLE_PATH")
    return {"executable_path": caminho} if caminho and Path(caminho).is_file() else {}


def estado_do_portal(estado: dict, portal: str) -> dict:
    raiz = f"{portal}.com.br"

    def pertence(dominio: str | None) -> bool:
        dominio = (dominio or "").lower().lstrip(".")
        return dominio == raiz or dominio.endswith(f".{raiz}")

    return {
        "cookies": [cookie for cookie in estado.get("cookies", []) if pertence(cookie.get("domain"))],
        "origins": [origem for origem in estado.get("origins", []) if pertence(urlsplit(origem["origin"]).hostname)],
    }


async def salvar_estado_portal(contexto: BrowserContext, portal: str) -> None:
    estado = estado_do_portal(await contexto.storage_state(), portal)
    gravar_local(AUTH_DIR / f"{portal}.json", json.dumps(estado))


async def pausa_humana(min_seg: float = 1.5, max_seg: float = 4.0) -> None:
    """Aplica atraso aleatório entre interações para mitigar bloqueios anti-bot."""
    await asyncio.sleep(random.uniform(min_seg, max_seg))


async def criar_contexto_portal(playwright, portal: str, *, headless: bool | None = None) -> BrowserContext:
    """
    Inicializa o navegador reutilizando cookies salvos do portal (catho ou infojobs).
    Adapta-se automaticamente ao modo headless e executável conforme o ambiente (.env).
    """
    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    state_file = AUTH_DIR / f"{portal}.json"

    headless_mode = headless if headless is not None else os.getenv("HEADLESS", "false").strip().lower() == "true"

    launch_args = {
        "headless": headless_mode,
        "args": [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
        ],
    }
    launch_args.update(executavel_chromium())

    browser = await playwright.chromium.launch(**launch_args)

    context_args = {
        "viewport": {"width": 1366, "height": 768},
        "locale": "pt-BR",
        "timezone_id": "America/Sao_Paulo",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    }

    if state_file.exists():
        context_args["storage_state"] = estado_do_portal(json.loads(state_file.read_text(encoding="utf-8")), portal)
        print(f"[INFO] Sessão carregada com sucesso para o portal: {portal}")
    else:
        print(f"[AVISO] Arquivo de sessão não encontrado para {portal}. Necessário autenticar.")

    return await browser.new_context(**context_args)
