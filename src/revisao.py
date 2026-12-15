import hashlib
import json
import re
from pathlib import Path

from database import BASE_DIR


PREVIEW_DIR = BASE_DIR / "output" / "previews"
TIPOS_PREVIA = {
    "Escolha única": "radio", "Caixa de seleção": "checkbox", "Lista de opções": "select",
}
PERGUNTA_SENSIVEL = re.compile(
    r"\b(?:credenciais?|senhas?|cpf|rg|dados banc[aá]rios|cart[aã]o de cr[eé]dito)\b|"
    r"\b(?:aceit\w*|concord\w*)\b.*\b(?:termos|pol[ií]tica de privacidade)\b",
    re.I,
)


def chave_pergunta(pergunta, tipo, opcoes):
    return json.dumps([pergunta.strip(), tipo, sorted(opcoes)], ensure_ascii=False)


def assinatura_previa(perguntas):
    dados = json.dumps([(campo["chave"], campo["editavel"]) for campo in perguntas], ensure_ascii=False)
    return hashlib.sha256(dados.encode("utf-8")).hexdigest()


def ler_previa(vaga_id: int, pasta: Path = PREVIEW_DIR) -> list[dict]:
    arquivo = pasta / f"preview_vaga_{vaga_id}_respostas.txt"
    try:
        texto = arquivo.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []

    perguntas = []
    for bloco in re.split(r"\n\s*\n", texto.strip()):
        linhas_bloco = bloco.splitlines()
        if len(linhas_bloco) < 2:
            continue
        pergunta, *linhas = linhas_bloco
        if not pergunta or pergunta == "Sugestões de respostas para revisão":
            continue
        campo = {"pergunta": pergunta, "tipo": "texto", "opcoes": [], "sugestao": "", "motivo": "", "preenchido": ""}
        for linha in linhas:
            rotulo, separador, valor = linha.partition(": ")
            if rotulo in TIPOS_PREVIA and separador:
                campo.update(tipo=TIPOS_PREVIA[rotulo], opcoes=valor.split(" | "))
            elif rotulo == "Anexo" and separador:
                campo["tipo"] = "arquivo"
            elif rotulo == "Sugestão" and separador:
                campo["sugestao"] = valor
            elif rotulo == "Continuação" and separador:
                campo["sugestao"] += "\n" + valor
            elif rotulo == "Revisar" and separador:
                campo["motivo"] = valor
            elif rotulo == "Preenchido no portal" and separador:
                campo["preenchido"] = valor
            elif linha.startswith(("Já preenchida", "Sem resposta", "Sugestão incompatível")):
                campo["motivo"] = linha
            elif not campo["sugestao"]:
                campo["sugestao"] = linha
            else:
                campo["sugestao"] += "\n" + linha
        campo["chave"] = chave_pergunta(pergunta, campo["tipo"], campo["opcoes"])
        campo["editavel"] = (
            pergunta != "Enunciado não identificado" and not campo["preenchido"]
            and campo["tipo"] != "arquivo" and campo["sugestao"] != "CV_PDF"
            and not PERGUNTA_SENSIVEL.search(pergunta)
        )
        perguntas.append(campo)

    for campo in perguntas:
        if sum(outro["chave"] == campo["chave"] for outro in perguntas) > 1:
            campo["editavel"] = False
    return perguntas
