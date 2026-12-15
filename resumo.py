import subprocess
from pathlib import Path


RAIZ = Path(__file__).resolve().parent
ARQUIVOS_PUBLICOS = {
    ".dockerignore", ".env.example", ".gitignore", "Dockerfile", "README.md", "build-windows.ps1",
    "docker-compose.yml", "profile/template_cv.html", "requirements.txt", "resumo.py", "run_watchdog.py",
}


def generate_project_context(output_file="projeto_contexto.txt"):
    """Exporta o código versionado que pode ser incluído no resumo do projeto."""
    caminhos = subprocess.check_output(["git", "ls-files", "-z"], cwd=RAIZ).decode("utf-8").split("\0")
    destino = Path(output_file).resolve()
    fontes = []
    for nome in caminhos:
        caminho = RAIZ / nome
        fonte = nome.startswith("src/") and caminho.suffix in {".py", ".html", ".css", ".js"}
        if (nome in ARQUIVOS_PUBLICOS or fonte) and caminho.is_file() and caminho.resolve() == caminho and caminho != destino:
            fontes.append((nome, caminho.read_text(encoding="utf-8")))

    with destino.open("w", encoding="utf-8") as arquivo:
        for nome, conteudo in fontes:
            arquivo.write(f"--- {nome} ---\n{conteudo.rstrip()}\n\n")
    print(f"Resumo gerado em {destino.name}.")


if __name__ == "__main__":
    generate_project_context()
