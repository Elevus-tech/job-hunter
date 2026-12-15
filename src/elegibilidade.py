import re

from collector import gerar_slug_url, texto_principal_infojobs


MOTIVO_PCD = "vaga exclusiva para PcD"
MOTIVO_LOCAL_FORA = "localidade fora de São Paulo capital, sem trabalho remoto confirmado"
MOTIVO_LOCAL_INCERTO = "localidade ou modalidade não confirmada no anúncio"
TEXTO_PCD = r"(?:p\.?c\.?d|pessoas? com defici[eê]ncia|portador(?:a)? de defici[eê]ncia)"
EXCLUSIVA_PCD = re.compile(
    rf"\b(?:exclusiv[ao]s?|exclusivamente|reservad[ao]s?)\s+"
    rf"(?:(?:para|a|às?|aos?)\s+)?(?:(?:profissionais|candidatos?)\s+)?{TEXTO_PCD}\b",
    re.I,
)
TITULO_PCD = re.compile(rf"[\[(]\s*{TEXTO_PCD}\s*[\])]|[-–|]\s*{TEXTO_PCD}\s*$", re.I)
LOCAL_DECLARADO = re.compile(
    r"^[ \t]*(?:Localidade|Local (?:da vaga|de trabalho|de atua[cç][aã]o))[ \t]*:[ \t]*([^\r\n]+)", re.I | re.M,
)
REMOTO_DECLARADO = re.compile(
    r"\b100\s*%\s*(?:remot[oa]|home[ -]office)\b|"
    r"(?:^[ \t]*(?:(?:modalidade(?: anunciada)?|formato|modelo de trabalho)\s*:\s*)?|[-–|][ \t]*)"
    r"(?:remot[oa]|home[ -]office)[ \t]*$",
    re.I | re.M,
)
NAO_REMOTO = re.compile(
    r"\b(?:modalidade|formato|modelo(?: de trabalho)?)\s*:?\s*(?:h[ií]brid[oa]|presencial)\b|"
    r"^[ \t]*(?:h[ií]brid[oa]|presencial)\b", re.I | re.M,
)


def partes_anuncio_catho(texto: str) -> tuple[list[str], str]:
    texto = re.split(r"^[ \t]*(?:Outras vagas similares|Vagas similares|Sobre a empresa)[ \t]*$", texto, 1, re.I | re.M)[0]
    cabecalho = re.split(r"^[ \t]*Sobre a vaga[ \t]*$", texto, 1, re.I | re.M)[0]
    locais = re.findall(r"^[ \t]*\d+[ \t]+vagas?[ \t]*[-–][ \t]*([^\r\n]+)", cabecalho, re.I | re.M)
    return locais, texto


def avaliar_elegibilidade(
    titulos: tuple[str, ...], texto: str, localidades: list[str], modalidade: str, pcd: bool | None,
) -> tuple[str | None, bool]:
    for trecho in (*titulos, texto):
        if pcd is False and any(
            not re.search(r"\bn[aã]o(?:\s+[ée])?\s*$", trecho[max(0, match.start() - 12):match.start()], re.I)
            for match in EXCLUSIVA_PCD.finditer(trecho)
        ):
            return MOTIVO_PCD, False
    if pcd is False and any(TITULO_PCD.search(titulo) for titulo in titulos):
        inclusiva = re.search(r"\b(?:tamb[eé]m|aberta a|inclusiva|n[aã]o exclusiva)\b[^.\n]{0,65}" + TEXTO_PCD, texto, re.I)
        if not inclusiva and not any(re.search(r"\b(?:inclusiva|tamb[eé]m|n[aã]o exclusiva)\b", titulo, re.I) for titulo in titulos):
            return MOTIVO_PCD, False

    locais = [local.strip() for local in LOCAL_DECLARADO.findall(texto)] or localidades
    cidades = {gerar_slug_url(local.replace("/", "-")) for local in locais}
    capitais = {"sao-paulo", "sao-paulo-sp", "sao-paulo-sao-paulo"}
    capital = bool(cidades) and cidades <= capitais
    modelo = gerar_slug_url(modalidade)
    remoto = modelo in {"home-office", "remoto"} or (
        modelo not in {"hibrido", "presencial"} and REMOTO_DECLARADO.search("\n".join((*titulos, texto)))
        and not NAO_REMOTO.search(texto)
    )
    if capital or remoto:
        return None, capital
    ambiguas = {"", "nao-informada", "nao-informado", "brasil", "a-combinar", "sp", "home-office", "remoto"}
    if cidades and not cidades & (capitais | ambiguas) and not any(
        re.search(r"^(?:sao-paulo-|estado-de-sao-paulo$)|\b(?:a-definir|nacional|diversas-cidades)\b", cidade)
        for cidade in cidades
    ):
        return f"{MOTIVO_LOCAL_FORA} ({', '.join(locais)})", False
    return MOTIVO_LOCAL_INCERTO, False


def motivo_descarte_anuncio(motivo: str | None) -> bool:
    return bool(motivo and (motivo == MOTIVO_PCD or motivo.startswith(MOTIVO_LOCAL_FORA)))


def avaliar_anuncio_salvo(portal: str, titulo: str, descricao: str, pcd: bool | None) -> str | None:
    modalidade = ""
    if portal == "infojobs":
        texto = texto_principal_infojobs(descricao)
        local = re.search(r"^Localidade anunciada:[ \t]*([^\r\n]+)", texto, re.M)
        if local and gerar_slug_url(local[1]) != "nao-informada":
            localidades = [parte.strip() for parte in local[1].split(",")]
        else:
            cabecalho = re.split(r"^[ \t]*CANDIDATAR-ME[ \t]*$", texto, 1, re.I | re.M)[0]
            exibida = re.search(r"^[ \t]*([^\r\n]+?\s+[-–]\s+[A-Z]{2})(?:,[^\n]*)?[ \t]*$", cabecalho, re.M)
            localidades = [exibida[1].strip()] if exibida else []
        modelo = re.search(r"^Modalidade anunciada:[ \t]*([^\r\n]+)", texto, re.M)
        if modelo:
            modalidade = modelo[1].strip()
        else:
            exibido = re.search(r"^[ \t]*(Home Office|Remoto|Híbrido|Presencial)[ \t]*$", texto, re.I | re.M)
            if exibido:
                modalidade = exibido[1]
    else:
        localidades, texto = partes_anuncio_catho(descricao)
    return avaliar_elegibilidade((titulo,), texto, localidades, modalidade, pcd)[0]
