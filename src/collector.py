import os
import re
import unicodedata
import urllib.parse
from collections.abc import Awaitable, Callable
from typing import List, TypeVar
from playwright.async_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from database import get_connection, id_anuncio, salvar_vaga
from session_manager import criar_contexto_portal, pausa_humana, salvar_estado_portal


TIMEOUT_NAVEGACAO_MS = 15_000
LIMITE_POR_BUSCA_PADRAO = 30
MAX_PASSOS_LISTAGEM = 60
TENTATIVAS_NAVEGACAO_LISTAGEM = 3
ESPERA_NOVOS_LINKS_MS = 2_500
LINKS_INFOJOBS = "a[href*='/vaga-de-']"
LINKS_CATHO = "a[href*='/vagas/']"
CONTROLE_PAGINACAO = re.compile(
    r"^(?:carregar mais(?: vagas)?|ver mais vagas|mostrar mais(?: vagas)?|pr[oó]xima(?: p[aá]gina)?)$",
    re.IGNORECASE,
)
ResultadoLeitura = TypeVar("ResultadoLeitura")


def gerar_slug_url(texto: str) -> str:
    """Converte termos de busca em slugs sem acentos para URLs amigáveis (SEO)."""
    normalizado = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    limpo = re.sub(r"[^\w\s-]", "", normalizado).strip().lower()
    return re.sub(r"[-\s]+", "-", limpo)


async def validar_sessao_ativa(page: Page, portal: str) -> bool:
    """Verifica se os cookies carregados mantiveram o usuário autenticado no portal."""
    url_atual = page.url.lower()
    if any(termo in url_atual for termo in ["signin", "login", "entrar", "account/login"]):
        print(f"[ERRO] Sessão expirada ou inválida para o portal: {portal}. Execute auth_helper.py novamente.")
        return False
    return True


async def navegar_coleta(page: Page, portal: str, url: str) -> bool:
    """Ignora páginas indisponíveis e propaga erros que não sejam de navegação."""
    try:
        resposta = await page.goto(
            url, wait_until="domcontentloaded", timeout=TIMEOUT_NAVEGACAO_MS
        )
    except PlaywrightTimeoutError:
        print(f"[AVISO] [{portal}] Tempo esgotado ao abrir: {url}")
        return False
    except PlaywrightError as erro:
        falha_rede = re.search(r"net::ERR_[A-Z0-9_]+", str(erro))
        if not falha_rede:
            raise
        print(f"[AVISO] [{portal}] {falha_rede.group()} ao abrir: {url}")
        return False

    if resposta is not None and not resposta.ok:
        print(f"[AVISO] [{portal}] HTTP {resposta.status} ao abrir: {url}")
        return False
    return True


async def ler_durante_navegacao(
    page: Page, rotulo: str, operacao: Callable[[], Awaitable[ResultadoLeitura]],
) -> ResultadoLeitura | None:
    for tentativa in range(TENTATIVAS_NAVEGACAO_LISTAGEM):
        try:
            return await operacao()
        except PlaywrightError as erro:
            if not contexto_em_navegacao(erro):
                raise
            if tentativa + 1 == TENTATIVAS_NAVEGACAO_LISTAGEM:
                break
            print(f"[AVISO] [{rotulo}] Listagem mudou durante a leitura. Aguardando a navegação.")
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=ESPERA_NOVOS_LINKS_MS)
            except PlaywrightTimeoutError:
                pass
            await page.wait_for_timeout(300)
    print(f"[AVISO] [{rotulo}] A listagem continuou mudando. Serão processadas as URLs já encontradas.")
    return None


def contexto_em_navegacao(erro: PlaywrightError) -> bool:
    return "execution context was destroyed" in str(erro).lower()


async def carregar_urls_vagas(
    page: Page, portal: str, urls_processadas: set[str], limite: int, rotulo: str
) -> list[str]:
    if portal == "catho":
        dominio, seletor = "catho.com.br", LINKS_CATHO
    else:
        dominio, seletor = "infojobs.com.br", LINKS_INFOJOBS

    base = f"https://www.{dominio}"
    links = page.locator(seletor)
    urls: dict[str, str] = {}
    conhecidas: set[str] = set()
    interrompida = False
    rodadas_sem_novos = 0
    for passo in range(MAX_PASSOS_LISTAGEM + 1):
        hrefs = await ler_durante_navegacao(
            page, rotulo, lambda: links.evaluate_all("(links) => links.map(link => link.getAttribute('href'))"),
        )
        if hrefs is None:
            interrompida = True
            break
        novas_antes = len(urls)
        conhecidas_antes = len(conhecidas)
        for href in hrefs:
            if not href:
                continue
            destino = urllib.parse.urljoin(base, href)
            externo = id_anuncio(portal, destino)
            if not externo:
                continue
            if externo in urls_processadas:
                conhecidas.add(externo)
            else:
                urls.setdefault(externo, f"{base}{urllib.parse.urlsplit(destino).path}")
            if len(urls) == limite:
                break

        novas = len(urls) - novas_antes
        if novas:
            print(f"[INFO] [{rotulo}] Listagem {passo + 1}: +{novas} URLs, {len(urls)} no total.")
        if novas or len(conhecidas) > conhecidas_antes:
            rodadas_sem_novos = 0
        if len(urls) >= limite or passo == MAX_PASSOS_LISTAGEM:
            break

        try:
            if await avancar_listagem(page, portal, seletor, hrefs):
                continue
        except PlaywrightError as erro:
            if not contexto_em_navegacao(erro):
                raise
            print(f"[AVISO] [{rotulo}] A página mudou durante a paginação. Lendo a listagem novamente.")
            await page.wait_for_timeout(300)
            continue

        rodadas_sem_novos += 1
        if rodadas_sem_novos >= 2:
            break

    if urls or conhecidas:
        print(f"[INFO] [{rotulo}] {len(urls)} URLs para abrir | {len(conhecidas)} conhecidas e puladas.")
    elif not interrompida:
        print(f"[AVISO] [{rotulo}] Nenhum link de vaga reconhecido na listagem.")

    return list(urls.values())


async def avancar_listagem(page: Page, portal: str, seletor: str, hrefs: list[str]) -> bool:
    moveu = await page.evaluate(
        """(seletor) => {
            let area = document.querySelector(seletor)?.parentElement;
            while (area && area !== document.body) {
                if (/(auto|scroll)/.test(getComputedStyle(area).overflowY)
                    && area.scrollHeight > area.clientHeight) break;
                area = area.parentElement;
            }
            if (!area || area === document.body) area = document.scrollingElement;
            const topo = area.scrollTop;
            area.scrollBy({top: Math.max(240, area.clientHeight * 0.8), behavior: 'instant'});
            return area.scrollTop > topo;
        }""",
        seletor,
    )
    if moveu:
        await page.wait_for_timeout(300)
        return True

    controles = page.get_by_role("button", name=CONTROLE_PAGINACAO).or_(
        page.get_by_role("link", name=CONTROLE_PAGINACAO)
    ).or_(page.locator("a[rel~='next']"))
    if portal == "catho":
        pagina = urllib.parse.parse_qs(urllib.parse.urlsplit(page.url).query).get("page", ["1"])[0]
        if pagina.isdecimal():
            proxima = int(pagina) + 1
            controles = controles.or_(page.locator(f"a[href*='page={proxima}']").and_(
                page.get_by_role("link", name=str(proxima), exact=True)
            ))
    for controle in await controles.all():
        if await controle.is_visible() and await controle.is_enabled():
            try:
                await controle.click(timeout=ESPERA_NOVOS_LINKS_MS)
            except PlaywrightTimeoutError:
                pass
            break

    try:
        await page.wait_for_function(
            """({seletor, anteriores}) => {
                const vistos = new Set(anteriores);
                return Array.from(document.querySelectorAll(seletor))
                    .some(link => !vistos.has(link.getAttribute('href')));
            }""",
            arg={"seletor": seletor, "anteriores": hrefs},
            timeout=ESPERA_NOVOS_LINKS_MS,
        )
    except PlaywrightTimeoutError:
        return False
    return True


async def ler_localidade_infojobs(page: Page) -> tuple[list[str], str]:
    """Lê a localização e a modalidade do anúncio, apartadas das recomendações."""
    dados = await page.evaluate(
        """() => {
            const anuncios = [...document.querySelectorAll('script[type="application/ld+json"]')]
                .flatMap(script => {
                    try {
                        const json = JSON.parse(script.textContent);
                        return json?.['@graph'] || json || [];
                    } catch {
                        return [];
                    }
                }).filter(item => [item?.['@type']].flat().includes('JobPosting'));
            const enderecos = anuncios.flatMap(item => [item.jobLocation].flat())
                .map(local => local?.address).filter(endereco => endereco?.addressLocality && endereco?.addressRegion);
            const modalidade = [...document.querySelectorAll(
                '.js_applyVacancyHidden.js_visibleWhileKillers .text-medium.small.font-weight-bold'
            )].map(el => el.innerText.trim()).find(texto => /^(home office|remoto|presencial|h[íi]brido)$/i.test(texto));
            return {
                enderecos: enderecos.map(endereco => [endereco.addressLocality, endereco.addressRegion]),
                modalidade: modalidade || (anuncios.some(item => item.jobLocationType === 'TELECOMMUTE') ? 'Home office' : ''),
                titulo: document.title,
            };
        }"""
    )
    localidades = [f"{cidade.strip()} - {uf.strip()}" for cidade, uf in dados["enderecos"]]
    if not localidades:
        titulo = re.sub(r"\s*\|\s*InfoJobs\s*$", "", dados["titulo"], flags=re.IGNORECASE)
        trecho_local = re.split(r"\s+em\s+", titulo, flags=re.IGNORECASE)
        if len(trecho_local) > 1:
            local = re.fullmatch(r"(.+?)\s*,?\s*[-/]\s*([A-Z]{2})", trecho_local[-1])
            if local:
                localidades.append(f"{local[1].strip()} - {local[2]}")
    return localidades, dados["modalidade"]


def texto_principal_infojobs(texto: str) -> str:
    """Separa o anúncio das vagas recomendadas, inclusive em registros antigos."""
    trechos = re.split(
        r"^[ \t]*(?:Outras vagas similares|Vagas similares)[ \t]*\r?$", texto, maxsplit=1, flags=re.I | re.M,
    )
    return trechos[0].strip()


async def ler_texto_anuncio_infojobs(page: Page) -> str:
    corpo = page.locator("main, article, [class*='description']").first
    return texto_principal_infojobs(await corpo.inner_text(timeout=5000)) if await corpo.count() else ""


def ids_ja_salvos(portal: str) -> set[str]:
    with get_connection() as conn:
        return {
            externo for row in conn.execute("SELECT url FROM vagas WHERE portal = ?", (portal,))
            if (externo := id_anuncio(portal, row[0])) is not None
        }


def navegador_fechado(erro: Exception) -> bool:
    return isinstance(erro, PlaywrightError) and "target page, context or browser has been closed" in str(erro).lower()


async def coletar_infojobs(
    page: Page, palavras_chave: List[str], limite_por_url: int = LIMITE_POR_BUSCA_PADRAO, *, filtro: str | None = None,
    busca_concluida=None,
) -> int:
    """Busca vagas no InfoJobs filtrando nativamente por São Paulo - SP e Home Office."""
    novas_vagas = 0

    urls_processadas = ids_ja_salvos("infojobs")
    if not await navegar_coleta(page, "InfoJobs", "https://www.infojobs.com.br/Candidate/Default.aspx"):
        if busca_concluida:
            raise RuntimeError("Não foi possível abrir o InfoJobs.")
        return 0
    await pausa_humana(2.0, 3.5)

    if not await validar_sessao_ativa(page, "infojobs"):
        if busca_concluida:
            raise RuntimeError("Renove a sessão do InfoJobs em Conexões.")
        return 0

    for termo in palavras_chave:
        slug = gerar_slug_url(termo)

        rotas_busca = [
            ("SP Capital", f"https://www.infojobs.com.br/vagas-de-emprego-{slug}-em-sao-paulo,-sp.aspx"),
            ("Home Office", f"https://www.infojobs.com.br/vagas-de-emprego-{slug}-trabalho-home-office.aspx"),
        ]

        for filtro_nome, url_busca in rotas_busca:
            if filtro and gerar_slug_url(filtro_nome) != filtro:
                continue
            print(f"[INFO] [InfoJobs | {filtro_nome}] Buscando: '{termo}'")
            if not await navegar_coleta(page, "InfoJobs", url_busca):
                if busca_concluida:
                    busca_concluida("infojobs", termo, filtro_nome)
                continue
            await pausa_humana(2.5, 4.0)

            urls_vagas = await carregar_urls_vagas(
                page, "infojobs", urls_processadas, limite_por_url, f"InfoJobs | {filtro_nome} | {termo}"
            )

            fora_do_filtro = 0
            for url_vaga in urls_vagas:
                try:
                    if not await navegar_coleta(page, "InfoJobs", url_vaga):
                        continue
                    await pausa_humana(2.0, 3.2)

                    localidades, modalidade = await ler_localidade_infojobs(page)
                    if filtro_nome == "SP Capital":
                        corresponde_ao_filtro = any(gerar_slug_url(local) == "sao-paulo-sp" for local in localidades)
                    else:
                        corresponde_ao_filtro = gerar_slug_url(modalidade) in {"home-office", "remoto"}
                    if not corresponde_ao_filtro:
                        fora_do_filtro += 1
                        continue

                    titulo_el = page.locator("h1, h2").first
                    titulo = (await titulo_el.inner_text()).strip() if await titulo_el.count() > 0 else "Título não identificado"

                    empresa_el = page.locator("[class*='company'], [data-testid*='company'], .h4").first
                    empresa = (await empresa_el.inner_text()).strip() if await empresa_el.count() > 0 else "Confidencial"

                    descricao = await ler_texto_anuncio_infojobs(page)

                    if not descricao:
                        continue
                    metadados = [
                        f"Localidade anunciada: {', '.join(localidades) or 'Não informada'}",
                        f"Modalidade anunciada: {modalidade or 'Não informada'}",
                    ]
                    descricao = "\n".join([*metadados, "", descricao])

                    vaga_nova = salvar_vaga("infojobs", url_vaga, titulo, empresa, descricao)
                    if externo := id_anuncio("infojobs", url_vaga):
                        urls_processadas.add(externo)
                    if vaga_nova:
                        novas_vagas += 1
                        print(f"[SUCESSO] [InfoJobs] Vaga salva: {titulo} | {empresa}")

                except Exception as e:
                    if navegador_fechado(e):
                        raise
                    print(f"[AVISO] [InfoJobs] Falha ao processar vaga {url_vaga}: {e}")

            if fora_do_filtro:
                print(f"[INFO] [InfoJobs | {filtro_nome}] {fora_do_filtro} vagas ignoradas por localidade ou modalidade.")
            if busca_concluida:
                busca_concluida("infojobs", termo, filtro_nome)

    return novas_vagas


async def coletar_catho(
    page: Page, palavras_chave: List[str], limite_por_url: int = LIMITE_POR_BUSCA_PADRAO, *, filtro: str | None = None,
    busca_concluida=None,
) -> int:
    """Busca vagas na Catho filtrando nativamente por São Paulo - SP e Home Office."""
    novas_vagas = 0

    urls_processadas = ids_ja_salvos("catho")
    if not await navegar_coleta(page, "Catho", "https://www.catho.com.br/curriculo/dados-pessoais/"):
        if busca_concluida:
            raise RuntimeError("Não foi possível abrir a área da Catho. Confira a sessão em Conexões.")
        return 0
    await pausa_humana(2.0, 3.5)

    if not await validar_sessao_ativa(page, "catho"):
        if busca_concluida:
            raise RuntimeError("Renove a sessão da Catho em Conexões.")
        return 0

    for termo in palavras_chave:
        slug = gerar_slug_url(termo)

        rotas_busca = [
            ("SP Capital", f"https://www.catho.com.br/vagas/{slug}/sao-paulo-sp/"),
            ("Home Office", f"https://www.catho.com.br/vagas/{slug}/home-office/"),
        ]

        for filtro_nome, url_busca in rotas_busca:
            if filtro and gerar_slug_url(filtro_nome) != filtro:
                continue
            print(f"[INFO] [Catho | {filtro_nome}] Buscando: '{termo}'")
            if not await navegar_coleta(page, "Catho", url_busca):
                if busca_concluida:
                    busca_concluida("catho", termo, filtro_nome)
                continue
            await pausa_humana(2.5, 4.5)

            urls_vagas = await carregar_urls_vagas(
                page, "catho", urls_processadas, limite_por_url, f"Catho | {filtro_nome} | {termo}"
            )

            for url_vaga in urls_vagas:
                try:
                    if not await navegar_coleta(page, "Catho", url_vaga):
                        continue
                    await pausa_humana(2.2, 3.8)

                    titulo_el = page.locator("h1").first
                    titulo = (await titulo_el.inner_text()).strip() if await titulo_el.count() > 0 else "Título não identificado"

                    empresa_el = page.locator("[class*='company'], [data-testid*='company-name']").first
                    empresa_raw = (await empresa_el.inner_text()).strip() if await empresa_el.count() > 0 else "Empresa Confidencial"
                    empresa = empresa_raw.split("\n")[-1].strip()

                    corpo_el = page.locator("main, article, [class*='job-description']").first
                    descricao = (await corpo_el.inner_text()).strip() if await corpo_el.count() > 0 else ""

                    if not descricao:
                        continue

                    vaga_nova = salvar_vaga("catho", url_vaga, titulo, empresa, descricao)
                    if externo := id_anuncio("catho", url_vaga):
                        urls_processadas.add(externo)
                    if vaga_nova:
                        novas_vagas += 1
                        print(f"[SUCESSO] [Catho] Vaga salva: {titulo} | {empresa}")

                except Exception as e:
                    if navegador_fechado(e):
                        raise
                    print(f"[AVISO] [Catho] Falha ao processar vaga {url_vaga}: {e}")
            if busca_concluida:
                busca_concluida("catho", termo, filtro_nome)

    return novas_vagas


async def executar_coleta(
    palavras_chave: List[str], *, portal_alvo: str | None = None, filtro: str | None = None,
    progresso=None,
) -> None:
    """Orquestra a coleta nos portais configurados e renova os cookies de sessão."""
    try:
        limite = int(os.getenv("COLETA_LIMITE_POR_BUSCA", str(LIMITE_POR_BUSCA_PADRAO)))
        if limite < 1:
            raise ValueError
    except ValueError:
        print(f"[AVISO] COLETA_LIMITE_POR_BUSCA inválido. Usando {LIMITE_POR_BUSCA_PADRAO}.")
        limite = LIMITE_POR_BUSCA_PADRAO

    concluidas = set()
    total_buscas = len(set(palavras_chave)) * (1 if portal_alvo else 2) * (1 if filtro else 2)

    def concluir_busca(portal, termo, filtro_nome):
        concluidas.add((portal, termo, filtro_nome))
        progresso(len(concluidas), total_buscas)

    if progresso:
        progresso(0, total_buscas)
    totais = {"infojobs": 0, "catho": 0}
    async with async_playwright() as p:
        for portal, coletar in (("infojobs", coletar_infojobs), ("catho", coletar_catho)):
            if portal_alvo and portal != portal_alvo:
                continue
            for tentativa in range(2):
                contexto = await criar_contexto_portal(p, portal)
                try:
                    pagina = await contexto.new_page()
                    totais[portal] = await coletar(
                        pagina, palavras_chave, limite_por_url=limite, filtro=filtro,
                        busca_concluida=concluir_busca if progresso else None,
                    )
                    await salvar_estado_portal(contexto, portal)
                    break
                except PlaywrightTimeoutError as erro:
                    if progresso:
                        raise RuntimeError(f"Tempo esgotado na coleta do {portal}.") from erro
                    print(f"[AVISO] [{portal}] Coleta interrompida por tempo esgotado: {erro}")
                    break
                except PlaywrightError as erro:
                    if not navegador_fechado(erro) or tentativa:
                        raise
                    print(f"[AVISO] [{portal}] O navegador fechou. Retomando as buscas com as vagas já salvas preservadas.")
                finally:
                    await contexto.browser.close()

    print(f"\n[RESUMO COLETA] InfoJobs: +{totais['infojobs']} vagas | Catho: +{totais['catho']} vagas.")
