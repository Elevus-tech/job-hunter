import subprocess
import sys
import time
from datetime import datetime
import psutil

LIMITE_RAM_GB = 6.0
LIMITE_RAM_BYTES = LIMITE_RAM_GB * (1024 ** 3)
INTERVALO_CHECAGEM_SEG = 3
MAX_FALHAS_CONSECUTIVAS = 5


def calcular_ram_arvore_processos(pid: int) -> int:
    """Soma o consumo de memória física (RSS) do processo principal e de todos os subprocessos (Chromium)."""
    try:
        pai = psutil.Process(pid)
        total_bytes = pai.memory_info().rss
        for filho in pai.children(recursive=True):
            try:
                total_bytes += filho.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return total_bytes
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return 0


def encerrar_arvore_processos(pid: int) -> None:
    """Encerra forçadamente o processo principal e todos os processos filhos órfãos para liberar RAM."""
    try:
        pai = psutil.Process(pid)
        filhos = pai.children(recursive=True)
        for filho in filhos:
            try:
                filho.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        pai.kill()
        psutil.wait_procs([pai, *filhos], timeout=5)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass


def executar_com_watchdog() -> None:
    """Orquestra a execução contínua do pipeline reiniciando-o caso ultrapasse o limite de memória."""
    argumentos_cli = sys.argv[1:]
    comando = [sys.executable, "src/main.py", *argumentos_cli]
    falhas_consecutivas = 0

    print(f"[WATCHDOG] Iniciando supervisor (Limite de RAM: {LIMITE_RAM_GB:.1f} GB)...")

    while True:
        agora = datetime.now().strftime("%H:%M:%S")
        print(f"\n[WATCHDOG | {agora}] Executando: {' '.join(comando)}")
        processo = subprocess.Popen(comando)

        reiniciado_por_ram = False

        while processo.poll() is None:
            ram_atual_bytes = calcular_ram_arvore_processos(processo.pid)
            ram_atual_gb = ram_atual_bytes / (1024 ** 3)

            if ram_atual_bytes >= LIMITE_RAM_BYTES:
                print(
                    f"\n[WATCHDOG | ALERTA RAM] Consumo atingiu {ram_atual_gb:.2f} GB "
                    f"(Limite: {LIMITE_RAM_GB:.1f} GB). Encerrando processos para limpeza de memória..."
                )
                encerrar_arvore_processos(processo.pid)
                reiniciado_por_ram = True
                print("[WATCHDOG] Memória liberada. Aguardando 5 segundos antes de retomar...")
                time.sleep(5)
                break

            time.sleep(INTERVALO_CHECAGEM_SEG)

        if reiniciado_por_ram:
            falhas_consecutivas = 0
            continue

        codigo_saida = processo.returncode
        if codigo_saida == 0:
            print("\n[WATCHDOG] Pipeline finalizado com sucesso (código 0). Encerrando supervisor.")
            break

        falhas_consecutivas += 1
        print(f"\n[WATCHDOG | ERRO] Processo encerrado inesperadamente (código {codigo_saida}).")
        if falhas_consecutivas >= MAX_FALHAS_CONSECUTIVAS:
            print("[WATCHDOG | ABORTADO] Limite de falhas consecutivas atingido. Verifique os logs.")
            sys.exit(1)

        print("[WATCHDOG] Reiniciando em 10 segundos...")
        time.sleep(10)


if __name__ == "__main__":
    executar_com_watchdog()