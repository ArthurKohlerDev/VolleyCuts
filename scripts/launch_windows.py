"""Double-click launcher, stable per-user data, loopback only, no credential copying."""

import http.client
import os
from pathlib import Path
import socket
import sys
import subprocess
import time
import webbrowser


def existing_bot(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)
    try:
        connection.request("GET", "/api/v1/bot/status")
        response = connection.getresponse()
        response.read(1024 * 128)
        return response.status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def message(text):
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("VolleyCuts", text, parent=root)
    root.destroy()


def launcher_settings(root, environ):
    from volleycuts.core.config import load_settings

    values = dict(environ)
    runtime = Path(values.get("LOCALAPPDATA", str(root / "data"))) / "VolleyCuts" / "app"
    values.setdefault("VOLLEYCUTS_DATA_DIR", str(runtime / "data"))
    values.setdefault("VOLLEYCUTS_LOG_DIR", str(runtime / "logs"))
    return load_settings(values)


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "src"))
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(root / "src")
    environment["PATH"] = (
        str(Path(sys.executable).parent) + os.pathsep + environment.get("PATH", "")
    )
    try:
        config = launcher_settings(root, environment)
        url = f"http://127.0.0.1:{config.port}/#bot"
        if existing_bot(config.port):
            webbrowser.open(url)
            return
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", config.port)) == 0:
                message(
                    "A porta do VolleyCuts está ocupada por outra instância. Ela foi preservada. Encerre-a normalmente antes de abrir esta versão."
                )
                return

        # Backend uses python.exe with hidden-window flags, so its Streamlink/OCR
        # children retain valid binary stdin/stdout pipes even when opened via pythonw.
        executable = Path(sys.executable).with_name("python.exe")
        if not executable.is_file():
            raise RuntimeError("console interpreter unavailable")
        environment.update(
            VOLLEYCUTS_DATA_DIR=str(config.data_dir),
            VOLLEYCUTS_LOG_DIR=str(config.log_dir),
            VOLLEYCUTS_HOST="127.0.0.1",
            VOLLEYCUTS_PORT=str(config.port),
            PYTHONUTF8="1",
        )
        process = subprocess.Popen(
            [str(executable), "-B", "-m", "volleycuts"],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for _ in range(80):
            if process.poll() is not None:
                raise RuntimeError("backend exited before readiness")
            if existing_bot(config.port):
                webbrowser.open(url)
                return
            time.sleep(0.25)
        message(
            "O aplicativo ainda está inicializando. Aguarde e abra novamente; nenhuma outra instância será interrompida."
        )

    except Exception:
        message(
            "Não foi possível abrir o VolleyCuts. Confira o ambiente Python, a porta e o diretório de dados. Nenhum processo existente foi interrompido."
        )


if __name__ == "__main__":
    main()
