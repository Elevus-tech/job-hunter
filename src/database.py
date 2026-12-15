import os
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

BASE_DIR = Path(os.getenv("JOB_HUNTER_HOME") or Path(__file__).resolve().parent.parent).resolve()
DB_PATH = BASE_DIR / "data" / "jobs.db"
ESPERA_TRAVA = 10
CAMINHOS_ANUNCIO = {
    "catho": re.compile(r"/vagas/[^/]+/([0-9]+)/?$"),
    "infojobs": re.compile(r"/vaga-de-[^/]+__([0-9]+)\.aspx/?$", re.I),
}


def id_anuncio(portal: str, url: str) -> str | None:
    caminho = CAMINHOS_ANUNCIO.get(portal)
    if caminho is None:
        return None
    try:
        destino = urlsplit(url)
    except ValueError:
        return None
    if destino.hostname not in {f"{portal}.com.br", f"www.{portal}.com.br"}:
        return None
    id_no_portal = caminho.fullmatch(destino.path)
    return id_no_portal[1] if id_no_portal else None


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Serializa o acesso ao SQLite compartilhado entre Windows e Docker."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # O bind mount do Docker Desktop não compartilha os bloqueios nativos do SQLite.
    trava = DB_PATH.with_suffix(".lock")
    limite = time.monotonic() + ESPERA_TRAVA
    while True:
        try:
            trava.mkdir()
            break
        except FileExistsError:
            if time.monotonic() >= limite:
                raise TimeoutError(f"Banco ocupado. A trava {trava} ainda está presente.") from None
            time.sleep(0.05)

    try:
        with closing(sqlite3.connect(DB_PATH)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn
    finally:
        trava.rmdir()


def init_db() -> None:
    """Inicializa as tabelas necessárias para controle de vagas e cache de respostas."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS vagas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                portal TEXT NOT NULL,
                url TEXT UNIQUE NOT NULL,
                titulo TEXT NOT NULL,
                empresa TEXT,
                descricao TEXT,
                tipo_candidatura TEXT DEFAULT 'desconhecido',
                score_aderencia INTEGER,
                justificativa_llm TEXT,
                caminho_curriculo_pdf TEXT,
                status TEXT DEFAULT 'coletada',
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS respostas_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pergunta_normalizada TEXT UNIQUE NOT NULL,
                resposta TEXT NOT NULL,
                origem TEXT DEFAULT 'manual_ou_llm',
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS revisoes_vagas (
                vaga_id INTEGER PRIMARY KEY REFERENCES vagas(id),
                motivo TEXT,
                respostas TEXT NOT NULL DEFAULT '{}',
                autorizadas INTEGER NOT NULL DEFAULT 0
            );
            """
        )


def salvar_vaga(portal: str, url: str, titulo: str, empresa: str, descricao: str) -> bool:
    """Insere uma nova vaga caso a URL ainda não exista no banco."""
    with get_connection() as conn:
        externo = id_anuncio(portal, url)
        if externo:
            candidatas = conn.execute("SELECT url FROM vagas WHERE portal = ? AND url LIKE ?", (portal, f"%{externo}%"))
            if any(id_anuncio(portal, row[0]) == externo for row in candidatas):
                return False
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO vagas (portal, url, titulo, empresa, descricao)
            VALUES (?, ?, ?, ?, ?)
            """,
            (portal, url, titulo, empresa, descricao),
        )
        return cursor.rowcount > 0


def buscar_resposta_cache(pergunta: str) -> Optional[str]:
    """Consulta se já existe uma resposta aprovada para perguntas recorrentes."""
    chave = pergunta.strip().lower()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT resposta FROM respostas_cache WHERE pergunta_normalizada = ?",
            (chave,),
        ).fetchone()
        return row["resposta"] if row else None


def registrar_motivo(conn: sqlite3.Connection, vaga_id: int, motivo: str) -> None:
    conn.execute(
        """INSERT INTO revisoes_vagas(vaga_id,motivo) VALUES(?,?)
           ON CONFLICT(vaga_id) DO UPDATE SET motivo=excluded.motivo, autorizadas=0""",
        (vaga_id, motivo),
    )
