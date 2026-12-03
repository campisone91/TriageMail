"""Installazione guidata delle dipendenze al primo avvio di TriageMail (solo libreria standard Python).

Questo modulo NON importa nessuna libreria di terze parti (né FastAPI né Uvicorn),
così può essere eseguito al primo avvio anche su un'installazione Python pulita.
Verifica e installa passo-passo con interfaccia grafica (Tkinter) o CLI:
1. Ambiente virtuale isolato (.venv)
2. Pacchetti Python richiesti (requirements.txt)
3. Runtime Microsoft Edge WebView2 (su Windows)
4. Eseguibile desktop nativo TriageMail.exe (compilazione automatica con csc.exe su Windows)
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Callable, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
VENV_DIR = BASE_DIR / ".venv"
REQUIREMENTS_FILE = BASE_DIR / "requirements.txt"
STAMP_FILE = VENV_DIR / ".triagemail_deps_ok"
NATIVE_EXE_PATH = BASE_DIR / "TriageMail.exe"
NATIVE_CS_PATH = BASE_DIR / "backend" / "native_launcher.cs"
APP_ICON_PATH = BASE_DIR / "frontend" / "app_icon.ico"

WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"

REQUIRED_IMPORTS = ("fastapi", "uvicorn", "multipart", "pydantic", "webview")


def get_venv_python(windowless: bool = False) -> Path:
    if sys.platform == "win32":
        exe = "pythonw.exe" if windowless else "python.exe"
        return VENV_DIR / "Scripts" / exe
    return VENV_DIR / "bin" / "python"


def compute_requirements_hash() -> str:
    if not REQUIREMENTS_FILE.is_file():
        return "default"
    return hashlib.sha256(REQUIREMENTS_FILE.read_bytes()).hexdigest()[:24]


def is_webview2_runtime_installed() -> bool:
    """Verifica nel registro di Windows se Microsoft Edge WebView2 Runtime è installato."""
    if sys.platform != "win32":
        return True
    try:
        import winreg

        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_GUID}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_GUID}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_GUID}"),
        ]
        for root_key, sub_path in reg_paths:
            try:
                with winreg.OpenKey(root_key, sub_path, 0, winreg.KEY_READ) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                    if pv and str(pv).strip() and str(pv).strip() != "0.0.0.0":
                        return True
            except OSError:
                continue
    except Exception:
        return True
    return False


def check_venv_packages_installed(venv_py: Optional[Path] = None) -> bool:
    """Controlla che .venv esista e che tutti i moduli richiesti siano importabili."""
    target_py = venv_py or get_venv_python(windowless=False)
    if not target_py.is_file():
        return False

    req_hash = compute_requirements_hash()
    if sys.platform == "win32":
        wv_dir = VENV_DIR / "Lib" / "site-packages" / "webview" / "lib"
        if not (wv_dir / "Microsoft.Web.WebView2.Core.dll").is_file():
            return False

    if STAMP_FILE.is_file():
        try:
            if STAMP_FILE.read_text(encoding="utf-8").strip() == req_hash:
                return True
        except Exception:
            pass

    kwargs: dict = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "timeout": 15,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    check_code = "import " + ", ".join(REQUIRED_IMPORTS)
    try:
        res = subprocess.run([str(target_py), "-c", check_code], **kwargs)
        if res.returncode == 0:
            write_deps_stamp()
            return True
    except Exception:
        pass
    return False


def write_deps_stamp() -> None:
    try:
        STAMP_FILE.parent.mkdir(parents=True, exist_ok=True)
        STAMP_FILE.write_text(compute_requirements_hash(), encoding="utf-8")
    except Exception:
        pass


def inspect_environment_status() -> dict[str, bool]:
    """Restituisce lo stato dettagliato di ciascuna dipendenza per il primo avvio."""
    venv_exists = get_venv_python(windowless=False).is_file()
    packages_ok = check_venv_packages_installed() if venv_exists else False
    webview2_ok = is_webview2_runtime_installed()
    launcher_ok = (sys.platform != "win32") or NATIVE_EXE_PATH.is_file()
    return {
        "python_ok": sys.version_info >= (3, 10),
        "venv_ok": venv_exists,
        "packages_ok": packages_ok,
        "webview2_ok": webview2_ok,
        "launcher_ok": launcher_ok,
        "all_ready": bool(venv_exists and packages_ok and webview2_ok),
    }


def _find_csc_compiler() -> Optional[Path]:
    if sys.platform != "win32":
        return None
    win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = [
        win_dir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
        win_dir / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
    ]
    for c in candidates:
        if c.is_file():
            return c
    found = shutil.which("csc")
    return Path(found) if found else None


def _run_logged_command(
    cmd: list[str],
    log_cb: Callable[[str], None],
    cancel_event: Optional[threading.Event] = None,
) -> int:
    kwargs: dict = {
        "cwd": str(BASE_DIR),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    proc = subprocess.Popen(cmd, **kwargs)
    assert proc.stdout is not None
    for line in proc.stdout:
        if cancel_event and cancel_event.is_set():
            proc.terminate()
            return -1
        clean = line.rstrip()
        if clean:
            log_cb(clean)
    return proc.wait()


def run_installation_steps(
    log_cb: Callable[[str], None],
    step_cb: Optional[Callable[[str, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> bool:
    """Esegue tutti i passaggi di installazione necessari, restituendo True se completati con successo."""

    def notify(step_key: str, status: str) -> None:
        if step_cb:
            step_cb(step_key, status)

    # 1. Creazione ambiente virtuale .venv
    venv_py = get_venv_python(windowless=False)
    if not venv_py.is_file():
        notify("venv", "running")
        log_cb("→ Creazione ambiente virtuale isolato (.venv)...")
        base_py = sys.executable
        if base_py.lower().endswith("pythonw.exe"):
            candidate_py = Path(base_py).with_name("python.exe")
            if candidate_py.is_file():
                base_py = str(candidate_py)
        rc = _run_logged_command([base_py, "-m", "venv", str(VENV_DIR)], log_cb, cancel_event)
        if rc != 0 or not venv_py.is_file():
            notify("venv", "error")
            log_cb("✖ Errore durante la creazione di .venv.")
            return False
    notify("venv", "done")
    log_cb("✓ Ambiente virtuale .venv pronto.")

    if cancel_event and cancel_event.is_set():
        return False

    # 2. Installazione pacchetti da requirements.txt
    if not check_venv_packages_installed(venv_py):
        notify("packages", "running")
        log_cb("→ Aggiornamento pip e installazione dipendenze da requirements.txt...")
        _run_logged_command([str(venv_py), "-m", "pip", "install", "--upgrade", "pip"], log_cb, cancel_event)
        rc = _run_logged_command(
            [str(venv_py), "-m", "pip", "install", "-r", str(REQUIREMENTS_FILE)],
            log_cb,
            cancel_event,
        )
        if rc != 0 or not check_venv_packages_installed(venv_py):
            notify("packages", "error")
            log_cb("✖ Installazione librerie Python fallita. Verifica la connessione Internet.")
            return False
    write_deps_stamp()
    notify("packages", "done")
    log_cb("✓ Tutte le librerie Python sono installate e verificate.")

    if cancel_event and cancel_event.is_set():
        return False

    # 3. Microsoft Edge WebView2 Runtime (solo Windows)
    if sys.platform == "win32" and not is_webview2_runtime_installed():
        notify("webview2", "running")
        log_cb("→ Installazione di Microsoft Edge WebView2 Runtime...")
        installed_wv = False
        winget = shutil.which("winget")
        if winget:
            rc_wg = _run_logged_command(
                [
                    winget,
                    "install",
                    "-e",
                    "--id",
                    "Microsoft.EdgeWebView2Runtime",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ],
                log_cb,
                cancel_event,
            )
            if rc_wg == 0 and is_webview2_runtime_installed():
                installed_wv = True

        if not installed_wv:
            try:
                tmp_installer = Path(tempfile.gettempdir()) / "MicrosoftEdgeWebview2Setup.exe"
                log_cb("→ Scaricamento installer ufficiale WebView2 da Microsoft...")
                urllib.request.urlretrieve(WEBVIEW2_BOOTSTRAPPER_URL, str(tmp_installer))
                _run_logged_command([str(tmp_installer), "/silent", "/install"], log_cb, cancel_event)
                installed_wv = is_webview2_runtime_installed()
            except Exception as exc:
                log_cb(f"Avviso WebView2: {exc}")

        notify("webview2", "done" if installed_wv else "error")
    else:
        notify("webview2", "done")
        log_cb("✓ Microsoft Edge WebView2 Runtime presente.")

    # 4. Compilazione automatica launcher desktop TriageMail.exe se assente su Windows
    if sys.platform == "win32":
        if not NATIVE_EXE_PATH.is_file() and NATIVE_CS_PATH.is_file():
            notify("launcher", "running")
            csc = _find_csc_compiler()
            wv_lib = VENV_DIR / "Lib" / "site-packages" / "webview" / "lib"
            core_dll = wv_lib / "Microsoft.Web.WebView2.Core.dll"
            winforms_dll = wv_lib / "Microsoft.Web.WebView2.WinForms.dll"
            if csc and core_dll.is_file() and winforms_dll.is_file():
                log_cb("→ Compilazione eseguibile desktop nativo TriageMail.exe...")
                cmd = [
                    str(csc),
                    "/nologo",
                    "/target:winexe",
                    "/platform:x64",
                    "/optimize+",
                    f"/out:{NATIVE_EXE_PATH}",
                    "/r:System.Windows.Forms.dll",
                    "/r:System.Drawing.dll",
                    f"/r:{core_dll}",
                    f"/r:{winforms_dll}",
                ]
                if APP_ICON_PATH.is_file():
                    cmd.append(f"/win32icon:{APP_ICON_PATH}")
                cmd.append(str(NATIVE_CS_PATH))
                rc_csc = _run_logged_command(cmd, log_cb, cancel_event)
                if rc_csc == 0 and NATIVE_EXE_PATH.is_file():
                    log_cb("✓ Launcher nativo TriageMail.exe generato con successo.")
                    notify("launcher", "done")
                else:
                    log_cb("! Compilazione TriageMail.exe saltata (verrà usato pywebview diretto).")
                    notify("launcher", "done")
            else:
                notify("launcher", "done")
        else:
            notify("launcher", "done")

    log_cb("✓ Configurazione completata! TriageMail è pronto per l'avvio.")
    return True


def run_gui_setup_wizard() -> bool:
    """Mostra la finestra grafica di installazione guidata al primo avvio (Tkinter)."""
    try:
        import tkinter as tk
        from tkinter import ttk
    except Exception:
        return run_cli_setup_wizard()

    status_info = inspect_environment_status()
    result = {"completed": False}
    cancel_event = threading.Event()

    root = tk.Tk()
    root.title("TriageMail — Installazione Guidata Primo Avvio")
    root.geometry("650x520")
    root.minsize(580, 470)
    root.configure(bg="#0b0e14")

    if sys.platform == "win32" and APP_ICON_PATH.is_file():
        try:
            root.iconbitmap(default=str(APP_ICON_PATH))
        except Exception:
            pass

    # Centra sullo schermo
    root.update_idletasks()
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    x = max(0, (sw - 650) // 2)
    y = max(0, (sh - 520) // 2)
    root.geometry(f"650x520+{x}+{y}")

    header = tk.Frame(root, bg="#0b0e14", padx=24, pady=18)
    header.pack(fill="x")
    tk.Label(
        header,
        text="Benvenuto in TriageMail",
        font=("Segoe UI", 16, "bold"),
        fg="#f1f5f9",
        bg="#0b0e14",
        anchor="w",
    ).pack(fill="x")
    tk.Label(
        header,
        text="Al primo avvio verranno configurate automaticamente tutte le dipendenze necessarie.",
        font=("Segoe UI", 10),
        fg="#8b98b1",
        bg="#0b0e14",
        anchor="w",
    ).pack(fill="x", pady=(3, 0))

    card = tk.Frame(root, bg="#121620", highlightbackground="#1e2536", highlightthickness=1, padx=18, pady=14)
    card.pack(fill="x", padx=24)

    steps_meta = [
        ("venv", "Ambiente virtuale Python isolato (.venv)", status_info["venv_ok"]),
        ("packages", "Librerie backend e interfaccia (FastAPI, Uvicorn, PyWebView)", status_info["packages_ok"]),
        ("webview2", "Runtime grafico Microsoft Edge WebView2", status_info["webview2_ok"]),
        ("launcher", "Eseguibile desktop nativo Windows (TriageMail.exe)", status_info["launcher_ok"]),
    ]
    badge_labels: dict[str, tk.Label] = {}

    for key, title, is_ok in steps_meta:
        row = tk.Frame(card, bg="#121620", pady=5)
        row.pack(fill="x")
        tk.Label(
            row,
            text=title,
            font=("Segoe UI", 10),
            fg="#e2e8f0",
            bg="#121620",
            anchor="w",
        ).pack(side="left", fill="x", expand=True)
        lbl = tk.Label(
            row,
            text="✓ Già pronto" if is_ok else "● Da installare",
            font=("Segoe UI", 9, "bold"),
            fg="#34d399" if is_ok else "#f59e0b",
            bg="#121620",
        )
        lbl.pack(side="right")
        badge_labels[key] = lbl

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        "TM.Horizontal.TProgressbar",
        troughcolor="#121620",
        background="#4f8cff",
        bordercolor="#1e2536",
        lightcolor="#4f8cff",
        darkcolor="#4f8cff",
    )
    progress = ttk.Progressbar(root, style="TM.Horizontal.TProgressbar", mode="determinate", maximum=100)
    progress.pack(fill="x", padx=24, pady=(14, 8))

    log_frame = tk.Frame(root, bg="#0f131c", highlightbackground="#1e2536", highlightthickness=1)
    log_frame.pack(fill="both", expand=True, padx=24, pady=(0, 12))
    log_text = tk.Text(
        log_frame,
        bg="#0f131c",
        fg="#cbd5e1",
        font=("Consolas", 9),
        relief="flat",
        padx=10,
        pady=8,
        height=7,
        state="disabled",
    )
    log_text.pack(fill="both", expand=True)

    def append_log(msg: str) -> None:
        def _ui() -> None:
            log_text.configure(state="normal")
            log_text.insert("end", msg + "\n")
            log_text.see("end")
            log_text.configure(state="disabled")

        root.after(0, _ui)

    step_progress = {"venv": 25, "packages": 75, "webview2": 90, "launcher": 100}

    def update_step(step_key: str, state_str: str) -> None:
        def _ui() -> None:
            lbl = badge_labels.get(step_key)
            if not lbl:
                return
            if state_str == "running":
                lbl.configure(text="↻ Installazione...", fg="#4f8cff")
            elif state_str == "done":
                lbl.configure(text="✓ Pronto", fg="#34d399")
                progress["value"] = step_progress.get(step_key, progress["value"])
            elif state_str == "error":
                lbl.configure(text="✖ Errore", fg="#f87171")

        root.after(0, _ui)

    append_log("Pronto per configurare l'ambiente locale di TriageMail.")
    append_log("Clicca 'Installa dipendenze e avvia' per iniziare.")

    footer = tk.Frame(root, bg="#0b0e14", padx=24, pady=12)
    footer.pack(fill="x")

    cancel_btn = tk.Button(
        footer,
        text="Annulla",
        font=("Segoe UI", 10),
        bg="#1a2030",
        fg="#cbd5e1",
        activebackground="#252e42",
        activeforeground="#ffffff",
        relief="flat",
        padx=16,
        pady=7,
        cursor="hand2",
    )
    cancel_btn.pack(side="left")

    start_btn = tk.Button(
        footer,
        text="Installa dipendenze e avvia",
        font=("Segoe UI", 10, "bold"),
        bg="#4f8cff",
        fg="#ffffff",
        activebackground="#3d7cf7",
        activeforeground="#ffffff",
        relief="flat",
        padx=20,
        pady=7,
        cursor="hand2",
    )
    start_btn.pack(side="right")

    installing = {"active": False}

    def on_close() -> None:
        if installing["active"]:
            cancel_event.set()
        root.destroy()

    def on_start_clicked() -> None:
        if result["completed"]:
            root.destroy()
            return
        installing["active"] = True
        start_btn.configure(state="disabled", text="Installazione in corso...")

        def _worker() -> None:
            ok = run_installation_steps(append_log, update_step, cancel_event)

            def _done() -> None:
                installing["active"] = False
                if ok:
                    result["completed"] = True
                    progress["value"] = 100
                    start_btn.configure(state="normal", text="Avvia TriageMail →", bg="#10b981")
                    root.after(900, root.destroy)
                else:
                    start_btn.configure(state="normal", text="Riprova installazione")

            root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    cancel_btn.configure(command=on_close)
    start_btn.configure(command=on_start_clicked)
    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()
    return bool(result["completed"])


def run_cli_setup_wizard() -> bool:
    """Fallback da terminale se l'ambiente grafico non è disponibile."""
    print("\n=== TriageMail — Installazione Guidata Dipendenze ===")
    ans = input("Vuoi installare automaticamente le dipendenze mancanti in .venv? [S/n]: ").strip().lower()
    if ans in ("n", "no"):
        return False
    return run_installation_steps(log_cb=print)


def ensure_dependencies_ready(force_wizard: bool = False, interactive: bool = True) -> bool:
    """Controlla tutte le dipendenze e lancia il wizard al primo avvio se necessario."""
    status = inspect_environment_status()
    if status["all_ready"] and not force_wizard:
        return True
    if not interactive:
        return False
    return run_gui_setup_wizard()


if __name__ == "__main__":
    ok = ensure_dependencies_ready(force_wizard="--force" in sys.argv, interactive=True)
    sys.exit(0 if ok else 1)
