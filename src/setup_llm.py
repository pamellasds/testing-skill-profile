import argparse
import platform
import shutil
import subprocess
import sys
import time
import requests

OLLAMA_HOST = "http://localhost:11434"

SUPPORTED_MODELS = {
    "qwen3-14b": "qwen3:14b",
    "qwen3:14b": "qwen3:14b",
    "gpt-oss-20b": "gpt-oss:20b",
    "gpt-oss:20b": "gpt-oss:20b",
}


def is_ollama_installed() -> bool:
    return shutil.which("ollama") is not None


def install_ollama() -> None:
    system = platform.system().lower()
    print(f"[setup] Ollama não encontrado. Tentando instalar para {system}...")

    if system == "linux":
        cmd = "curl -fsSL https://ollama.com/install.sh | sh"
        subprocess.run(cmd, shell=True, check=True)
    elif system == "darwin":
        if shutil.which("brew"):
            subprocess.run(["brew", "install", "ollama"], check=True)
        else:
            raise RuntimeError(
                "Homebrew não encontrado. Instale o Ollama manualmente em https://ollama.com/download"
            )
    elif system == "windows":
        if shutil.which("winget"):
            subprocess.run(
                ["winget", "install", "--id", "Ollama.Ollama", "-e", "--silent"],
                check=True,
            )
        else:
            raise RuntimeError(
                "winget não encontrado. Baixe o instalador em https://ollama.com/download/windows"
            )
    else:
        raise RuntimeError(f"Sistema operacional não suportado automaticamente: {system}")

    if not is_ollama_installed():
        raise RuntimeError(
            "Instalação concluída, mas 'ollama' ainda não está no PATH. Reinicie o terminal e execute novamente."
        )


def is_server_running(host: str = OLLAMA_HOST) -> bool:
    try:
        resp = requests.get(f"{host}/api/tags", timeout=3)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def ensure_server_running(host: str = OLLAMA_HOST, timeout_sec: int = 30) -> None:
    if is_server_running(host):
        print(f"[setup] Servidor Ollama já está ativo em {host}.")
        return

    print("[setup] Iniciando servidor Ollama em background (`ollama serve`)...")
    creationflags = 0
    if platform.system().lower() == "windows":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP

    subprocess.Popen(
        ["ollama", "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )

    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if is_server_running(host):
            print("[setup] Servidor Ollama iniciado com sucesso.")
            return
        time.sleep(1)

    raise RuntimeError("Não foi possível iniciar o servidor Ollama dentro do tempo limite.")


def list_local_models(host: str = OLLAMA_HOST) -> list[str]:
    resp = requests.get(f"{host}/api/tags", timeout=10)
    resp.raise_for_status()
    return [m["name"] for m in resp.json().get("models", [])]


def ensure_model_ready(model_name: str, host: str = OLLAMA_HOST) -> str:
    resolved = SUPPORTED_MODELS.get(model_name.lower(), model_name)

    if not is_ollama_installed():
        install_ollama()

    ensure_server_running(host)

    local_models = list_local_models(host)
    if any(m == resolved or m.startswith(f"{resolved}:") for m in local_models):
        print(f"[setup] Modelo '{resolved}' já está baixado localmente.")
    else:
        print(f"[setup] Baixando modelo '{resolved}' (pode levar vários minutos)...")
        subprocess.run(["ollama", "pull", resolved], check=True)
        print(f"[setup] Modelo '{resolved}' baixado e pronto.")

    return resolved


def smoke_test(model_name: str, host: str = OLLAMA_HOST) -> None:
    print(f"[setup] Executando teste rápido de inferência em '{model_name}'...")
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": 'Respond with JSON: {"ok": true}'}],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0, "num_ctx": 2048},
    }
    resp = requests.post(f"{host}/api/chat", json=payload, timeout=180)
    resp.raise_for_status()
    content = resp.json()["message"]["content"]
    print(f"[setup] Resposta do teste: {content.strip()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Instala, configura e baixa a LLM local via Ollama.")
    parser.add_argument(
        "--model",
        default="qwen3:14b",
        help="Modelo alvo (ex.: qwen3:14b ou gpt-oss:20b).",
    )
    parser.add_argument("--test", action="store_true", help="Executa um teste rápido após configurar.")
    args = parser.parse_args()

    try:
        model = ensure_model_ready(args.model)
        if args.test:
            smoke_test(model)
    except Exception as exc:
        print(f"[erro] {exc}", file=sys.stderr)
        sys.exit(1)