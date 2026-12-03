"""Server FastAPI per TriageMail.

Include protezione CSRF + Origin/Sec-Fetch-Site, gestione multi-account con firma e colori,
pannello impostazioni generali dell'applicazione, Client ID Microsoft standard o personalizzato,
monitoraggio email in background con coda notifiche desktop (anche a finestra chiusa in tray),
azioni bulk, salvataggio bozze IMAP, anteprima sicura allegati, autocompletamento contatti
e arresto pulito del server locale.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import ctypes
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlparse

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.config import (
    ACCOUNT_COLORS,
    DEFAULT_DOWNLOAD_DIR,
    clear_saved_credentials,
    get_account,
    get_app_settings,
    get_outlook_client_id,
    list_accounts,
    load_saved_config,
    remove_account,
    save_config,
    set_active_account,
    set_outlook_client_id,
    update_account_oauth_token,
    update_account_settings,
    update_app_settings,
)
from backend.mail_service import MailService, probe_saved_account_inbox
from backend.outlook_oauth import (
    OutlookOAuthError,
    poll_device_code_token,
    start_device_code_flow,
)

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

APP_IDENTIFIER = "triagemail"
APP_VERSION = "2.6.0"
SESSION_CSRF_TOKEN = secrets.token_urlsafe(32)
_ALLOWED_ORIGIN_RE = re.compile(r"^https?://(127\.0\.0\.1|localhost|testserver)(:\d+)?$", re.IGNORECASE)
_PREVIEWABLE_MIME_PREFIXES = ("image/", "text/plain", "application/pdf")


# ==================== MONITORAGGIO NOTIFICHE EMAIL IN BACKGROUND ====================


class BackgroundMailMonitor:
    """Controlla periodicamente nuove email (account attivo + account salvati) anche in background/tray."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._seq: int = 0
        self._notifications: list[dict[str, Any]] = []
        self._last_uidnext: dict[str, int] = {}

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="TriageMailBackgroundMonitor",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.5)

    def wake(self) -> None:
        self._wake_event.set()

    def reset_account_baseline(self, email_addr: str = "") -> None:
        with self._lock:
            if email_addr:
                self._last_uidnext.pop(email_addr.strip().lower(), None)
            else:
                self._last_uidnext.clear()

    def record_known_uidnext(self, email_addr: str, uidnext: int) -> None:
        if not email_addr or uidnext <= 0:
            return
        with self._lock:
            key = email_addr.strip().lower()
            prev = self._last_uidnext.get(key, 0)
            if uidnext > prev:
                self._last_uidnext[key] = uidnext

    def enqueue_notification(
        self,
        title: str,
        body: str,
        email_addr: str = "",
        account_label: str = "",
        account_color: str = "#4f8cff",
        delta: int = 1,
        is_test: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            item = {
                "seq": self._seq,
                "id": f"notif-{int(time.time() * 1000)}-{self._seq}",
                "title": title,
                "body": body,
                "email": email_addr,
                "account_label": account_label,
                "account_color": account_color,
                "delta": delta,
                "is_test": is_test,
                "timestamp": time.time(),
            }
            self._notifications.append(item)
            if len(self._notifications) > 40:
                self._notifications = self._notifications[-40:]
            return item

    def get_pending(self, after_seq: int = 0) -> tuple[int, list[dict[str, Any]]]:
        with self._lock:
            items = [dict(n) for n in self._notifications if int(n["seq"]) > after_seq]
            return self._seq, items

    @property
    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def _run_loop(self) -> None:
        # Breve attesa iniziale per lasciare completare l'eventuale auto-login all'avvio
        if self._stop_event.wait(3.0):
            return

        while not self._stop_event.is_set():
            interval = 15
            try:
                settings = get_app_settings()
                interval = max(5, min(300, int(settings.get("poll_interval_seconds") or 15)))
                if settings.get("notifications_enabled", True):
                    self._check_once(settings)
            except Exception:
                pass

            self._wake_event.wait(timeout=float(interval))
            self._wake_event.clear()

    def _check_once(self, settings: dict[str, Any]) -> None:
        show_preview = bool(settings.get("notification_preview", True))
        check_all = bool(settings.get("background_check_all_accounts", True))
        saved_accounts = list_accounts(include_secrets=True)
        active_email = mail_service.email_address.strip().lower() if mail_service.is_connected else ""

        # 1. Controlla l'account attualmente connesso tramite la connessione status dedicata
        if mail_service.is_connected and active_email:
            acc_meta = next(
                (a for a in saved_accounts if a["email"].lower() == active_email),
                {
                    "email": mail_service.email_address,
                    "label": mail_service.email_address.split("@")[0],
                    "color": "#4f8cff",
                },
            )
            try:
                st = mail_service.get_folder_status("INBOX")
                uidnext = int(st.get("uidnext") or 0)
                unseen = int(st.get("unseen") or 0)
                with self._lock:
                    prev_uidnext = self._last_uidnext.get(active_email)
                    if prev_uidnext is None or uidnext > prev_uidnext:
                        self._last_uidnext[active_email] = uidnext

                if prev_uidnext is not None and uidnext > prev_uidnext and unseen > 0:
                    delta = max(1, uidnext - prev_uidnext)
                    preview = mail_service.peek_latest_unread_summary("INBOX") if show_preview else None
                    self._emit_new_mail(acc_meta, delta, preview, show_preview)
            except Exception:
                pass

        # 2. Controlla eventuali altri account salvati (o tutti se nessun account è attivo nella UI)
        if check_all or not active_email:
            for acc in saved_accounts:
                if self._stop_event.is_set():
                    return
                em_low = acc["email"].strip().lower()
                if em_low == active_email:
                    continue
                if not check_all and saved_accounts and em_low != saved_accounts[0]["email"].lower():
                    continue

                with self._lock:
                    prev_uidnext = self._last_uidnext.get(em_low)

                need_preview_immediately = show_preview and prev_uidnext is not None
                probed = probe_saved_account_inbox(
                    acc,
                    fetch_preview=False,
                    on_token_refreshed=lambda em, new_rt, cid=acc.get("oauth_client_id"): update_account_oauth_token(
                        em, new_rt, client_id=cid
                    ),
                )
                if not probed:
                    continue
                uidnext = int(probed.get("uidnext") or 0)
                unseen = int(probed.get("unseen") or 0)
                with self._lock:
                    if prev_uidnext is None or uidnext > prev_uidnext:
                        self._last_uidnext[em_low] = uidnext

                if prev_uidnext is not None and uidnext > prev_uidnext and unseen > 0:
                    delta = max(1, uidnext - prev_uidnext)
                    preview = None
                    if need_preview_immediately:
                        probed_full = probe_saved_account_inbox(acc, fetch_preview=True)
                        if probed_full:
                            preview = probed_full.get("preview")
                    self._emit_new_mail(acc, delta, preview, show_preview)

    def _emit_new_mail(
        self,
        acc: dict[str, Any],
        delta: int,
        preview: Optional[dict[str, str]],
        show_preview: bool,
    ) -> None:
        label = str(acc.get("label") or acc.get("email") or "TriageMail")
        color = str(acc.get("color") or "#4f8cff")
        email_addr = str(acc.get("email") or "")

        if show_preview and preview:
            sender = preview.get("sender") or "Nuovo messaggio"
            subj = preview.get("subject") or "(Nessun oggetto)"
            if delta > 1:
                title = f"{delta} nuove email · {label}"
                body = f"Ultima da {sender}: {subj}"
            else:
                title = f"{sender} · {label}"
                body = subj
        else:
            title = f"TriageMail · {label}"
            body = f"Hai ricevuto {delta} nuove email." if delta > 1 else "Hai ricevuto una nuova email."

        self.enqueue_notification(
            title=title,
            body=body,
            email_addr=email_addr,
            account_label=label,
            account_color=color,
            delta=delta,
            is_test=False,
        )


bg_monitor = BackgroundMailMonitor()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    bg_monitor.start()
    try:
        yield
    finally:
        bg_monitor.stop()


app = FastAPI(title="TriageMail", version=APP_VERSION, lifespan=_lifespan)
mail_service = MailService()

# Stato di sessione attivo (vale anche quando l'utente accede con remember=False)
_session_state: dict[str, str] = {
    "download_dir": "",
    "signature": "",
}
_outlook_oauth_sessions: dict[str, dict[str, Any]] = {}
_uvicorn_server: Any = None
_desktop_window: Any = None


def set_uvicorn_server(server: Any) -> None:
    global _uvicorn_server
    _uvicorn_server = server


def set_desktop_window(win: Any) -> None:
    global _desktop_window
    _desktop_window = win


def _signal_native_launcher_show_event() -> bool:
    """Segnala via Win32 Event a TriageMail.exe (se nascosto in tray) di riportare la finestra in primo piano."""
    if sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        # EVENT_MODIFY_STATE = 0x0002
        h_event = kernel32.OpenEventW(0x0002, False, r"Local\CampisoneTriageMailShowEvent")
        if h_event:
            try:
                ok = bool(kernel32.SetEvent(h_event))
                return ok
            finally:
                kernel32.CloseHandle(h_event)
    except Exception:
        pass
    return False


# ==================== MIDDLEWARE SICUREZZA CSRF / ORIGIN ====================


@app.middleware("http")
async def localhost_csrf_guard(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        sec_site = (request.headers.get("sec-fetch-site") or "").lower()
        if sec_site and sec_site not in {"same-origin", "none"}:
            return JSONResponse(
                status_code=403,
                content={"detail": "Richiesta cross-site bloccata per sicurezza."},
            )

        origin = request.headers.get("origin")
        if origin and not _ALLOWED_ORIGIN_RE.match(origin):
            return JSONResponse(
                status_code=403,
                content={"detail": "Origin non autorizzata."},
            )

        # /api/window/focus viene invocato localmente da una seconda istanza di app.py senza header browser
        if request.url.path != "/api/window/focus" or origin or sec_site:
            csrf_header = request.headers.get("x-csrf-token") or ""
            if not secrets.compare_digest(csrf_header, SESSION_CSRF_TOKEN):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Token di sicurezza CSRF mancante o non valido. Ricarica la pagina."},
                )

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


# ==================== MODELLI RICHIESTE ====================


class LoginRequest(BaseModel):
    email: str
    app_password: str
    provider: Optional[str] = "gmail"
    label: Optional[str] = None
    color: Optional[str] = None
    remember: bool = True
    download_dir: Optional[str] = None
    signature: Optional[str] = None


class OutlookOAuthStartRequest(BaseModel):
    email: str
    client_mode: Optional[str] = "default"
    client_id: Optional[str] = None
    label: Optional[str] = None
    color: Optional[str] = None
    remember: bool = True
    download_dir: Optional[str] = None
    signature: Optional[str] = None


class OutlookOAuthPollRequest(BaseModel):
    session_id: str


class SwitchAccountRequest(BaseModel):
    email: str


class AccountSettingsRequest(BaseModel):
    email: Optional[str] = None
    label: Optional[str] = None
    color: Optional[str] = None
    download_dir: Optional[str] = None
    signature: Optional[str] = None


class AppSettingsUpdateRequest(BaseModel):
    theme: Optional[str] = None
    density: Optional[str] = None
    reader_font_size: Optional[str] = None
    page_size: Optional[int] = None
    group_by_thread: Optional[bool] = None
    auto_mark_read: Optional[str] = None
    after_delete_action: Optional[str] = None
    confirm_before_trash: Optional[bool] = None
    block_external_images: Optional[bool] = None
    notifications_enabled: Optional[bool] = None
    notification_sound: Optional[bool] = None
    notification_preview: Optional[bool] = None
    poll_interval_seconds: Optional[int] = None
    close_to_tray: Optional[bool] = None
    start_minimized: Optional[bool] = None
    launch_at_startup: Optional[bool] = None
    background_check_all_accounts: Optional[bool] = None
    outlook_client_mode: Optional[str] = None
    outlook_custom_client_id: Optional[str] = None
    default_download_dir: Optional[str] = None


class ClearCacheRequest(BaseModel):
    target: str = "messages"  # "messages" | "contacts" | "all"


class LogoutRequest(BaseModel):
    clear_saved: bool = False


class FlagsUpdateRequest(BaseModel):
    folder: str = "INBOX"
    is_read: Optional[bool] = None
    is_starred: Optional[bool] = None


class BulkMessagesRequest(BaseModel):
    folder: str = "INBOX"
    uids: list[str]
    action: str
    target_folder: str = ""


class SaveAttachmentRequest(BaseModel):
    folder: str = "INBOX"


class OpenFolderRequest(BaseModel):
    path: Optional[str] = None


class OpenExternalUrlRequest(BaseModel):
    url: str


# ==================== HELPER SESSIONE ====================


def _require_connected() -> None:
    if not mail_service.is_connected:
        raise HTTPException(status_code=401, detail="Non sei connesso a nessun account email. Effettua prima il login.")


def _active_download_dir() -> str:
    if _session_state.get("download_dir"):
        return _session_state["download_dir"]
    if mail_service.is_connected:
        acc = get_account(mail_service.email_address)
        if acc and acc.get("download_dir"):
            return acc["download_dir"]
    cfg = load_saved_config()
    return cfg.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)


def _active_signature() -> str:
    if mail_service.is_connected:
        acc = get_account(mail_service.email_address)
        if acc is not None:
            return acc.get("signature", "")
    return _session_state.get("signature", "")


def _has_saved_account_credentials(cfg: dict[str, Any]) -> bool:
    if not cfg.get("email"):
        return False
    if cfg.get("auth_type") == "oauth2" or cfg.get("provider") == "outlook":
        return bool(cfg.get("oauth_refresh_token") and (cfg.get("oauth_client_id") or cfg.get("outlook_client_id")))
    return bool(cfg.get("app_password"))


def _connect_saved_account(acc: dict[str, Any]) -> dict[str, Any]:
    provider = acc.get("provider") or "gmail"
    auth_type = acc.get("auth_type") or ("oauth2" if provider == "outlook" else "password")
    if auth_type == "oauth2":
        client_id = (acc.get("oauth_client_id") or get_outlook_client_id()).strip()
        refresh_token = (acc.get("oauth_refresh_token") or "").strip()
        if not client_id or not refresh_token:
            raise ValueError("Token OAuth2 Outlook mancante o scaduto. Effettua nuovamente l'accesso con Microsoft.")
        return mail_service.connect_oauth(
            email_address=acc["email"],
            client_id=client_id,
            refresh_token=refresh_token,
            provider=provider,
            on_token_refreshed=lambda em, new_rt: update_account_oauth_token(em, new_rt, client_id=client_id),
        )
    return mail_service.connect(acc["email"], acc.get("app_password", ""), provider=provider)


# ==================== ENDPOINT SISTEMA, IMPOSTAZIONI & AUTENTICAZIONE ====================


@app.get("/api/status")
def api_status():
    cfg = load_saved_config()
    settings = get_app_settings()
    folders = []
    if mail_service.is_connected:
        try:
            folders = mail_service.list_folders(include_counts=False)
        except Exception:
            folders = []
    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = bool(mail_service.is_connected and acc["email"].lower() == mail_service.email_address.lower())
    return {
        "app": APP_IDENTIFIER,
        "version": APP_VERSION,
        "csrf_token": SESSION_CSRF_TOKEN,
        "connected": mail_service.is_connected,
        "email": mail_service.email_address if mail_service.is_connected else "",
        "provider": mail_service.provider if mail_service.is_connected else "",
        "has_saved_credentials": _has_saved_account_credentials(cfg),
        "saved_email": cfg.get("email", ""),
        "download_dir": _active_download_dir() if mail_service.is_connected else cfg.get("download_dir", str(DEFAULT_DOWNLOAD_DIR)),
        "signature": _active_signature(),
        "settings": settings,
        "account_colors": ACCOUNT_COLORS,
        "folders": folders,
        "accounts": accounts,
    }


@app.get("/api/settings")
def api_get_settings():
    settings = get_app_settings()
    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = bool(mail_service.is_connected and acc["email"].lower() == mail_service.email_address.lower())
    return {
        "version": APP_VERSION,
        "settings": settings,
        "account_colors": ACCOUNT_COLORS,
        "accounts": accounts,
        "cache": mail_service.get_cache_stats(),
    }


@app.patch("/api/settings")
def api_patch_settings(req: AppSettingsUpdateRequest):
    payload = req.model_dump(exclude_none=True)
    updated = update_app_settings(payload, apply_os_side_effects=True)
    bg_monitor.wake()
    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = bool(mail_service.is_connected and acc["email"].lower() == mail_service.email_address.lower())
    return {
        "settings": updated,
        "accounts": accounts,
    }


@app.post("/api/cache/clear")
def api_clear_cache(req: ClearCacheRequest):
    target = (req.target or "messages").strip().lower()
    cleared_messages = 0
    cleared_contacts = 0
    if target in ("messages", "all"):
        cleared_messages = mail_service.clear_message_cache()
    if target in ("contacts", "all"):
        cleared_contacts = mail_service.clear_contacts_cache()
    return {
        "cleared_messages": cleared_messages,
        "cleared_contacts": cleared_contacts,
        "cache": mail_service.get_cache_stats(),
    }


@app.get("/api/notifications/pending")
def api_notifications_pending(after: int = Query(0, ge=0)):
    """Endpoint leggero usato anche da TriageMail.exe in System Tray per mostrare notifiche in background."""
    settings = get_app_settings()
    cursor, items = bg_monitor.get_pending(after_seq=after)
    return {
        "cursor": cursor,
        "notifications": items if settings.get("notifications_enabled", True) else [],
        "close_to_tray": bool(settings.get("close_to_tray", True)),
        "notifications_enabled": bool(settings.get("notifications_enabled", True)),
    }


@app.post("/api/notifications/test")
def api_notifications_test():
    """Genera una notifica di prova per verificare il funzionamento delle notifiche desktop/tray."""
    active_acc = get_account(mail_service.email_address) if mail_service.is_connected else None
    label = (active_acc or {}).get("label") or (mail_service.email_address.split("@")[0] if mail_service.is_connected else "Sistema")
    color = (active_acc or {}).get("color") or "#4f8cff"
    notif = bg_monitor.enqueue_notification(
        title=f"Notifica di prova · {label}",
        body="Le notifiche email di TriageMail sono attive e funzionanti (anche in background)!",
        email_addr=mail_service.email_address if mail_service.is_connected else "",
        account_label=label,
        account_color=color,
        delta=1,
        is_test=True,
    )
    return {"notification": notif}


@app.post("/api/auto-login")
def api_auto_login():
    cfg = load_saved_config()
    if not _has_saved_account_credentials(cfg):
        raise HTTPException(status_code=404, detail="Nessuna credenziale salvata.")
    try:
        res = _connect_saved_account(cfg)
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    dl_dir = cfg.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)
    _session_state["download_dir"] = dl_dir
    _session_state["signature"] = cfg.get("signature", "")
    bg_monitor.wake()

    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = acc["email"].lower() == res["email"].lower()
    return {
        "email": res["email"],
        "provider": res.get("provider", "gmail"),
        "folders": res["folders"],
        "download_dir": dl_dir,
        "signature": _active_signature(),
        "accounts": accounts,
    }


@app.post("/api/login")
def api_login(req: LoginRequest):
    provider = (req.provider or "gmail").strip().lower()
    try:
        res = mail_service.connect(req.email, req.app_password, provider=provider)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore di connessione: {exc}") from exc

    cfg = load_saved_config()
    download_dir = (req.download_dir or cfg.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)).strip()
    save_config(
        req.email,
        req.app_password,
        remember=req.remember,
        download_dir=download_dir,
        label=req.label,
        signature=req.signature,
        color=req.color,
        provider=res.get("provider", provider),
        auth_type="password",
    )
    _session_state["download_dir"] = download_dir
    if req.signature is not None:
        _session_state["signature"] = req.signature
    else:
        acc_saved = get_account(res["email"])
        _session_state["signature"] = acc_saved.get("signature", "") if acc_saved else ""
    bg_monitor.wake()

    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = acc["email"].lower() == res["email"].lower()
    return {
        "email": res["email"],
        "provider": res.get("provider", provider),
        "folders": res["folders"],
        "download_dir": download_dir,
        "signature": _active_signature(),
        "accounts": accounts,
    }


@app.post("/api/oauth/outlook/start")
def api_outlook_oauth_start(req: OutlookOAuthStartRequest):
    email_addr = (req.email or "").strip()
    if not email_addr or "@" not in email_addr:
        raise HTTPException(status_code=400, detail="Inserisci un indirizzo email Outlook / Live valido.")

    explicit_cid = (req.client_id or "").strip()
    mode = (req.client_mode or ("custom" if explicit_cid else "default")).strip().lower()
    client_id = explicit_cid or get_outlook_client_id(mode_override=mode)
    if not client_id:
        raise HTTPException(
            status_code=400,
            detail="Nessun Client ID Microsoft configurato su questo PC. Inserisci un Client ID nelle impostazioni.",
        )

    try:
        flow = start_device_code_flow(client_id)
    except (ValueError, OutlookOAuthError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if explicit_cid:
        set_outlook_client_id(explicit_cid, as_standard_if_missing=(mode == "default"))

    session_id = secrets.token_urlsafe(24)
    cfg = load_saved_config()
    download_dir = (req.download_dir or cfg.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)).strip()
    _outlook_oauth_sessions[session_id] = {
        "email": email_addr,
        "client_id": client_id,
        "device_code": flow["device_code"],
        "label": req.label,
        "color": req.color,
        "remember": req.remember,
        "download_dir": download_dir,
        "signature": req.signature,
    }
    return {
        "session_id": session_id,
        "user_code": flow["user_code"],
        "verification_uri": flow["verification_uri"],
        "expires_in": flow["expires_in"],
        "interval": flow["interval"],
        "message": flow["message"],
    }


@app.post("/api/oauth/outlook/poll")
def api_outlook_oauth_poll(req: OutlookOAuthPollRequest):
    sess = _outlook_oauth_sessions.get(req.session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Sessione di accesso Microsoft scaduta o non trovata.")

    try:
        polled = poll_device_code_token(sess["client_id"], sess["device_code"])
    except OutlookOAuthError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    status = polled.get("status")
    if status == "pending":
        return {"status": "pending", "slow_down": bool(polled.get("slow_down"))}

    if status != "authorized":
        _outlook_oauth_sessions.pop(req.session_id, None)
        return {"status": status, "detail": polled.get("detail", "Autorizzazione Microsoft fallita.")}

    _outlook_oauth_sessions.pop(req.session_id, None)
    client_id = sess["client_id"]
    refresh_token = polled.get("refresh_token", "")
    try:
        res = mail_service.connect_oauth(
            email_address=sess["email"],
            client_id=client_id,
            access_token=polled["access_token"],
            refresh_token=refresh_token,
            expires_at=polled["expires_at"],
            provider="outlook",
            on_token_refreshed=lambda em, new_rt: update_account_oauth_token(em, new_rt, client_id=client_id),
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    download_dir = sess["download_dir"]
    save_config(
        email=sess["email"],
        app_password="",
        remember=bool(sess["remember"]),
        download_dir=download_dir,
        label=sess.get("label"),
        signature=sess.get("signature"),
        color=sess.get("color"),
        provider="outlook",
        auth_type="oauth2",
        oauth_client_id=client_id,
        oauth_refresh_token=refresh_token,
    )
    _session_state["download_dir"] = download_dir
    if sess.get("signature") is not None:
        _session_state["signature"] = str(sess["signature"])
    else:
        acc_saved = get_account(res["email"])
        _session_state["signature"] = acc_saved.get("signature", "") if acc_saved else ""
    bg_monitor.wake()

    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = acc["email"].lower() == res["email"].lower()
    return {
        "status": "connected",
        "email": res["email"],
        "provider": "outlook",
        "folders": res["folders"],
        "download_dir": download_dir,
        "signature": _active_signature(),
        "accounts": accounts,
    }


@app.get("/api/accounts")
def api_list_accounts():
    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = bool(mail_service.is_connected and acc["email"].lower() == mail_service.email_address.lower())
    return {"accounts": accounts, "account_colors": ACCOUNT_COLORS}


@app.post("/api/accounts/switch")
def api_switch_account(req: SwitchAccountRequest):
    acc = get_account(req.email)
    if not acc or not _has_saved_account_credentials(acc):
        raise HTTPException(status_code=404, detail="Account non trovato nella configurazione salvata.")
    try:
        res = _connect_saved_account(acc)
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Impossibile accedere a {acc['email']}: {exc}") from exc

    set_active_account(acc["email"])
    dl_dir = acc.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)
    _session_state["download_dir"] = dl_dir
    _session_state["signature"] = acc.get("signature", "")
    bg_monitor.wake()

    accounts = list_accounts(include_secrets=False)
    for item in accounts:
        item["is_active"] = item["email"].lower() == res["email"].lower()
    return {
        "email": res["email"],
        "provider": res.get("provider", acc.get("provider", "gmail")),
        "folders": res["folders"],
        "download_dir": dl_dir,
        "signature": acc.get("signature", ""),
        "accounts": accounts,
    }


@app.patch("/api/accounts/settings")
def api_update_account_settings(req: AccountSettingsRequest):
    target_email = (req.email or "").strip()
    if not target_email:
        _require_connected()
        target_email = mail_service.email_address

    is_current_active = bool(
        mail_service.is_connected and mail_service.email_address.lower() == target_email.lower()
    )
    if not is_current_active and get_account(target_email) is None:
        raise HTTPException(status_code=404, detail="Account non trovato.")

    if is_current_active:
        if req.download_dir is not None and req.download_dir.strip():
            _session_state["download_dir"] = req.download_dir.strip()
        if req.signature is not None:
            _session_state["signature"] = req.signature

    updated = update_account_settings(
        email=target_email,
        label=req.label,
        download_dir=req.download_dir,
        signature=req.signature,
        color=req.color,
    )
    accounts = list_accounts(include_secrets=False)
    for item in accounts:
        item["is_active"] = bool(mail_service.is_connected and item["email"].lower() == mail_service.email_address.lower())
    return {
        "updated": updated,
        "download_dir": _active_download_dir() if mail_service.is_connected else str(DEFAULT_DOWNLOAD_DIR),
        "signature": _active_signature(),
        "accounts": accounts,
    }


@app.delete("/api/accounts/{email_addr:path}")
def api_delete_account(email_addr: str):
    was_active = mail_service.is_connected and mail_service.email_address.lower() == email_addr.strip().lower()
    bg_monitor.reset_account_baseline(email_addr)
    remaining = remove_account(email_addr)
    if was_active:
        mail_service.disconnect()
        _session_state["download_dir"] = ""
        _session_state["signature"] = ""
    return {"accounts": remaining, "disconnected": was_active}


@app.post("/api/logout")
def api_logout(req: LogoutRequest):
    dl_dir = _active_download_dir()
    mail_service.disconnect()
    _session_state["download_dir"] = ""
    _session_state["signature"] = ""
    if req.clear_saved:
        bg_monitor.reset_account_baseline()
        clear_saved_credentials(download_dir=dl_dir)
    return {"status": "disconnected"}


@app.post("/api/shutdown")
def api_shutdown():
    """Disconnette la sessione IMAP e chiude definitivamente la finestra desktop e il server."""
    bg_monitor.stop()
    mail_service.disconnect()

    def _trigger_stop() -> None:
        if _desktop_window is not None:
            try:
                _desktop_window.destroy()
            except Exception:
                pass
        if _uvicorn_server is not None:
            _uvicorn_server.should_exit = True
        else:
            os._exit(0)

    threading.Timer(0.15, _trigger_stop).start()
    return {"status": "shutting_down"}


@app.post("/api/window/focus")
def api_window_focus():
    """Porta in primo piano la finestra desktop nativa (anche se nascosta nella System Tray)."""
    if _signal_native_launcher_show_event():
        return {"focused": True}
    if _desktop_window is not None:
        try:
            _desktop_window.show()
            _desktop_window.restore()
            return {"focused": True}
        except Exception:
            pass
    return {"focused": False}


@app.post("/api/open-url")
def api_open_external_url(req: OpenExternalUrlRequest):
    """Apre un URL http/https esterno nel browser predefinito di sistema."""
    raw_url = (req.url or "").strip()
    parsed = urlparse(raw_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="URL esterno non valido.")
    webbrowser.open(raw_url)
    return {"opened": raw_url}


# ==================== CARTELLE, CONTATORI & EVENTI LIVE ====================


@app.get("/api/folders")
def api_folders(include_counts: bool = Query(True)):
    _require_connected()
    try:
        return {"folders": mail_service.list_folders(include_counts=include_counts)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/folders/counts")
def api_folder_counts():
    _require_connected()
    try:
        return {"counts": mail_service.get_folders_unread_counts()}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/events")
async def api_events(
    request: Request,
    folder: str = Query("INBOX"),
    interval: float = Query(5.0, ge=2.0, le=300.0),
):
    """Stream SSE per aggiornamenti in tempo reale e notifiche multi-account."""
    _require_connected()

    async def event_stream():
        last_status: Optional[dict] = None
        notif_cursor: int = bg_monitor.current_seq
        yield f"data: {json.dumps({'type': 'connected', 'folder': folder})}\n\n"

        while True:
            if await request.is_disconnected():
                break
            if not mail_service.is_connected:
                yield f"data: {json.dumps({'type': 'disconnected'})}\n\n"
                break

            try:
                current = await asyncio.to_thread(mail_service.get_folder_status, folder)
                if folder.upper() == "INBOX" and mail_service.email_address:
                    bg_monitor.record_known_uidnext(mail_service.email_address, int(current.get("uidnext") or 0))

                if last_status is not None:
                    new_emails = current["uidnext"] > last_status["uidnext"]
                    changed = (
                        new_emails
                        or current["messages"] != last_status["messages"]
                        or current["unseen"] != last_status["unseen"]
                    )
                    if changed:
                        delta = max(0, current["uidnext"] - last_status["uidnext"])
                        counts = await asyncio.to_thread(mail_service.get_folders_unread_counts)
                        notif_obj = None
                        if new_emails and current.get("unseen", 0) > 0:
                            settings = get_app_settings()
                            show_preview = bool(settings.get("notification_preview", True))
                            preview = (
                                await asyncio.to_thread(mail_service.peek_latest_unread_summary, folder)
                                if show_preview
                                else None
                            )
                            acc_meta = get_account(mail_service.email_address) or {
                                "email": mail_service.email_address,
                                "label": mail_service.email_address.split("@")[0],
                                "color": "#4f8cff",
                            }
                            bg_monitor._emit_new_mail(acc_meta, max(1, delta), preview, show_preview)
                            notif_cursor, recent_items = bg_monitor.get_pending(after_seq=notif_cursor)
                            if recent_items:
                                notif_obj = recent_items[-1]

                        payload = {
                            "type": "folder_update",
                            "folder": folder,
                            "new_emails": new_emails,
                            "delta": delta,
                            "messages": current["messages"],
                            "uidnext": current["uidnext"],
                            "unseen": current["unseen"],
                            "counts": counts,
                            "notification": notif_obj,
                        }
                        yield f"data: {json.dumps(payload)}\n\n"
                else:
                    counts = await asyncio.to_thread(mail_service.get_folders_unread_counts)
                    yield f"data: {json.dumps({'type': 'sync', **current, 'counts': counts})}\n\n"
                last_status = current

                # Inoltra anche eventuali notifiche provenienti da altri account monitorati in background
                new_cursor, bg_items = bg_monitor.get_pending(after_seq=notif_cursor)
                if bg_items:
                    notif_cursor = new_cursor
                    for item in bg_items:
                        yield f"data: {json.dumps({'type': 'background_notification', 'notification': item})}\n\n"
            except Exception:
                yield ": keepalive\n\n"

            # Dormi a piccoli passi controllando anche nuove notifiche background / di test
            steps = max(1, int(interval / 0.5))
            for _ in range(steps):
                if await request.is_disconnected() or not mail_service.is_connected:
                    break
                new_cursor, bg_items = bg_monitor.get_pending(after_seq=notif_cursor)
                if bg_items:
                    notif_cursor = new_cursor
                    for item in bg_items:
                        yield f"data: {json.dumps({'type': 'background_notification', 'notification': item})}\n\n"
                await asyncio.sleep(interval / steps)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ==================== MESSAGGI, CONVERSAZIONI & AZIONI BULK ====================


@app.get("/api/messages")
def api_list_messages(
    folder: str = Query("INBOX"),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    search: str = Query(""),
    include_threads: bool = Query(True),
):
    _require_connected()
    try:
        return mail_service.list_messages(
            folder=folder,
            page=page,
            page_size=page_size,
            search=search,
            include_threads=include_threads,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nel caricamento delle email: {exc}") from exc


@app.get("/api/messages/grouped-by-sender")
def api_grouped_by_sender(
    folder: str = Query("INBOX"),
    search: str = Query(""),
    max_messages: int = Query(25000, ge=100, le=50000),
):
    _require_connected()
    try:
        return mail_service.group_messages_by_sender(
            folder=folder,
            search=search,
            max_messages=max_messages,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nel raggruppamento per mittente: {exc}") from exc


@app.post("/api/messages/bulk")
def api_bulk_messages(req: BulkMessagesRequest):
    _require_connected()
    try:
        return mail_service.bulk_action(
            folder=req.folder,
            uids=req.uids,
            action=req.action,
            target_folder=req.target_folder,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore operazione multipla: {exc}") from exc


@app.post("/api/trash/empty")
def api_empty_trash():
    _require_connected()
    try:
        return mail_service.empty_trash()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Impossibile svuotare il Cestino: {exc}") from exc


@app.get("/api/messages/{uid}/thread")
def api_get_thread(
    uid: str,
    folder: str = Query("INBOX"),
    thread_id: str = Query(""),
    allow_images: bool = Query(False),
):
    _require_connected()
    try:
        msgs = mail_service.get_thread_messages(
            folder=folder,
            uid=uid,
            thread_id=thread_id,
            block_external_images=not allow_images,
        )
        return {"messages": msgs, "count": len(msgs)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore apertura conversazione: {exc}") from exc


@app.get("/api/messages/{uid}")
def api_get_message(
    uid: str,
    folder: str = Query("INBOX"),
    mark_read: bool = Query(True),
    allow_images: bool = Query(False),
):
    _require_connected()
    try:
        return mail_service.get_message(
            folder=folder,
            uid=uid,
            mark_read=mark_read,
            block_external_images=not allow_images,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nell'apertura dell'email: {exc}") from exc


@app.delete("/api/messages/{uid}")
def api_delete_message(
    uid: str,
    folder: str = Query("INBOX"),
    permanent: bool = Query(False),
):
    _require_connected()
    try:
        return mail_service.delete_message(folder=folder, uid=uid, permanent=permanent)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nell'eliminazione: {exc}") from exc


@app.patch("/api/messages/{uid}/flags")
def api_update_flags(uid: str, req: FlagsUpdateRequest):
    _require_connected()
    result: dict = {"uid": uid, "folder": req.folder}
    try:
        if req.is_read is not None:
            result.update(mail_service.set_read(req.folder, uid, req.is_read))
        if req.is_starred is not None:
            result.update(mail_service.set_starred(req.folder, uid, req.is_starred))
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ==================== ALLEGATI (DOWNLOAD, ANTEPRIMA, SALVATAGGIO SICURO) ====================


@app.get("/api/messages/{uid}/attachments/{index}/download")
def api_download_attachment(
    uid: str,
    index: int,
    folder: str = Query("INBOX"),
):
    _require_connected()
    try:
        filename, content_type, data = mail_service.get_attachment(folder=folder, uid=uid, index=index)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded_name = quote(filename)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
    }
    return Response(content=data, media_type=content_type, headers=headers)


@app.get("/api/messages/{uid}/attachments/{index}/preview")
def api_preview_attachment(
    uid: str,
    index: int,
    folder: str = Query("INBOX"),
):
    """Serve in anteprima sicura solo PDF, immagini non-SVG e file di testo semplice."""
    _require_connected()
    try:
        filename, content_type, data = mail_service.get_attachment(folder=folder, uid=uid, index=index)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    ct_low = (content_type or "application/octet-stream").lower()
    if ct_low == "image/svg+xml" or not ct_low.startswith(_PREVIEWABLE_MIME_PREFIXES):
        raise HTTPException(status_code=415, detail="Anteprima non supportata per questo formato file.")

    encoded_name = quote(filename)
    headers = {
        "Content-Disposition": f"inline; filename*=UTF-8''{encoded_name}",
        "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; object-src 'self'; media-src 'self'; sandbox",
    }
    media = "text/plain; charset=utf-8" if ct_low.startswith("text/") else ct_low
    return Response(content=data, media_type=media, headers=headers)


@app.post("/api/messages/{uid}/attachments/{index}/save")
def api_save_attachment(uid: str, index: int, req: SaveAttachmentRequest):
    _require_connected()
    target_dir = _active_download_dir()
    try:
        return mail_service.save_attachment_to_disk(
            folder=req.folder,
            uid=uid,
            index=index,
            target_dir=target_dir,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nel salvataggio allegato: {exc}") from exc


@app.post("/api/messages/{uid}/attachments/save-all")
def api_save_all_attachments(uid: str, req: SaveAttachmentRequest):
    _require_connected()
    target_dir = _active_download_dir()
    try:
        saved = mail_service.save_all_attachments_to_disk(
            folder=req.folder,
            uid=uid,
            target_dir=target_dir,
        )
        return {"saved": saved, "target_dir": str(Path(target_dir).expanduser().resolve())}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nel salvataggio allegati: {exc}") from exc


@app.post("/api/open-folder")
def api_open_folder(_req: OpenFolderRequest):
    """Apre esclusivamente la cartella allegati configurata (verificando che sia una directory reale)."""
    raw_dir = _active_download_dir() if mail_service.is_connected else get_app_settings().get("default_download_dir", str(DEFAULT_DOWNLOAD_DIR))
    if not mail_service.is_connected:
        _require_connected()
    folder_path = Path(raw_dir).expanduser().resolve()
    if folder_path.exists() and not folder_path.is_dir():
        raise HTTPException(status_code=400, detail="Il percorso configurato per gli allegati non è una cartella valida.")
    folder_path.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(str(folder_path))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder_path)])
        else:
            subprocess.Popen(["xdg-open", str(folder_path)])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Impossibile aprire la cartella: {exc}") from exc
    return {"opened": str(folder_path)}


# ==================== INVIO EMAIL, BOZZE & CONTATTI ====================


@app.get("/api/contacts")
def api_contacts(q: str = Query("")):
    _require_connected()
    return {"contacts": mail_service.search_contacts(query=q, limit=12)}


@app.post("/api/drafts")
async def api_save_draft(
    to: str = Form(""),
    subject: str = Form(""),
    body: str = Form(""),
    body_html: str = Form(""),
    cc: str = Form(""),
    bcc: str = Form(""),
    in_reply_to: str = Form(""),
    references: str = Form(""),
    draft_uid: str = Form(""),
    files: list[UploadFile] = File(default=[]),
):
    _require_connected()
    uploaded: list[tuple[str, str, bytes]] = []
    for f in files:
        content = await f.read()
        uploaded.append((f.filename or "allegato", f.content_type or "application/octet-stream", content))

    try:
        return mail_service.save_draft(
            to=to,
            subject=subject,
            body=body,
            body_html=body_html,
            cc=cc,
            bcc=bcc,
            in_reply_to=in_reply_to,
            references=references,
            attachments=uploaded,
            replace_draft_uid=draft_uid,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore salvataggio bozza: {exc}") from exc


@app.post("/api/send")
async def api_send_email(
    to: str = Form(...),
    subject: str = Form(""),
    body: str = Form(""),
    body_html: str = Form(""),
    cc: str = Form(""),
    bcc: str = Form(""),
    in_reply_to: str = Form(""),
    references: str = Form(""),
    draft_uid: str = Form(""),
    forward_folder: str = Form(""),
    forward_uid: str = Form(""),
    forward_attachment_indices: str = Form(""),
    files: list[UploadFile] = File(default=[]),
):
    _require_connected()
    uploaded: list[tuple[str, str, bytes]] = []
    for f in files:
        content = await f.read()
        uploaded.append((f.filename or "allegato", f.content_type or "application/octet-stream", content))

    forward_source = None
    if forward_folder and forward_uid and forward_attachment_indices.strip():
        indices = []
        for token in forward_attachment_indices.split(","):
            token = token.strip()
            if token.isdigit():
                indices.append(int(token))
        if indices:
            forward_source = {
                "folder": forward_folder,
                "uid": forward_uid,
                "attachment_indices": indices,
            }

    try:
        return mail_service.send_email(
            to=to,
            subject=subject,
            body=body,
            body_html=body_html,
            cc=cc,
            bcc=bcc,
            in_reply_to=in_reply_to,
            references=references,
            attachments=uploaded,
            forward_source=forward_source,
            draft_uid=draft_uid,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nell'invio dell'email: {exc}") from exc


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index():
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Frontend non trovato.")
    return FileResponse(str(index_file))
