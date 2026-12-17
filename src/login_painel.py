import asyncio
import os
import secrets
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic
from urllib.parse import urlencode

from playwright.async_api import Error as PlaywrightError, async_playwright

from auth_helper import PORTAIS, abrir_navegador_login, verificar_autenticacao
from execucao import reservar_execucao
from session_manager import salvar_estado_portal


_mutex = Lock()
_login = {}
_EM_ANDAMENTO = {"abrindo", "aguardando", "verificando"}


async def _encerrar(processo):
    if processo.returncode is None:
        processo.terminate()
        try:
            await asyncio.wait_for(processo.wait(), timeout=3)
        except TimeoutError:
            processo.kill()
            await processo.wait()


async def _aguardar_servidor(porta):
    for _ in range(50):
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", porta)
            writer.close()
            return
        except OSError:
            await asyncio.sleep(.1)
    raise RuntimeError("O navegador de login do Docker não iniciou.")


@asynccontextmanager
async def _tela_login():
    porta_publica = os.getenv("LOGIN_PORTA", "")
    if not porta_publica:
        yield {}, ""
        return

    async with AsyncExitStack() as recursos:
        pasta = Path(recursos.enter_context(TemporaryDirectory()))
        senha = secrets.token_hex(4)
        arquivo = pasta / "vnc"
        arquivo.write_text(senha + "\n", encoding="ascii")

        async def iniciar(*comando, stdout=asyncio.subprocess.DEVNULL):
            processo = await asyncio.create_subprocess_exec(
                *comando, stdout=stdout, stderr=asyncio.subprocess.DEVNULL,
            )
            recursos.push_async_callback(_encerrar, processo)
            return processo

        xvfb = await iniciar("Xvfb", "-displayfd", "1", "-screen", "0", "1280x900x24", "-nolisten", "tcp",
                             stdout=asyncio.subprocess.PIPE)
        display = (await asyncio.wait_for(xvfb.stdout.readline(), timeout=8)).decode().strip()
        if not display.isdecimal():
            raise RuntimeError("Não foi possível abrir a tela de login do Docker.")
        await iniciar("x11vnc", "-display", f":{display}", "-localhost", "-rfbport", "5900",
                      "-forever", "-passwdfile", str(arquivo))
        await _aguardar_servidor(5900)
        await iniciar("websockify", "--web", "/usr/share/novnc", "6080", "127.0.0.1:5900")
        await _aguardar_servidor(6080)
        parametros = urlencode({"autoconnect": "1", "resize": "scale", "password": senha})
        yield {**os.environ, "DISPLAY": f":{display}"}, f"http://127.0.0.1:{int(porta_publica)}/vnc.html#{parametros}"


def status_login(portal, dono):
    with _mutex:
        if _login.get("portal") != portal or _login.get("dono") != dono:
            return {"estado": "inativo", "mensagem": "Clique em Entrar para iniciar o login.", "url": ""}
        return {campo: _login[campo] for campo in ("estado", "mensagem", "url")}


def portal_login_ativo():
    with _mutex:
        return _login.get("portal") if _login.get("estado") in _EM_ANDAMENTO else None


def iniciar_login(portal, dono):
    with _mutex:
        if _login.get("estado") in _EM_ANDAMENTO:
            return False
        _login.update(portal=portal, dono=dono, estado="abrindo", mensagem="Abrindo o navegador do portal…", url="", cancelar=False)
        Thread(target=_executar_login, args=(portal,), daemon=True).start()
        return True


def comandar_login(portal, dono, comando):
    with _mutex:
        if (_login.get("portal"), _login.get("dono")) != (portal, dono) or _login["estado"] not in _EM_ANDAMENTO:
            return
        if comando == "cancelar":
            _login["cancelar"] = True
        elif comando == "salvar" and _login["estado"] == "aguardando":
            _login.update(estado="verificando", mensagem="Confirmando a sessão com o portal…")


async def _realizar_login(portal):
    async with _tela_login() as (ambiente, url), async_playwright() as playwright:
        contexto = await abrir_navegador_login(playwright, ambiente=ambiente)
        try:
            pagina = contexto.pages[0] if contexto.pages else await contexto.new_page()
            await pagina.goto(PORTAIS[portal], wait_until="domcontentloaded", timeout=20000)
            mensagem = "Abra o navegador de login abaixo." if url else "O navegador do portal abriu em uma janela separada."
            with _mutex:
                _login.update(estado="aguardando", mensagem=mensagem, url=url)
            limite = monotonic() + 600
            while monotonic() < limite and contexto.pages:
                with _mutex:
                    cancelar, estado = _login["cancelar"], _login["estado"]
                if cancelar:
                    return "inativo", "Login cancelado."
                if estado == "verificando":
                    try:
                        resultado, _ = await verificar_autenticacao(contexto, portal)
                    except PlaywrightError:
                        resultado = "indisponivel"
                    if resultado == "conectada":
                        with _mutex:
                            if _login["cancelar"]:
                                return "inativo", "Login cancelado."
                        await salvar_estado_portal(contexto, portal)
                        return "conectada", "Sessão confirmada e salva."
                    with _mutex:
                        _login.update(estado="aguardando", mensagem="A sessão ainda não foi confirmada. Termine o login no portal e tente salvar novamente.")
                await asyncio.sleep(.25)
            return "inativo", "A janela fechou ou o tempo de login terminou. Inicie novamente."
        finally:
            await contexto.close()


def _executar_login(portal):
    estado, mensagem = "erro", "Não foi possível abrir ou salvar a sessão. Confira a conexão e o navegador."
    try:
        with reservar_execucao():
            estado, mensagem = asyncio.run(_realizar_login(portal))
    except RuntimeError as erro:
        estado, mensagem = "erro", str(erro)
    except (OSError, PlaywrightError):
        pass
    finally:
        with _mutex:
            _login.update(estado=estado, mensagem=mensagem, url="")
