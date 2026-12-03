"""Server FastAPI per TriageMail.

Include protezione CSRF + Origin/Sec-Fetch-Site, gestione multi-account con firma,
azioni bulk, salvataggio bozze IMAP, anteprima sicura allegati, autocompletamento contatti
e arresto pulito del server locale.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlparse

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.config import (
    DEFAULT_DOWNLOAD_DIR,
    clear_saved_credentials,
    get_account,
    list_accounts,
    load_saved_config,
    remove_account,
    save_config,
    set_active_account,
    update_account_settings,
)
from backend.mail_service import MailService

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

APP_IDENTIFIER = "triagemail"
SESSION_CSRF_TOKEN = secrets.token_urlsafe(32)
_ALLOWED_ORIGIN_RE = re.compile(r"^https?://(127\.0\.0\.1|localhost|testserver)(:\d+)?$", re.IGNORECASE)
_PREVIEWABLE_MIME_PREFIXES = ("image/", "text/plain", "application/pdf")

app = FastAPI(title="TriageMail", version="2.0.0")
mail_service = MailService()

# Stato di sessione attivo (vale anche quando l'utente accede con remember=False)
_session_state: dict[str, str] = {
    "download_dir": "",
    "signature": "",
}
_uvicorn_server: Any = None
_desktop_window: Any = None


def set_uvicorn_server(server: Any) -> None:
    global _uvicorn_server
    _uvicorn_server = server


def set_desktop_window(win: Any) -> None:
    global _desktop_window
    _desktop_window = win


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
    label: Optional[str] = None
    remember: bool = True
    download_dir: Optional[str] = None
    signature: Optional[str] = None


class SwitchAccountRequest(BaseModel):
    email: str


class AccountSettingsRequest(BaseModel):
    label: Optional[str] = None
    download_dir: Optional[str] = None
    signature: Optional[str] = None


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
    pass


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


# ==================== ENDPOINT SISTEMA & AUTENTICAZIONE ====================


@app.get("/api/status")
def api_status():
    cfg = load_saved_config()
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
        "csrf_token": SESSION_CSRF_TOKEN,
        "connected": mail_service.is_connected,
        "email": mail_service.email_address if mail_service.is_connected else "",
        "has_saved_credentials": bool(cfg.get("email") and cfg.get("app_password")),
        "saved_email": cfg.get("email", ""),
        "download_dir": _active_download_dir() if mail_service.is_connected else cfg.get("download_dir", str(DEFAULT_DOWNLOAD_DIR)),
        "signature": _active_signature(),
        "folders": folders,
        "accounts": accounts,
    }


@app.post("/api/auto-login")
def api_auto_login():
    cfg = load_saved_config()
    if not (cfg.get("email") and cfg.get("app_password")):
        raise HTTPException(status_code=404, detail="Nessuna credenziale salvata.")
    try:
        res = mail_service.connect(cfg["email"], cfg["app_password"])
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    dl_dir = cfg.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)
    _session_state["download_dir"] = dl_dir
    _session_state["signature"] = cfg.get("signature", "")

    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = acc["email"].lower() == res["email"].lower()
    return {
        "email": res["email"],
        "folders": res["folders"],
        "download_dir": dl_dir,
        "signature": _active_signature(),
        "accounts": accounts,
    }


@app.post("/api/login")
def api_login(req: LoginRequest):
    try:
        res = mail_service.connect(req.email, req.app_password)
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
    )
    _session_state["download_dir"] = download_dir
    if req.signature is not None:
        _session_state["signature"] = req.signature
    else:
        acc_saved = get_account(res["email"])
        _session_state["signature"] = acc_saved.get("signature", "") if acc_saved else ""

    accounts = list_accounts(include_secrets=False)
    for acc in accounts:
        acc["is_active"] = acc["email"].lower() == res["email"].lower()
    return {
        "email": res["email"],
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
    return {"accounts": accounts}


@app.post("/api/accounts/switch")
def api_switch_account(req: SwitchAccountRequest):
    acc = get_account(req.email)
    if not acc or not acc.get("app_password"):
        raise HTTPException(status_code=404, detail="Account non trovato nella configurazione salvata.")
    try:
        res = mail_service.connect(acc["email"], acc["app_password"])
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Impossibile accedere a {acc['email']}: {exc}") from exc

    set_active_account(acc["email"])
    dl_dir = acc.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)
    _session_state["download_dir"] = dl_dir
    _session_state["signature"] = acc.get("signature", "")

    accounts = list_accounts(include_secrets=False)
    for item in accounts:
        item["is_active"] = item["email"].lower() == res["email"].lower()
    return {
        "email": res["email"],
        "folders": res["folders"],
        "download_dir": dl_dir,
        "signature": acc.get("signature", ""),
        "accounts": accounts,
    }


@app.patch("/api/accounts/settings")
def api_update_account_settings(req: AccountSettingsRequest):
    _require_connected()
    if req.download_dir is not None and req.download_dir.strip():
        _session_state["download_dir"] = req.download_dir.strip()
    if req.signature is not None:
        _session_state["signature"] = req.signature

    updated = update_account_settings(
        email=mail_service.email_address,
        label=req.label,
        download_dir=req.download_dir,
        signature=req.signature,
    )
    accounts = list_accounts(include_secrets=False)
    for item in accounts:
        item["is_active"] = item["email"].lower() == mail_service.email_address.lower()
    return {
        "updated": updated,
        "download_dir": _active_download_dir(),
        "signature": _active_signature(),
        "accounts": accounts,
    }


@app.delete("/api/accounts/{email_addr:path}")
def api_delete_account(email_addr: str):
    was_active = mail_service.is_connected and mail_service.email_address.lower() == email_addr.strip().lower()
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
        clear_saved_credentials(download_dir=dl_dir)
    return {"status": "disconnected"}


@app.post("/api/shutdown")
def api_shutdown():
    """Disconnette la sessione IMAP e chiude la finestra desktop e il server."""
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
    """Porta in primo piano la finestra desktop nativa se l'app viene rilanciata."""
    if _desktop_window is not None:
        try:
            _desktop_window.restore()
            _desktop_window.show()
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
    interval: float = Query(5.0, ge=2.0, le=60.0),
):
    """Stream SSE per aggiornamenti in tempo reale usando la connessione secondaria dedicata."""
    _require_connected()

    async def event_stream():
        last_status: Optional[dict] = None
        tick = 0
        yield f"data: {json.dumps({'type': 'connected', 'folder': folder})}\n\n"

        while True:
            if await request.is_disconnected():
                break
            if not mail_service.is_connected:
                yield f"data: {json.dumps({'type': 'disconnected'})}\n\n"
                break

            try:
                current = await asyncio.to_thread(mail_service.get_folder_status, folder)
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
                        payload = {
                            "type": "folder_update",
                            "folder": folder,
                            "new_emails": new_emails,
                            "delta": delta,
                            "messages": current["messages"],
                            "uidnext": current["uidnext"],
                            "unseen": current["unseen"],
                            "counts": counts,
                        }
                        yield f"data: {json.dumps(payload)}\n\n"
                else:
                    counts = await asyncio.to_thread(mail_service.get_folders_unread_counts)
                    yield f"data: {json.dumps({'type': 'sync', **current, 'counts': counts})}\n\n"
                last_status = current
            except Exception:
                yield ": keepalive\n\n"

            tick += 1
            # Dormi a piccoli passi così la disconnessione client viene rilevata subito
            steps = max(1, int(interval / 0.5))
            for _ in range(steps):
                if await request.is_disconnected() or not mail_service.is_connected:
                    break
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
    _require_connected()
    folder_path = Path(_active_download_dir()).expanduser().resolve()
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
