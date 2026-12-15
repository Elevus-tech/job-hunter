import re
from datetime import datetime
from pathlib import Path

from matcher import OUTPUT_DIR


NOME_CURRICULO = re.compile(r"cv_([0-9]{1,19})_[\w-]*\.pdf")


def localizar_curriculo(nome: str) -> Path | None:
    if not NOME_CURRICULO.fullmatch(nome):
        return None
    try:
        caminho = (OUTPUT_DIR / nome).resolve(strict=True)
        if caminho.parent == OUTPUT_DIR.resolve() and caminho.name == nome and caminho.is_file():
            return caminho
    except (OSError, RuntimeError):
        pass
    return None


def listar_curriculos(vagas, busca: str) -> list[dict]:
    if not OUTPUT_DIR.is_dir():
        return []
    por_id = {vaga["id"]: vaga for vaga in vagas}
    itens = []
    for arquivo in OUTPUT_DIR.glob("cv_*.pdf"):
        caminho = localizar_curriculo(arquivo.name)
        if caminho is None:
            continue
        vaga_id = int(NOME_CURRICULO.fullmatch(arquivo.name)[1])
        vaga = por_id.get(vaga_id)
        titulo = vaga["titulo"] if vaga else arquivo.stem.split("_", 2)[2].replace("_", " ") or "Currículo"
        empresa = (vaga["empresa"] or "") if vaga else ""
        if busca and busca.casefold() not in f"{titulo} {empresa} #{vaga_id} {arquivo.name}".casefold():
            continue
        try:
            modificado = caminho.stat().st_mtime
        except OSError:
            continue
        itens.append({"arquivo": arquivo.name, "vaga_id": vaga_id, "titulo": titulo, "empresa": empresa,
                      "portal": vaga["portal"] if vaga else "", "data": datetime.fromtimestamp(modificado),
                      "ordenacao": modificado})
    return sorted(itens, key=lambda item: (item["ordenacao"], item["arquivo"]), reverse=True)
