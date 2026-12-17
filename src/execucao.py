import asyncio
from contextlib import ExitStack, contextmanager
from threading import Lock, Thread

from applier import LIMITE_CANDIDATURAS_PADRAO, processar_candidaturas_aprovadas
from collector import executar_coleta
from configuracao import palavras_chave
from database import BASE_DIR
from matcher import processar_triagem_pendentes


ETAPAS = {"coletar": "Coleta", "triar": "Triagem", "aplicar": "Candidaturas"}
_mutex = Lock()
_estado = {"rodando": False, "etapas": {}}


class ExecucaoOcupada(RuntimeError):
    pass


@contextmanager
def reservar_execucao():
    trava = BASE_DIR / "data" / "execucao.lock"
    trava.parent.mkdir(parents=True, exist_ok=True)
    try:
        trava.mkdir()
    except FileExistsError:
        raise ExecucaoOcupada("Já existe uma execução do Job Hunter em andamento.") from None
    try:
        yield
    finally:
        trava.rmdir()


def progresso_atual() -> dict:
    with _mutex:
        return {"rodando": _estado["rodando"], "etapas": {k: v.copy() for k, v in _estado["etapas"].items()}}


def iniciar_execucao(etapas: list[str], *, enviar: bool, formularios: bool, provedor: str = "ollama", todas: bool = False) -> bool:
    with _mutex:
        if _estado["rodando"]:
            return False
        with ExitStack() as reserva:
            reserva.enter_context(reservar_execucao())
            anterior = _estado.copy()
            _estado.update(rodando=True, etapas={etapa: {"status": "Na fila", "percentual": 0} for etapa in etapas})
            posse = reserva.pop_all()
            try:
                Thread(target=_executar, args=(etapas, enviar, formularios, provedor, posse, todas), daemon=True).start()
            except RuntimeError:
                _estado.update(anterior)
                posse.close()
                raise
        return True


def _executar(etapas: list[str], enviar: bool, formularios: bool, provedor: str, reserva: ExitStack, todas: bool) -> None:
    async def rodar():
        for etapa in etapas:
            def registrar(concluidas, total):
                with _mutex:
                    _estado["etapas"][etapa].update(
                        percentual=concluidas * 100 // total if total else 100,
                        detalhe=f"{concluidas} de {total} {'buscas' if etapa == 'coletar' else 'vagas'} processadas",
                    )

            with _mutex:
                _estado["etapas"][etapa]["status"] = "Em andamento"
            if etapa == "coletar":
                await executar_coleta(palavras_chave(), progresso=registrar)
            elif etapa == "triar":
                await processar_triagem_pendentes(progresso=registrar, provedor=provedor)
            else:
                await processar_candidaturas_aprovadas(
                    limite_execucao=None if todas else LIMITE_CANDIDATURAS_PADRAO,
                    progresso=registrar, enviar=enviar, formularios=formularios, provedor=provedor,
                )
            with _mutex:
                _estado["etapas"][etapa].update(status="Concluída", percentual=100)

    try:
        with reserva:
            asyncio.run(rodar())
    except Exception as erro:
        mensagem = str(erro) if type(erro) is RuntimeError else "Falha na execução. Confira o perfil, os portais e os logs do painel."
        with _mutex:
            for dados in _estado["etapas"].values():
                if dados["status"] == "Em andamento":
                    dados.update(status="Falhou", detalhe=mensagem)
                elif dados["status"] == "Na fila":
                    dados.update(status="Não executada", detalhe=mensagem)
    finally:
        with _mutex:
            _estado["rodando"] = False
