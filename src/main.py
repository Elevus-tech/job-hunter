import argparse
import asyncio
from database import init_db, get_connection, registrar_motivo
from collector import executar_coleta
from configuracao import palavras_chave
from elegibilidade import MOTIVO_LOCAL_FORA, MOTIVO_PCD, avaliar_anuncio_salvo
from matcher import carregar_perfil_mestre, processar_triagem_pendentes
from applier import processar_candidaturas_aprovadas
from execucao import reservar_execucao


def reabilitar_vagas_descartadas() -> None:
    """Retorna vagas com status 'descartada' para 'coletada' para nova triagem."""
    with get_connection() as conn:
        cursor = conn.execute("UPDATE vagas SET status = 'coletada' WHERE status = 'descartada'")
        print(f"[INFO] {cursor.rowcount} vagas descartadas foram reabilitadas para nova triagem.")


def reabilitar_vagas_revisao() -> None:
    """Retorna vagas com status 'revisao_pendente' para 'aprovada' para nova tentativa de candidatura."""
    with get_connection() as conn:
        cursor = conn.execute("UPDATE vagas SET status = 'aprovada' WHERE status = 'revisao_pendente'")
        print(f"[INFO] {cursor.rowcount} vagas em revisão foram reabilitadas para candidatura.")


def limpar_cache_e_reavaliar() -> None:
    """Limpa o cache de respostas incorretas e retorna vagas pendentes para nova triagem."""
    with get_connection() as conn:
        conn.execute("DELETE FROM respostas_cache")
        cursor = conn.execute(
            "UPDATE vagas SET status = 'coletada' WHERE status IN ('aprovada', 'revisao_pendente')"
        )
        print(f"[INFO] Cache de respostas limpo e {cursor.rowcount} vagas devolvidas para triagem.")


def reavaliar_revisoes_elegibilidade() -> None:
    pcd = carregar_perfil_mestre().get("respostas_candidatura", {}).get("pcd")
    devolvidas = recusadas = 0
    with get_connection() as conn:
        vagas = conn.execute(
            """SELECT v.id, v.portal, v.titulo, v.descricao, r.motivo
               FROM vagas v LEFT JOIN revisoes_vagas r ON r.vaga_id=v.id
               WHERE v.status='revisao_pendente' AND (v.tipo_candidatura='anuncio_em_revisao'
                   OR lower(r.motivo) LIKE 'localidade%' OR lower(r.motivo) = 'vaga exclusiva para pcd')"""
        ).fetchall()
        for vaga in vagas:
            motivo = vaga["motivo"] or ""
            motivo_salvo = avaliar_anuncio_salvo(vaga["portal"], vaga["titulo"], vaga["descricao"] or "", pcd)
            if pcd is False and (motivo.lower() == MOTIVO_PCD.lower() or motivo_salvo == MOTIVO_PCD):
                conn.execute("UPDATE vagas SET status='recusada', atualizado_em=CURRENT_TIMESTAMP WHERE id=?", (vaga["id"],))
                registrar_motivo(conn, vaga["id"], MOTIVO_PCD)
                recusadas += 1
            elif motivo.lower().startswith("localidade") or (
                not motivo and motivo_salvo and motivo_salvo.startswith(MOTIVO_LOCAL_FORA)
            ):
                conn.execute("UPDATE vagas SET status='coletada', atualizado_em=CURRENT_TIMESTAMP WHERE id=?", (vaga["id"],))
                conn.execute("UPDATE revisoes_vagas SET motivo=NULL, autorizadas=0 WHERE vaga_id=?", (vaga["id"],))
                devolvidas += 1
    print(f"[INFO] {devolvidas} vagas de localidade devolvidas à coleta; {recusadas} vagas exclusivas para PcD recusadas.")


async def main() -> None:
    """Orquestra a execução modular ou completa do pipeline de vagas."""
    parser = argparse.ArgumentParser(description="Coleta, triagem e candidatura de vagas.")
    parser.add_argument(
        "modo", nargs="?", default="tudo", type=lambda valor: valor.strip().lower(),
        choices=("tudo", "coletar", "triagem", "diario", "aplicar", "reset", "reset-aplicar", "limpar-cache", "reavaliar-revisoes"),
    )
    parser.add_argument("--todas", action="store_true", help="Processa todas as vagas aprovadas com o modo aplicar.")
    parser.add_argument("--portal", choices=("catho", "infojobs"), help="Restringe o modo coletar a um portal.")
    parser.add_argument("--termo", type=str.strip, help="Restringe o modo coletar a um termo.")
    parser.add_argument("--filtro", choices=("sp-capital", "home-office"), help="Restringe o modo coletar a um filtro.")
    args = parser.parse_args()
    modo = args.modo
    if args.todas and modo != "aplicar":
        parser.error("--todas só pode ser usado com o modo aplicar.")
    if modo != "coletar" and any(valor is not None for valor in (args.portal, args.termo, args.filtro)):
        parser.error("--portal, --termo e --filtro só podem ser usados com o modo coletar.")
    if args.termo == "":
        parser.error("--termo precisa conter um texto de busca.")

    init_db()

    if modo == "reset":
        reabilitar_vagas_descartadas()
        return

    if modo == "reset-aplicar":
        reabilitar_vagas_revisao()
        return

    if modo == "limpar-cache":
        limpar_cache_e_reavaliar()
        return

    if modo == "reavaliar-revisoes":
        reavaliar_revisoes_elegibilidade()
        return

    with reservar_execucao():
        await executar_rotina(modo, args)


async def executar_rotina(modo, args):
    if modo == "coletar":
        termos = [args.termo] if args.termo is not None else palavras_chave()
        await executar_coleta(termos, portal_alvo=args.portal, filtro=args.filtro)
    elif modo in ("tudo", "diario"):
        await executar_coleta(palavras_chave())

    if modo in ("tudo", "triagem", "diario"):
        await processar_triagem_pendentes()

    if modo in ("tudo", "aplicar"):
        if args.todas:
            await processar_candidaturas_aprovadas(limite_execucao=None)
        else:
            await processar_candidaturas_aprovadas()


if __name__ == "__main__":
    asyncio.run(main())
