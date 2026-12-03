"""Autenticazione OAuth 2.0 (Device Code Flow + Refresh Token) per account Microsoft personali
(Outlook.com, Live.com, Hotmail.com, MSN.com) su IMAP e SMTP tramite XOAUTH2.

Utilizza esclusivamente la libreria standard Python (urllib) e il tenant Microsoft `/consumers`.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

OUTLOOK_TENANT = "consumers"
OUTLOOK_DEVICE_CODE_URL = f"https://login.microsoftonline.com/{OUTLOOK_TENANT}/oauth2/v2.0/devicecode"
OUTLOOK_TOKEN_URL = f"https://login.microsoftonline.com/{OUTLOOK_TENANT}/oauth2/v2.0/token"
OUTLOOK_SCOPES = (
    "offline_access "
    "https://outlook.office.com/IMAP.AccessAsUser.All "
    "https://outlook.office.com/SMTP.Send"
)


class OutlookOAuthError(RuntimeError):
    """Errore restituito dagli endpoint OAuth 2.0 di Microsoft."""

    def __init__(self, message: str, error_code: str = "") -> None:
        super().__init__(message)
        self.error_code = error_code


def build_xoauth2_string(email_address: str, access_token: str) -> bytes:
    """Costruisce la stringa SASL XOAUTH2 secondo RFC / Microsoft spec."""
    return f"user={email_address}\x01auth=Bearer {access_token}\x01\x01".encode("utf-8")


def build_xoauth2_b64(email_address: str, access_token: str) -> str:
    """Restituisce la stringa SASL XOAUTH2 codificata in Base64 per SMTP AUTH XOAUTH2."""
    return base64.b64encode(build_xoauth2_string(email_address, access_token)).decode("ascii")


def _post_form(url: str, params: dict[str, str], timeout: float = 20.0) -> tuple[int, dict[str, Any]]:
    encoded = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {"error": "http_error", "error_description": raw or str(exc)}
        return exc.code, payload
    except urllib.error.URLError as exc:
        raise OutlookOAuthError(f"Errore di rete verso Microsoft OAuth2: {exc.reason}", "network_error") from exc


def start_device_code_flow(client_id: str) -> dict[str, Any]:
    """Avvia il Device Code Flow Microsoft per un account personale (@outlook/@live/@hotmail)."""
    cid = (client_id or "").strip()
    if not cid:
        raise ValueError("Inserisci il Client ID della tua applicazione Microsoft (Azure/Entra).")

    status, payload = _post_form(
        OUTLOOK_DEVICE_CODE_URL,
        {
            "client_id": cid,
            "scope": OUTLOOK_SCOPES,
        },
    )
    if status != 200 or not payload.get("device_code"):
        err_code = str(payload.get("error", ""))
        desc = str(payload.get("error_description", "")).strip()
        if "AADSTS700016" in desc or err_code == "unauthorized_client":
            raise OutlookOAuthError(
                "Client ID non valido o 'Allow public client flows' non abilitato nell'app Microsoft.",
                err_code,
            )
        raise OutlookOAuthError(desc or "Impossibile avviare il login OAuth2 Microsoft.", err_code)

    return {
        "device_code": str(payload["device_code"]),
        "user_code": str(payload.get("user_code", "")),
        "verification_uri": str(payload.get("verification_uri") or "https://microsoft.com/devicelogin"),
        "expires_in": int(payload.get("expires_in", 900)),
        "interval": max(2, int(payload.get("interval", 5))),
        "message": str(payload.get("message", "")),
    }


def poll_device_code_token(client_id: str, device_code: str) -> dict[str, Any]:
    """Esegue un singolo tentativo di polling del token per il Device Code Flow.

    Restituisce:
      - {"status": "pending"} se l'utente non ha ancora completato l'accesso
      - {"status": "authorized", "access_token": ..., "refresh_token": ..., "expires_at": ...}
      - {"status": "expired" | "declined" | "error", "detail": ...}
    """
    status, payload = _post_form(
        OUTLOOK_TOKEN_URL,
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": client_id.strip(),
            "device_code": device_code.strip(),
        },
    )
    if status == 200 and payload.get("access_token"):
        expires_in = int(payload.get("expires_in", 3600))
        return {
            "status": "authorized",
            "access_token": str(payload["access_token"]),
            "refresh_token": str(payload.get("refresh_token", "")),
            "expires_at": time.time() + max(60, expires_in - 60),
        }

    err = str(payload.get("error", "")).strip()
    desc = str(payload.get("error_description", "")).strip()
    if err in ("authorization_pending", "slow_down"):
        return {"status": "pending", "slow_down": err == "slow_down"}
    if err == "expired_token":
        return {"status": "expired", "detail": "Il codice di accesso Microsoft è scaduto. Riprova."}
    if err == "authorization_declined":
        return {"status": "declined", "detail": "Autorizzazione annullata dall'utente su Microsoft."}
    return {"status": "error", "detail": desc or f"Errore OAuth2 Microsoft ({err or status})."}


def refresh_outlook_access_token(client_id: str, refresh_token: str) -> dict[str, Any]:
    """Rinnova l'access token OAuth2 usando il refresh token salvato."""
    cid = (client_id or "").strip()
    rt = (refresh_token or "").strip()
    if not cid or not rt:
        raise OutlookOAuthError("Configurazione OAuth2 Outlook incompleta (Client ID o Refresh Token mancante).")

    status, payload = _post_form(
        OUTLOOK_TOKEN_URL,
        {
            "grant_type": "refresh_token",
            "client_id": cid,
            "refresh_token": rt,
            "scope": OUTLOOK_SCOPES,
        },
    )
    if status != 200 or not payload.get("access_token"):
        err = str(payload.get("error", ""))
        desc = str(payload.get("error_description", "")).strip()
        raise OutlookOAuthError(
            desc or "Sessione Microsoft scaduta o revocata. Effettua nuovamente l'accesso OAuth2.",
            err,
        )

    expires_in = int(payload.get("expires_in", 3600))
    return {
        "access_token": str(payload["access_token"]),
        "refresh_token": str(payload.get("refresh_token") or rt),
        "expires_at": time.time() + max(60, expires_in - 60),
    }
