import asyncio
import re
import sys
from urllib.parse import urlsplit
from playwright.async_api import async_playwright
from session_manager import AUTH_DIR, executavel_chromium, salvar_estado_portal

PORTAIS = {
    "catho": "https://seguro.catho.com.br/signin/",
    "infojobs": "https://www.infojobs.com.br/Candidate/Default.aspx",
}
URL_SESSAO = {
    "catho": "https://www.catho.com.br/curriculo/dados-pessoais/",
    "infojobs": "https://www.infojobs.com.br/Candidate/Default.aspx",
}


async def abrir_navegador_login(playwright, *, ambiente=None):
    perfil = AUTH_DIR / "navegador-login" / ("docker" if ambiente else "local")
    opcoes = {"env": ambiente, "args": ["--window-position=0,0", "--window-size=1280,900"]} if ambiente else {}
    return await playwright.chromium.launch_persistent_context(
        str(perfil), headless=False, no_viewport=True, locale="pt-BR", timezone_id="America/Sao_Paulo",
        **opcoes, **executavel_chromium(),
    )


async def verificar_autenticacao(contexto, portal):
    page = await contexto.new_page()
    try:
        resposta = await page.goto(URL_SESSAO[portal], wait_until="domcontentloaded", timeout=12000)
        url = urlsplit(page.url)
        if re.search(r"signin|/login|/entrar|login\.", f"{url.hostname}{url.path}", re.I):
            return "expirada", "O portal redirecionou para o login. Renove a sessão."
        if resposta and resposta.status in (401, 403):
            return "incerta", "O portal recusou o acesso à área da conta. Confira ou renove a sessão."
        if resposta is None or not resposta.ok:
            return "indisponivel", "O portal não respondeu com uma página válida."
        if url.hostname not in {f"{portal}.com.br", f"www.{portal}.com.br", f"seguro.{portal}.com.br"}:
            return "incerta", "O portal redirecionou para outro domínio."
        if await page.locator("input[type=password]:visible").count():
            return "expirada", "O portal ainda está pedindo o login."
        if portal == "catho" and url.path.rstrip("/") == "/curriculo/dados-pessoais":
            return "conectada", "Área do currículo acessível com a sessão."
        autenticado = page.locator("a[href*='logout' i], a[href*='signout' i], a[href*='/sair' i]").first
        if await autenticado.count() or await page.get_by_text(re.compile(r"^\s*Olá,?\s+\S", re.I)).first.count():
            return "conectada", "Conta reconhecida pelo portal."
        if portal == "infojobs" and url.path.lower() == "/candidate/default.aspx":
            if await page.get_by_role("link", name=re.compile(r"^(?:minhas )?candidaturas$", re.I)).count():
                return "conectada", "Área de candidaturas acessível."
        return "incerta", "Portal acessível, mas a sessão não pôde ser confirmada."
    finally:
        await page.close()


async def capturar_sessao(portal: str) -> None:
    """
    Abre uma instância visível do navegador para autenticação manual no portal
    e persiste os cookies e o armazenamento local para uso posterior em modo headless.
    """
    if portal not in PORTAIS:
        print(f"[ERRO] Portal inválido: '{portal}'. Opções disponíveis: {list(PORTAIS.keys())}")
        return

    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    state_file = AUTH_DIR / f"{portal}.json"

    async with async_playwright() as p:
        contexto = await abrir_navegador_login(p)
        try:
            page = contexto.pages[0] if contexto.pages else await contexto.new_page()
            print(f"[INFO] Acessando {PORTAIS[portal]}...")
            await page.goto(PORTAIS[portal], wait_until="domcontentloaded")
            print("\n[AÇÃO NECESSÁRIA] Realize o login manualmente na janela do navegador.")
            if portal == "infojobs":
                print("Se o Google bloquear esta janela, volte ao InfoJobs e entre com e-mail e senha do portal.")
                print("Para definir uma senha, use 'Esqueceu sua senha?' com o e-mail da conta existente.")
            print("Após concluir a autenticação e visualizar seu painel, pressione ENTER neste terminal.")
            await asyncio.to_thread(input)
            estado, mensagem = await verificar_autenticacao(contexto, portal)
            if estado == "conectada":
                await salvar_estado_portal(contexto, portal)
                print(f"[SUCESSO] Sessão salva em: {state_file}")
            else:
                print(f"[AVISO] {mensagem} A sessão anterior foi preservada.")
        finally:
            await contexto.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso correto: python src/auth_helper.py <catho|infojobs>")
        sys.exit(1)

    portal_alvo = sys.argv[1].strip().lower()
    asyncio.run(capturar_sessao(portal_alvo))
