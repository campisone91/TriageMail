"""Entry point per TriageMail (Finestra Desktop Nativa Windows).

Avvia il backend FastAPI locale in un thread dedicato e apre l'interfaccia in una
vera finestra desktop nativa tramite pywebview (WebView2 su Windows 10/11).
Alla chiusura della finestra (X), disconnette automaticamente la sessione e termina il processo.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from typing import Any

from backend.setup_wizard import (
    check_venv_packages_installed,
    ensure_dependencies_ready,
    get_venv_python,
)

_BOOTSTRAP_MISSING_DEPS = False
try:
    import uvicorn

    from backend.config import get_app_settings
    from backend.server import (
        APP_IDENTIFIER,
        app,
        mail_service,
        set_desktop_window,
        set_uvicorn_server,
    )
except ModuleNotFoundError:
    _BOOTSTRAP_MISSING_DEPS = True
    uvicorn = None  # type: ignore[assignment]
    APP_IDENTIFIER = "triagemail"
    app = None  # type: ignore[assignment]
    mail_service = None  # type: ignore[assignment]

    def get_app_settings() -> dict[str, Any]:
        return {}

    def set_desktop_window(_win: Any) -> None:
        pass

    def set_uvicorn_server(_srv: Any) -> None:
        pass

BASE_DIR = Path(__file__).resolve().parent
APP_ICON_PATH = BASE_DIR / "frontend" / "app_icon.ico"
NATIVE_EXE_PATH = BASE_DIR / "TriageMail.exe"


def _set_windows_app_id() -> None:
    """Separa il processo da pythonw.exe su Windows 10/11 così la barra mostra l'icona dell'app."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Campisone.TriageMail.Client.2")
        except Exception:
            pass


def _apply_win32_window_icon(window: object) -> None:
    """Imposta esplicitamente ICON_BIG e ICON_SMALL via Win32 per nitidezza massima nella taskbar."""
    if sys.platform != "win32" or not APP_ICON_PATH.is_file():
        return
    try:
        native = getattr(window, "native", None)
        hwnd = int(native.Handle.ToInt64()) if native is not None else 0
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        # IMAGE_ICON = 1, LR_LOADFROMFILE = 0x0010
        hicon_big = user32.LoadImageW(None, str(APP_ICON_PATH), 1, 64, 64, 0x0010)
        hicon_sm = user32.LoadImageW(None, str(APP_ICON_PATH), 1, 32, 32, 0x0010)
        # WM_SETICON = 0x0080, ICON_SMALL = 0, ICON_BIG = 1
        if hicon_big:
            user32.SendMessageW(hwnd, 0x0080, 1, hicon_big)
        if hicon_sm:
            user32.SendMessageW(hwnd, 0x0080, 0, hicon_sm)
    except Exception:
        pass


def _ensure_stdio() -> None:
    """Evita crash di uvicorn/logging quando eseguito con pythonw.exe (stdout/stderr None)."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _is_existing_instance(port: int) -> bool:
    """Verifica che sulla porta risponda davvero un'istanza attiva di TriageMail."""
    try:
        with _LOCAL_OPENER.open(f"http://127.0.0.1:{port}/api/status", timeout=1.0) as resp:
            if resp.status != 200:
                return False
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return isinstance(payload, dict) and payload.get("app") == APP_IDENTIFIER
    except Exception:
        return False


def _focus_existing_window(port: int) -> bool:
    """Chiede all'istanza già aperta di portare in primo piano la finestra desktop nativa."""
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/window/focus",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _LOCAL_OPENER.open(req, timeout=1.0) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
                return bool(payload.get("focused"))
    except Exception:
        pass
    return False


def _wait_until_ready(port: int, timeout: float = 12.0) -> bool:
    """Attende che il server locale risponda prima di mostrare la finestra desktop."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _is_existing_instance(port):
            return True
        time.sleep(0.1)
    return False


def find_free_port(preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _find_desktop_browser() -> str | None:
    """Fallback opzionale se si avvia esplicitamente con --browser."""
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def open_browser_fallback(url: str, wait_port: int | None = None) -> None:
    if wait_port is not None:
        _wait_until_ready(wait_port, timeout=12.0)
    browser = _find_desktop_browser()
    if browser:
        kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.Popen([browser, f"--app={url}", "--window-size=1360,860"], **kwargs)
            return
        except Exception:
            pass
    webbrowser.open(url)


def run_native_window(url: str, port: int, server: uvicorn.Server | None = None) -> bool:
    """Avvia la finestra desktop nativa tramite pywebview (WebView2). Restituisce False se non disponibile."""
    try:
        import webview  # type: ignore[import-untyped]
    except Exception:
        return False

    _wait_until_ready(port, timeout=12.0)
    webview.settings["ALLOW_DOWNLOADS"] = True

    window = webview.create_window(
        title="TriageMail",
        url=url,
        width=1360,
        height=860,
        min_size=(960, 620),
        text_select=True,
    )
    window.events.shown += lambda: _apply_win32_window_icon(window)

    def _on_closing():
        if server is not None and not server.should_exit:
            try:
                if get_app_settings().get("close_to_tray", False):
                    window.hide()
                    return False
            except Exception:
                pass
        return True

    window.events.closing += _on_closing
    if server is not None:
        set_desktop_window(window)

    try:
        gui_backend = "edgechromium" if sys.platform == "win32" else None
        icon_arg = str(APP_ICON_PATH) if APP_ICON_PATH.is_file() else None
        webview.start(gui=gui_backend, debug=False, icon=icon_arg)
    finally:
        if server is not None:
            set_desktop_window(None)
            mail_service.disconnect()
            server.should_exit = True

    return True


def main() -> None:
    _set_windows_app_id()
    headless_window = sys.stdout is None or sys.stderr is None
    _ensure_stdio()

    parser = argparse.ArgumentParser(description="TriageMail")
    parser.add_argument("--port", type=int, default=8765, help="Porta locale (default: 8765)")
    parser.add_argument("--browser", action="store_true", help="Apri nel browser invece della finestra desktop nativa")
    parser.add_argument("--no-window", "--no-browser", dest="no_window", action="store_true", help="Avvia solo il server API")
    parser.add_argument("--minimized", action="store_true", help="Avvia ridotto in background nella System Tray")
    parser.add_argument("--setup", action="store_true", help="Avvia l'installazione guidata delle dipendenze")
    args = parser.parse_args()

    # Primo avvio o flag --setup: se le dipendenze non sono presenti nell'interprete corrente,
    # verifica .venv o lancia l'installazione guidata grafica prima di riavviare in .venv.
    if args.setup or _BOOTSTRAP_MISSING_DEPS:
        if args.setup or not check_venv_packages_installed():
            ok = ensure_dependencies_ready(force_wizard=args.setup, interactive=not args.no_window)
            if not ok:
                sys.exit(1)
        if _BOOTSTRAP_MISSING_DEPS:
            venv_py = get_venv_python(windowless=(sys.platform == "win32" and not args.no_window and not args.browser))
            if not venv_py.is_file():
                venv_py = get_venv_python(windowless=False)
            fwd_args = [a for a in sys.argv[1:] if a != "--setup"]
            subprocess.Popen([str(venv_py), str(Path(__file__).resolve()), *fwd_args], cwd=str(BASE_DIR))
            return

    # Se un'istanza è già attiva sulla porta preferita, porta in primo piano la finestra nativa esistente
    if _is_existing_instance(args.port):
        if not args.no_window:
            if args.browser:
                open_browser_fallback(f"http://127.0.0.1:{args.port}")
            elif not _focus_existing_window(args.port):
                # Se il server esistente non aveva una finestra nativa (es. vecchia istanza), apri finestra nativa
                run_native_window(url=f"http://127.0.0.1:{args.port}", port=args.port, server=None)
        return

    # In modalità --no-window (usata da TriageMail.exe), rispetta rigorosamente la porta richiesta
    # evitando di spostarsi silenziosamente su una porta casuale diversa da quella attesa dal launcher.
    port = args.port if args.no_window else find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        log_config=None if headless_window else uvicorn.config.LOGGING_CONFIG,
    )
    server = uvicorn.Server(config)
    set_uvicorn_server(server)

    if args.no_window:
        server.run()
        return

    if args.browser:
        threading.Thread(target=open_browser_fallback, args=(url, port), daemon=True).start()
        server.run()
        return

    # Su Windows, se è presente l'eseguibile nativo TriageMail.exe (che possiede l'icona PE nativa
    # nella barra delle applicazioni, evitando l'icona forzata del pacchetto MSIX Python), delega a esso
    if sys.platform == "win32" and NATIVE_EXE_PATH.is_file():
        cmd = [str(NATIVE_EXE_PATH)]
        if args.minimized:
            cmd.append("--minimized")
        subprocess.Popen(cmd, cwd=str(BASE_DIR))
        return

    # Modalità predefinita: server Uvicorn in background thread + finestra nativa pywebview nel main thread
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    launched_native = run_native_window(url=url, port=port, server=server)
    if not launched_native:
        # Fallback automatico se WebView2/pywebview non fosse disponibile
        open_browser_fallback(url, wait_port=port)
        server_thread.join()
    else:
        server_thread.join(timeout=2.0)


if __name__ == "__main__":
    main()
