"""One-command launcher for the Python RAG API."""
from __future__ import annotations

import argparse
import shutil
import socket
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SERVICE_DIR = ROOT / "services" / "python-rag"
REQUIREMENTS = SERVICE_DIR / "requirements.txt"
VENV_DIR = SERVICE_DIR / ".venv"
MIN_PYTHON = (3, 10)
REQUIRED_MODULES = (
    "fastapi",
    "uvicorn",
    "httpx",
    "langgraph",
    "langchain_core",
    "langchain_ollama",
    "langchain_text_splitters",
    "qdrant_client",
    "multipart",
    "jwt",
    "cryptography",
)


def run(command: list[str], cwd: Path = ROOT) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def venv_python() -> Path:
    return VENV_DIR / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def python_supported(executable: Path | str) -> bool:
    """The RAG service uses PEP 604 unions at runtime, so it needs Python 3.10+."""
    try:
        probe = subprocess.run(
            [
                str(executable),
                "-c",
                "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)",
            ],
            capture_output=True,
        )
    except OSError:
        return False
    return probe.returncode == 0


def find_supported_python() -> str:
    candidates: list[str] = [sys.executable]
    for name in ("python3.13", "python3.12", "python3.11", "python3.10", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for minor in (13, 12, 11, 10):
        candidates.append(str(Path.home() / ".local" / "bin" / f"python3.{minor}"))
        candidates.append(str(Path("/opt/homebrew/bin") / f"python3.{minor}"))
    for candidate in dict.fromkeys(candidates):
        if python_supported(candidate):
            return candidate
    raise SystemExit(
        "Python 3.10 or newer is required by the RAG service, but none was found.\n"
        "Install one (e.g. `brew install python@3.12`) and run this script again."
    )


def ensure_venv() -> Path:
    python = venv_python()
    if python.exists() and not python_supported(python):
        print("Existing virtualenv uses an unsupported Python; recreating it...")
        shutil.rmtree(VENV_DIR, ignore_errors=True)
    if not python.exists():
        base = find_supported_python()
        print(f"Creating isolated Python environment with {base}...")
        run([base, "-m", "venv", str(VENV_DIR)])
    return venv_python()


def ensure_dependencies(force: bool) -> Path:
    python = ensure_venv()
    probe = subprocess.run(
        [str(python), "-c", "; ".join(f"import {name}" for name in REQUIRED_MODULES)],
        cwd=SERVICE_DIR,
        capture_output=True,
    )
    if force or probe.returncode != 0:
        print("Installing Python RAG dependencies...")
        run([str(python), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
    return python


def port_owner(port: int) -> tuple[str, str] | None:
    """Return (command, pid) for whoever listens on 127.0.0.1:port, else None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.5)
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return None
    except OSError:
        return None
    try:
        output = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
        ).stdout.splitlines()
    except OSError:
        output = []
    if len(output) > 1:
        columns = output[1].split()
        if len(columns) >= 2:
            return columns[0], columns[1]
    return "another process", "?"


def ensure_port_free(port: int) -> None:
    owner = port_owner(port)
    if owner is None:
        return
    command, pid = owner
    hint = f"`kill {pid}`" if pid != "?" else "stop that process"
    raise SystemExit(
        f"Port {port} is already in use by {command} (pid {pid}).\n"
        f"Stop it with {hint}, or start on another port: "
        f"python start_rag.py --port {port + 1}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the local RAG FastAPI service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--reload", action="store_true", help="Enable development auto-reload")
    parser.add_argument("--install", action="store_true", help="Reinstall Python dependencies")
    parser.add_argument(
        "--with-infra",
        action="store_true",
        help="Start Qdrant, MinIO and Postgres through Docker Compose first (Ollama stays on the host)",
    )
    parser.add_argument(
        "--with-mineru",
        action="store_true",
        help="Also build/start MinerU. Slow: the image pulls a multi-GB CUDA stack.",
    )
    args = parser.parse_args()

    ensure_port_free(args.port)

    if args.with_infra:
        services = ["qdrant", "minio", "postgres"]
        if args.with_mineru:
            services.append("mineru")
        print(f"Starting RAG infrastructure: {', '.join(services)}...")
        run(
            [
                "docker",
                "compose",
                "--env-file",
                ".env.local",
                "up",
                "-d",
                *services,
            ]
        )
        if not args.with_mineru:
            print("Skipped MinerU (only needed for scanned PDFs). Add --with-mineru to build it.")
    python = ensure_dependencies(args.install)

    command = [
        str(python),
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        args.host,
        "--port",
        str(args.port),
    ]
    if args.reload:
        command.append("--reload")
    print(f"RAG API: http://{args.host}:{args.port}/docs")
    run(command, cwd=SERVICE_DIR)


if __name__ == "__main__":
    main()
