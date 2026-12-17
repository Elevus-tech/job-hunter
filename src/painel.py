import asyncio
import json
import re
import secrets
from datetime import datetime
from urllib.parse import urlsplit

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, session, url_for
from playwright.async_api import Error as PlaywrightError, async_playwright

from auth_helper import PORTAIS as LINKS_LOGIN, verificar_autenticacao
from configuracao import chave_gemini, palavras_chave, salvar_chave, salvar_palavras
from curriculo import (CAMPOS_PESSOAIS, LIMITE_PDF, Curriculo, Experiencia,
                       curriculo_editavel, importar_pdf, perfil_existente, salvar_curriculo)
from curriculos_gerados import listar_curriculos, localizar_curriculo
from database import get_connection, init_db, registrar_motivo
from execucao import ETAPAS, ExecucaoOcupada, iniciar_execucao, progresso_atual
from gemini import listar_modelos_gemini, modelo_gemini, salvar_modelo_gemini, testar_modelo_gemini
from login_painel import comandar_login, iniciar_login, portal_login_ativo, status_login
from ollama_local import MODELOS, modelo_ollama, preparar_modelo, salvar_modelo_ollama, status_ollama
from ollama_portatil import suporta_portatil
from revisao import PREVIEW_DIR, assinatura_previa, ler_previa
from session_manager import AUTH_DIR, criar_contexto_portal


PORTAIS = {"catho": "Catho", "infojobs": "InfoJobs"}
SECOES = {
    "coletadas": ("Vagas coletadas", ("coletada", "aprovada", "revisao_pendente", "descartada", "recusada", "candidatada", "ja_inscrita")),
    "revisao": ("Em revisão", ("revisao_pendente",)),
    "recusadas": ("Vagas recusadas", ("descartada", "recusada")),
    "conexoes": ("Conexões", ()),
    "busca": ("Busca", ()),
    "preferencias": ("Configurações", ()),
    "curriculo": ("Currículo", ()),
    "curriculos-gerados": ("Currículos gerados", ()),
}
STATUS = {
    "coletada": "Na triagem", "aprovada": "Aprovada", "revisao_pendente": "Em revisão",
    "descartada": "Descartada na triagem", "recusada": "Recusada", "candidatada": "Enviada", "ja_inscrita": "Já inscrita",
}
MOTIVOS_HISTORICOS = {
    "anuncio_em_revisao": "O anúncio precisa de conferência",
    "botao_nao_encontrado": "Botão de candidatura não localizado",
    "clique_inicial_incerto": "Envio sem confirmação do portal",
    "clique_final_incerto": "Envio do formulário sem confirmação do portal",
    "interno": "Formulário para revisão",
    "externo": "Formulário externo para revisão",
}
FROM_VAGAS = " FROM vagas v LEFT JOIN revisoes_vagas r ON r.vaga_id = v.id"
SELECT_VAGAS = "SELECT v.*, r.motivo AS motivo_revisao, r.respostas" + FROM_VAGAS
ROTULOS_MOTIVO = {
    "localidade": "Localidade", "pcd": "Vaga exclusiva PcD", "formulario": "Formulário",
    "formulario-externo": "Formulário externo", "anuncio": "Regra do anúncio",
    "botao": "Botão indisponível", "envio": "Envio incerto", "senioridade": "Senioridade",
    "tecnologia": "Tecnologia fora do perfil", "manual": "Recusa manual", "outro": "Outros motivos",
}
MOTIVOS_POR_SECAO = {
    "revisao": ("localidade", "pcd", "formulario", "formulario-externo", "anuncio", "botao", "envio", "outro"),
    "recusadas": ("localidade", "pcd", "senioridade", "tecnologia", "manual", "outro"),
}
POR_PAGINA = 12

app = Flask(__name__)
app.config.update(
    SECRET_KEY=secrets.token_bytes(32), TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
    SESSION_COOKIE_SAMESITE="Strict", MAX_CONTENT_LENGTH=128 * 1024,
)


@app.context_processor
def contexto_templates():
    return {"portais": PORTAIS, "secoes": SECOES, "status_rotulos": STATUS,
            "csrf_token": session.setdefault("csrf", secrets.token_urlsafe(24))}


@app.before_request
def verificar_formulario():
    if request.method == "POST":
        if request.endpoint == "importar_curriculo":
            request.max_content_length = LIMITE_PDF + 256 * 1024
        esperado = session.get("csrf")
        recebido = request.form.get("csrf_token", "")
        if not esperado or not secrets.compare_digest(esperado.encode(), recebido.encode()):
            abort(403)


def categoria_motivo(status, fluxo, motivo, justificativa):
    if status in {"revisao_pendente", "recusada"}:
        motivo = (motivo or "").lower()
        if motivo.startswith("localidade"):
            return "localidade"
        if "exclusiva para pcd" in motivo:
            return "pcd"
    if status == "revisao_pendente":
        return {
            "anuncio_em_revisao": "anuncio", "botao_nao_encontrado": "botao",
            "clique_inicial_incerto": "envio", "clique_final_incerto": "envio", "interno": "formulario", "externo": "formulario-externo",
        }.get(fluxo, "outro")
    if status == "recusada":
        return "manual"
    if status == "descartada":
        justificativa = (justificativa or "").lower()
        for termos, categoria in (
            ("exclusiva para pcd|exclusiva para pessoas com deficiência", "pcd"),
            ("município distante|presencial fora|localidade fora", "localidade"),
            ("cargo de nível|senioridade|fora do alvo", "senioridade"),
            ("stack principal|tecnologia fora", "tecnologia"),
        ):
            if re.search(termos, justificativa):
                return categoria
        return "outro"
    return None


def selo_vaga(vaga):
    categoria = categoria_motivo(vaga["status"], vaga["tipo_candidatura"], vaga["motivo_revisao"], vaga["justificativa_llm"])
    if categoria and categoria != "outro":
        return ROTULOS_MOTIVO[categoria]
    return STATUS.get(vaga["status"], vaga["status"])


@app.get("/")
@app.get("/<secao>")
def painel(secao="coletadas"):
    if secao not in SECOES:
        abort(404)
    filtro_portal = request.args.get("portal", "")
    motivos = MOTIVOS_POR_SECAO.get(secao, ())
    filtro_motivo = request.args.get("motivo", "")
    if filtro_motivo not in motivos:
        filtro_motivo = ""
    busca = request.args.get("q", "").strip()[:150]
    pagina = max(1, request.args.get("p", 1, type=int))
    with get_connection() as conn:
        contagens = dict(conn.execute("SELECT status, COUNT(*) FROM vagas GROUP BY status"))
        totais = {nome: sum(contagens.get(status, 0) for status in estados) for nome, (_, estados) in SECOES.items()}
        totais["enviadas"] = contagens.get("candidatada", 0) + contagens.get("ja_inscrita", 0)
        vagas, total = [], 0
        vagas_curriculos = conn.execute("SELECT id, titulo, empresa, portal FROM vagas").fetchall() if secao == "curriculos-gerados" else ()
        estados = SECOES[secao][1]
        if estados:
            where = " WHERE v.status IN (" + ",".join("?" for _ in estados) + ")"
            params = list(estados)
            if filtro_portal in PORTAIS:
                where += " AND v.portal = ?"
                params.append(filtro_portal)
            if busca:
                where += " AND (instr(lower(v.titulo), lower(?)) OR instr(lower(v.empresa), lower(?)) OR CAST(v.id AS TEXT) = ?)"
                params.extend((busca, busca, busca.lstrip("#")))
            if filtro_motivo:
                conn.create_function("categoria_motivo", 4, categoria_motivo, deterministic=True)
                where += " AND categoria_motivo(v.status, v.tipo_candidatura, r.motivo, v.justificativa_llm) = ?"
                params.append(filtro_motivo)
            total = conn.execute("SELECT COUNT(*)" + FROM_VAGAS + where, params).fetchone()[0]
            pagina = min(pagina, max(1, (total + POR_PAGINA - 1) // POR_PAGINA))
            vagas = conn.execute(
                SELECT_VAGAS + where + " ORDER BY v.atualizado_em DESC, v.id DESC LIMIT ? OFFSET ?",
                (*params, POR_PAGINA, (pagina - 1) * POR_PAGINA),
            ).fetchall()
    sessoes = {portal: (AUTH_DIR / f"{portal}.json").is_file() for portal in PORTAIS}
    if secao == "curriculo":
        return renderizar_curriculo(curriculo_editavel(perfil_existente()))
    if secao == "curriculos-gerados":
        arquivos = listar_curriculos(vagas_curriculos, busca)
        total = len(arquivos)
        paginas = max(1, (total + POR_PAGINA - 1) // POR_PAGINA)
        pagina = min(pagina, paginas)
        return render_template("painel.html", secao=secao, titulo=SECOES[secao][0], totais=totais,
                               curriculos=arquivos[(pagina - 1) * POR_PAGINA:pagina * POR_PAGINA], busca=busca,
                               pagina=pagina, paginas=paginas, total=total)
    if secao in {"busca", "preferencias"}:
        return render_template("painel.html", secao=secao, titulo=SECOES[secao][0], totais=totais,
                               palavras=palavras_chave(), gemini_conectado=bool(chave_gemini()), etapas=ETAPAS,
                               modelo_ollama=modelo_ollama(), modelos_ollama=MODELOS, ollama_portatil=suporta_portatil(),
                               modelo_gemini=modelo_gemini())
    return render_template("painel.html", secao=secao, titulo=SECOES[secao][0], totais=totais, vagas=vagas,
                           selo_vaga=selo_vaga, total=total, pagina=pagina, por_pagina=POR_PAGINA, busca=busca,
                           filtro_portal=filtro_portal, filtro_motivo=filtro_motivo, motivos=motivos,
                           rotulos_motivo=ROTULOS_MOTIVO, sessoes=sessoes, links_login=LINKS_LOGIN)


@app.get("/curriculos-gerados/<nome>")
def visualizar_curriculo(nome):
    caminho = localizar_curriculo(nome)
    if caminho is None:
        abort(404)
    resposta = send_file(caminho, mimetype="application/pdf", as_attachment=request.args.get("baixar") == "1",
                         download_name=caminho.name, etag=False)
    resposta.headers["Cache-Control"] = "private, no-store"
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    return resposta


@app.post("/preferencias/<opcao>")
def alterar_preferencias(opcao):
    try:
        if opcao == "palavras":
            salvar_palavras(request.form.get("palavras", ""))
            flash("Palavras-chave salvas.")
        elif opcao == "ollama":
            salvar_modelo_ollama(request.form.get("modelo", ""))
            flash("Modelo Ollama salvo.")
        elif opcao == "preparar-ollama":
            if not preparar_modelo(request.form.get("modelo", "")):
                flash("Já há um modelo sendo preparado.", "erro")
        elif opcao == "gemini":
            chave = request.form.get("chave", "").strip()
            listar_modelos_gemini(chave or chave_gemini())
            if chave:
                salvar_chave(chave)
            flash("Conexão com o Gemini verificada.")
        elif opcao == "modelo-gemini":
            modelo = request.form.get("modelo", "").strip()
            chave = chave_gemini()
            testar_modelo_gemini(chave, modelo)
            if chave != chave_gemini():
                raise ValueError("A chave do Gemini mudou durante o teste. Teste novamente.")
            salvar_modelo_gemini(modelo)
            flash(f"{modelo} respondeu ao teste e foi definido como modelo Gemini.")
        elif opcao == "desconectar":
            salvar_chave("")
            flash("Gemini desconectado.")
        else:
            abort(404)
    except (RuntimeError, ValueError) as erro:
        flash(str(erro), "erro")
    return redirect(url_for("painel", secao="preferencias"), code=303)


@app.get("/preferencias/gemini/modelos")
def catalogo_gemini():
    chave = chave_gemini()
    try:
        resposta = jsonify(modelos=listar_modelos_gemini(chave))
    except (RuntimeError, ValueError) as erro:
        resposta = jsonify(erro=str(erro))
        resposta.status_code = 502 if chave else 409
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@app.get("/preferencias/ollama/status")
def progresso_ollama():
    resposta = jsonify(status_ollama())
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


def renderizar_curriculo(curriculo, *, importado=False):
    with get_connection() as conn:
        sessoes = conn.execute("SELECT COUNT(*) FROM vagas WHERE status='revisao_pendente'").fetchone()[0]
    return render_template("painel.html", secao="curriculo", titulo="Currículo", totais={"revisao": sessoes},
                           curriculo=curriculo, gemini_conectado=bool(chave_gemini()), importado=importado)


@app.post("/curriculo/salvar")
def atualizar_curriculo():
    campos = {campo: request.form.get(campo, "").strip() for campo in (*CAMPOS_PESSOAIS, "resumo")}
    competencias = [s.strip() for s in request.form.get("competencias", "").splitlines() if s.strip()]
    campos_experiencia = [request.form.getlist(campo) for campo in ("empresa", "cargo", "periodo", "destaques")]
    if len({len(valores) for valores in campos_experiencia}) != 1:
        abort(400)
    experiencias = []
    for empresa, cargo, periodo, destaques in zip(*campos_experiencia, strict=True):
        if any(p.strip() for p in (empresa, cargo, periodo, destaques)):
            experiencias.append(Experiencia(empresa=empresa.strip(), cargo=cargo.strip(), periodo=periodo.strip(),
                                            destaques=[s.strip() for s in destaques.splitlines() if s.strip()]))
    curriculo = Curriculo(**campos, competencias=competencias, experiencias=experiencias)
    try:
        salvar_curriculo(curriculo)
    except ValueError as erro:
        flash(str(erro), "erro")
        return renderizar_curriculo(curriculo), 400
    flash("Currículo salvo.")
    return redirect(url_for("painel", secao="curriculo"), code=303)


@app.post("/curriculo/importar")
def importar_curriculo():
    arquivo = request.files.get("pdf")
    try:
        if not arquivo or not request.form.get("consentimento"):
            raise ValueError("Selecione o PDF e confirme o envio dele ao Gemini.")
        curriculo = importar_pdf(chave_gemini(), arquivo.stream.read(LIMITE_PDF + 1))
    except (RuntimeError, ValueError) as erro:
        flash(str(erro), "erro")
        return redirect(url_for("painel", secao="curriculo"), code=303)
    return renderizar_curriculo(curriculo, importado=True)


@app.post("/busca/iniciar")
def iniciar_busca():
    selecionadas = set(request.form.getlist("etapa"))
    etapas = [etapa for etapa in ETAPAS if etapa in selecionadas]
    enviar = "aplicar" in etapas and request.form.get("enviar") == "sim"
    provedor = request.form.get("provedor", "ollama")
    if provedor not in {"ollama", "gemini"}:
        abort(400)
    if not etapas:
        flash("Escolha ao menos uma etapa.", "erro")
    elif (enviar or "triar" in etapas) and not perfil_existente().get("dados_pessoais", {}).get("nome"):
        flash("Salve seu currículo antes de triar vagas ou enviar candidaturas.", "erro")
    elif provedor == "gemini" and (enviar or "triar" in etapas) and not chave_gemini():
        flash("Conecte o Gemini em Configurações antes de iniciar.", "erro")
    else:
        try:
            if not iniciar_execucao(
                etapas, enviar=enviar, formularios=request.form.get("formularios") == "sim", provedor=provedor,
                todas="aplicar" in etapas and request.form.get("todas") == "sim",
            ):
                flash("Já existe uma busca em andamento.", "erro")
            else:
                flash("Busca iniciada. Acompanhe as etapas em Progresso.")
        except ExecucaoOcupada:
            portal = portal_login_ativo()
            if portal:
                flash(f"O login do {PORTAIS[portal]} está em andamento. Conclua ou cancele o login em Conexões e inicie a busca novamente.", "erro")
                return redirect(url_for("acompanhar_login", portal=portal), code=303)
            flash("O Job Hunter já está ocupado. Aguarde a execução no painel ou terminal antes de iniciar outra busca.", "erro")
        except (OSError, RuntimeError):
            app.logger.exception("Falha ao iniciar a busca")
            flash("Não foi possível iniciar a busca. Confira o acesso à pasta de dados e os logs do painel.", "erro")
    return redirect(url_for("painel", secao="busca"), code=303)


@app.get("/busca/progresso")
def buscar_progresso():
    return jsonify(progresso_atual())


@app.get("/saude")
def saude():
    with get_connection() as conn:
        conn.execute("SELECT 1 FROM vagas LIMIT 1").fetchone()
    return jsonify(status="ok")


@app.get("/vaga/<int:vaga_id>")
def detalhes(vaga_id):
    with get_connection() as conn:
        vaga = conn.execute(SELECT_VAGAS + " WHERE v.id = ?", (vaga_id,)).fetchone()
    if not vaga:
        abort(404)
    url = urlsplit(vaga["url"])
    link_portal = vaga["url"] if url.scheme == "https" and url.hostname in {
        f"{vaga['portal']}.com.br", f"www.{vaga['portal']}.com.br",
    } and vaga["portal"] in PORTAIS else None
    motivo = vaga["motivo_revisao"]
    if vaga["status"] == "revisao_pendente" and not motivo:
        motivo = MOTIVOS_HISTORICOS.get(vaga["tipo_candidatura"], "Motivo específico indisponível no registro histórico.")
    perguntas = ler_previa(vaga_id, PREVIEW_DIR)
    salvas = json.loads(vaga["respostas"] or "{}")
    for campo in perguntas:
        chave = campo["chave"]
        campo["resposta_salva"] = chave in salvas
        campo["valores"] = salvas.get(chave, [])
        if not campo["resposta_salva"] and not campo["preenchido"] and campo["sugestao"] and not campo["motivo"]:
            campo["valores"] = campo["sugestao"].split(" | ") if campo["opcoes"] else [campo["sugestao"]]
    return render_template("vaga.html", vaga=vaga, selo=selo_vaga(vaga), motivo=motivo, perguntas=perguntas,
                           assinatura=assinatura_previa(perguntas), link_portal=link_portal,
                           tem_captura=(PREVIEW_DIR / f"preview_vaga_{vaga_id}.png").is_file())


@app.get("/vaga/<int:vaga_id>/captura")
def captura(vaga_id):
    return send_from_directory(PREVIEW_DIR, f"preview_vaga_{vaga_id}.png", max_age=0)


@app.post("/vaga/<int:vaga_id>/decisao")
def decidir(vaga_id):
    acao = request.form.get("acao")
    if acao not in {"aprovar", "recusar", "editar"}:
        abort(400)
    secao = request.form.get("secao", "revisao")
    if secao not in SECOES:
        abort(400)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        vaga = conn.execute("SELECT status FROM vagas WHERE id = ?", (vaga_id,)).fetchone()
        if not vaga:
            abort(404)
        if vaga["status"] not in {"revisao_pendente", "descartada", "recusada"}:
            abort(409, "A vaga mudou de status. Atualize a lista.")
        if acao == "editar":
            perguntas = ler_previa(vaga_id, PREVIEW_DIR)
            if not perguntas:
                abort(409, "A prévia do formulário não está disponível.")
            if request.form.get("assinatura") != assinatura_previa(perguntas):
                abort(409, "O formulário mudou. Abra a revisão novamente.")
            respostas = {}
            for indice, campo in enumerate(perguntas):
                if not campo["editavel"]:
                    continue
                valores = list(dict.fromkeys(v.strip() for v in request.form.getlist(f"resposta_{indice}") if v.strip()))
                if campo["tipo"] != "checkbox" and len(valores) > 1:
                    abort(400, "Selecione uma única resposta.")
                if any(len(valor) > 4000 or (campo["opcoes"] and valor not in campo["opcoes"]) for valor in valores):
                    abort(400, "Uma resposta não corresponde às opções disponíveis.")
                respostas[campo["chave"]] = valores
            conn.execute(
                """INSERT INTO revisoes_vagas(vaga_id,respostas) VALUES(?,?)
                   ON CONFLICT(vaga_id) DO UPDATE SET respostas=excluded.respostas, autorizadas=0""",
                (vaga_id, json.dumps(respostas, ensure_ascii=False)),
            )
            flash("Respostas salvas. Aprove a vaga para recolocá-la na fila.")
        else:
            status = "aprovada" if acao == "aprovar" else "recusada"
            conn.execute("UPDATE vagas SET status=?, atualizado_em=CURRENT_TIMESTAMP WHERE id=?", (status, vaga_id))
            if acao == "aprovar":
                conn.execute("UPDATE revisoes_vagas SET autorizadas=1 WHERE vaga_id=?", (vaga_id,))
            else:
                registrar_motivo(conn, vaga_id, "Recusa manual no painel.")
            flash("Vaga aprovada e adicionada à fila." if acao == "aprovar" else "Vaga recusada.")
    if acao == "editar":
        return redirect(url_for("painel", secao=secao, vaga=vaga_id), code=303)
    return redirect(url_for("painel", secao=secao), code=303)


async def verificar_sessao(portal):
    if not (AUTH_DIR / f"{portal}.json").is_file():
        return "sem_sessao", "Faça login pelo assistente para salvar a sessão."
    try:
        async with async_playwright() as playwright:
            contexto = await criar_contexto_portal(playwright, portal, headless=True)
            try:
                return await verificar_autenticacao(contexto, portal)
            finally:
                await contexto.browser.close()
    except (PlaywrightError, OSError, ValueError):
        return "indisponivel", "Não foi possível verificar a sessão no navegador."


@app.post("/conexoes/<portal>/verificar")
def testar_conexao(portal):
    if portal not in PORTAIS:
        abort(404)
    estado, mensagem = asyncio.run(verificar_sessao(portal))
    return jsonify(estado=estado, mensagem=mensagem, horario=datetime.now().strftime("%H:%M"))


@app.get("/conexoes/<portal>/login")
def acompanhar_login(portal):
    if portal not in PORTAIS:
        abort(404)
    return render_template("painel.html", secao="conexoes", titulo=f"Entrar no {PORTAIS[portal]}",
                           totais={"revisao": 0}, portal_login=portal, links_login=LINKS_LOGIN)


@app.post("/conexoes/<portal>/login")
def acao_login(portal):
    comando = request.form.get("comando")
    if portal not in PORTAIS or comando not in {"iniciar", "salvar", "cancelar"}:
        abort(404)
    dono = session["csrf"]
    if comando == "iniciar":
        if not iniciar_login(portal, dono) and status_login(portal, dono)["estado"] == "inativo":
            flash("Já há um login em andamento em outro portal ou navegador.", "erro")
    else:
        comandar_login(portal, dono, comando)
    return redirect(url_for("acompanhar_login", portal=portal), code=303)


@app.get("/conexoes/<portal>/login/status")
def andamento_login(portal):
    if portal not in PORTAIS:
        abort(404)
    resposta = jsonify(status_login(portal, session.get("csrf")))
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


def criar_app():
    init_db()
    return app


if __name__ == "__main__":
    criar_app().run(host="127.0.0.1", port=5000)
