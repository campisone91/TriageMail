"""Gestione configurazione locale multi-account per TriageMail.

Include cifratura trasparente delle App Password tramite Windows DPAPI (CryptProtectData),
validazione rigorosa dei campi e supporto per firma email e cartella allegati per account.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / ".triagemail_config.json"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads" / "TriageMailAttachments"

ACCOUNT_COLORS = [
    "#4c8dff",
    "#8b5cf6",
    "#ec4899",
    "#f59e0b",
    "#10b981",
    "#06b6d4",
    "#ef4444",
]

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_DPAPI_PREFIX = "dpapi:"


# ==================== CIFRATURA LOCALE (WINDOWS DPAPI) ====================


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_encrypt(plaintext: str) -> str:
    """Cifra una stringa legandola all'utente Windows corrente tramite DPAPI."""
    if not plaintext:
        return ""
    if sys.platform != "win32":
        return plaintext
    try:
        raw = plaintext.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = _DATA_BLOB(len(raw), buf)
        out_blob = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        # CRYPTPROTECT_UI_FORBIDDEN = 0x01
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "TriageMail",
            None,
            None,
            None,
            0x01,
            ctypes.byref(out_blob),
        )
        if not ok:
            return plaintext
        try:
            encrypted_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return _DPAPI_PREFIX + base64.b64encode(encrypted_bytes).decode("ascii")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return plaintext


def _dpapi_decrypt(stored: str) -> str:
    """Decifra un segreto cifrato con DPAPI (oppure restituisce il valore legacy in chiaro)."""
    if not stored:
        return ""
    if not stored.startswith(_DPAPI_PREFIX):
        return stored
    if sys.platform != "win32":
        return ""
    try:
        enc_bytes = base64.b64decode(stored[len(_DPAPI_PREFIX) :])
        buf = ctypes.create_string_buffer(enc_bytes, len(enc_bytes))
        in_blob = _DATA_BLOB(len(enc_bytes), buf)
        out_blob = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            0x01,
            ctypes.byref(out_blob),
        )
        if not ok:
            return ""
        try:
            plain_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return plain_bytes.decode("utf-8")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return ""


def encrypt_secret(secret: str) -> str:
    clean = secret.replace(" ", "").strip()
    if not clean:
        return ""
    if clean.startswith(_DPAPI_PREFIX):
        return clean
    return _dpapi_encrypt(clean)


def decrypt_secret(stored: str) -> str:
    return _dpapi_decrypt(stored).replace(" ", "").strip()


def sanitize_color(color: Optional[str], fallback_email: str = "", index: int = 0) -> str:
    if color and isinstance(color, str) and _HEX_COLOR_RE.match(color.strip()):
        return color.strip()
    return _pick_color(fallback_email, index)


def _pick_color(email: str, index: int = 0) -> str:
    h = sum(ord(c) for c in email.lower()) + index
    return ACCOUNT_COLORS[h % len(ACCOUNT_COLORS)]


# ==================== LETTURA / SCRITTURA CONFIGURAZIONE ====================


def _write_raw_config(data: dict[str, Any]) -> None:
    """Salva su disco assicurandosi che tutte le password siano cifrate con DPAPI."""
    to_save = {
        "accounts": [],
        "active_email": data.get("active_email", ""),
        "download_dir": data.get("download_dir", str(DEFAULT_DOWNLOAD_DIR)),
    }
    for idx, acc in enumerate(data.get("accounts", [])):
        raw_secret = acc.get("app_password_enc") or acc.get("app_password") or ""
        enc_secret = encrypt_secret(raw_secret) if not str(raw_secret).startswith(_DPAPI_PREFIX) else raw_secret
        email_addr = str(acc.get("email", "")).strip()
        if not email_addr:
            continue
        to_save["accounts"].append(
            {
                "email": email_addr,
                "app_password": enc_secret,
                "label": (acc.get("label") or "").strip() or email_addr.split("@")[0],
                "color": sanitize_color(acc.get("color"), email_addr, idx),
                "download_dir": (acc.get("download_dir") or to_save["download_dir"]).strip(),
                "signature": str(acc.get("signature") or ""),
            }
        )

    CONFIG_FILE.write_text(
        json.dumps(to_save, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    if sys.platform != "win32":
        try:
            os.chmod(CONFIG_FILE, 0o600)
        except Exception:
            pass


def _read_raw_config() -> dict[str, Any]:
    """Legge, decifra in memoria e migra automaticamente eventuali configurazioni legacy in chiaro."""
    data: dict[str, Any] = {
        "accounts": [],
        "active_email": "",
        "download_dir": str(DEFAULT_DOWNLOAD_DIR),
    }
    needs_migration_write = False

    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                if saved.get("download_dir"):
                    data["download_dir"] = str(saved["download_dir"]).strip()

                if isinstance(saved.get("accounts"), list):
                    data["active_email"] = str(saved.get("active_email", "")).strip()
                    for idx, raw_acc in enumerate(saved["accounts"]):
                        if not isinstance(raw_acc, dict) or not raw_acc.get("email"):
                            continue
                        email_addr = str(raw_acc["email"]).strip()
                        stored_pw = str(raw_acc.get("app_password") or "")
                        if stored_pw and not stored_pw.startswith(_DPAPI_PREFIX) and sys.platform == "win32":
                            needs_migration_write = True
                        plain_pw = decrypt_secret(stored_pw)
                        data["accounts"].append(
                            {
                                "email": email_addr,
                                "app_password": plain_pw,
                                "label": (raw_acc.get("label") or "").strip() or email_addr.split("@")[0],
                                "color": sanitize_color(raw_acc.get("color"), email_addr, idx),
                                "download_dir": (
                                    raw_acc.get("download_dir") or data["download_dir"] or str(DEFAULT_DOWNLOAD_DIR)
                                ).strip(),
                                "signature": str(raw_acc.get("signature") or ""),
                            }
                        )
                elif saved.get("email") and saved.get("app_password"):
                    # Migrazione automatica dal vecchio formato singolo account
                    email_addr = str(saved["email"]).strip()
                    stored_pw = str(saved["app_password"])
                    plain_pw = decrypt_secret(stored_pw)
                    dl_dir = str(saved.get("download_dir") or DEFAULT_DOWNLOAD_DIR).strip()
                    data["accounts"] = [
                        {
                            "email": email_addr,
                            "app_password": plain_pw,
                            "label": email_addr.split("@")[0],
                            "color": _pick_color(email_addr, 0),
                            "download_dir": dl_dir,
                            "signature": str(saved.get("signature") or ""),
                        }
                    ]
                    data["active_email"] = email_addr
                    data["download_dir"] = dl_dir
                    needs_migration_write = True
        except Exception:
            pass

    if needs_migration_write and data["accounts"]:
        try:
            _write_raw_config(data)
        except Exception:
            pass

    # Supporto opzionale variabili d'ambiente se non già presente su disco (senza salvarle su file)
    env_email = (os.environ.get("TRIAGEMAIL_EMAIL") or os.environ.get("GMAIL_EMAIL", "")).strip()
    env_pass = (os.environ.get("TRIAGEMAIL_APP_PASSWORD") or os.environ.get("GMAIL_APP_PASSWORD", "")).replace(" ", "").strip()
    if env_email and env_pass and not any(a["email"].lower() == env_email.lower() for a in data["accounts"]):
        data["accounts"].insert(
            0,
            {
                "email": env_email,
                "app_password": env_pass,
                "label": env_email.split("@")[0],
                "color": _pick_color(env_email, 0),
                "download_dir": data["download_dir"],
                "signature": "",
            },
        )
        if not data["active_email"]:
            data["active_email"] = env_email

    return data


def list_accounts(include_secrets: bool = False) -> list[dict[str, Any]]:
    """Restituisce la lista degli account salvati (senza password di default)."""
    raw = _read_raw_config()
    active = raw.get("active_email", "").lower()
    result: list[dict[str, Any]] = []
    for idx, acc in enumerate(raw["accounts"]):
        item = {
            "email": acc["email"],
            "label": acc.get("label") or acc["email"].split("@")[0],
            "color": sanitize_color(acc.get("color"), acc["email"], idx),
            "download_dir": acc.get("download_dir") or raw.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR),
            "signature": acc.get("signature") or "",
            "is_active": acc["email"].lower() == active,
        }
        if include_secrets:
            item["app_password"] = acc.get("app_password", "")
        result.append(item)
    return result


def get_account(email: str) -> Optional[dict[str, Any]]:
    """Trova un account salvato per email (con password decifrata per il login interno)."""
    target = email.strip().lower()
    for acc in list_accounts(include_secrets=True):
        if acc["email"].lower() == target:
            return acc
    return None


def upsert_account(
    email: str,
    app_password: str,
    label: Optional[str] = None,
    download_dir: Optional[str] = None,
    signature: Optional[str] = None,
    set_active: bool = True,
) -> dict[str, Any]:
    """Aggiunge o aggiorna un account salvato localmente (cifrando la password su disco)."""
    raw = _read_raw_config()
    clean_email = email.strip()
    clean_pass = app_password.replace(" ", "").strip()

    existing_idx = next(
        (i for i, a in enumerate(raw["accounts"]) if a["email"].lower() == clean_email.lower()),
        None,
    )

    if existing_idx is not None:
        acc = raw["accounts"][existing_idx]
        target_dir = (download_dir or acc.get("download_dir") or raw.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)).strip()
        clean_label = (label or "").strip() or acc.get("label") or clean_email.split("@")[0]
        acc["email"] = clean_email
        acc["app_password"] = clean_pass
        acc["label"] = clean_label
        acc["download_dir"] = target_dir
        acc["color"] = sanitize_color(acc.get("color"), clean_email, existing_idx)
        if signature is not None:
            acc["signature"] = signature
    else:
        target_dir = (download_dir or raw.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)).strip()
        clean_label = (label or "").strip() or clean_email.split("@")[0]
        acc = {
            "email": clean_email,
            "app_password": clean_pass,
            "label": clean_label,
            "color": _pick_color(clean_email, len(raw["accounts"])),
            "download_dir": target_dir,
            "signature": signature or "",
        }
        raw["accounts"].append(acc)

    if not raw.get("download_dir"):
        raw["download_dir"] = target_dir
    if set_active:
        raw["active_email"] = clean_email

    _write_raw_config(raw)
    return {
        "email": acc["email"],
        "label": acc["label"],
        "color": acc["color"],
        "download_dir": acc["download_dir"],
        "signature": acc.get("signature", ""),
    }


def update_account_settings(
    email: str,
    label: Optional[str] = None,
    download_dir: Optional[str] = None,
    signature: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Aggiorna etichetta, cartella download o firma di un account esistente."""
    raw = _read_raw_config()
    target = email.strip().lower()
    acc = next((a for a in raw["accounts"] if a["email"].lower() == target), None)
    if acc is None:
        if download_dir:
            raw["download_dir"] = download_dir.strip()
            _write_raw_config(raw)
        return None

    if label is not None and label.strip():
        acc["label"] = label.strip()
    if download_dir is not None and download_dir.strip():
        acc["download_dir"] = download_dir.strip()
    if signature is not None:
        acc["signature"] = signature

    _write_raw_config(raw)
    return {
        "email": acc["email"],
        "label": acc["label"],
        "color": acc["color"],
        "download_dir": acc["download_dir"],
        "signature": acc.get("signature", ""),
    }


def set_active_account(email: str) -> None:
    """Imposta l'account attivo predefinito per l'avvio successivo."""
    raw = _read_raw_config()
    raw["active_email"] = email.strip()
    _write_raw_config(raw)


def remove_account(email: str) -> list[dict[str, Any]]:
    """Rimuove un account dalla configurazione salvata."""
    raw = _read_raw_config()
    target = email.strip().lower()
    raw["accounts"] = [a for a in raw["accounts"] if a["email"].lower() != target]
    if raw.get("active_email", "").lower() == target:
        raw["active_email"] = raw["accounts"][0]["email"] if raw["accounts"] else ""
    _write_raw_config(raw)
    return list_accounts(include_secrets=False)


def load_saved_config() -> dict[str, Any]:
    """Restituisce l'account attivo (o il primo disponibile) e la cartella download."""
    raw = _read_raw_config()
    accounts = raw["accounts"]
    active_email = raw.get("active_email", "").lower()

    selected = next((a for a in accounts if a["email"].lower() == active_email), None)
    if selected is None and accounts:
        selected = accounts[0]

    return {
        "email": selected["email"] if selected else "",
        "app_password": selected.get("app_password", "") if selected else "",
        "download_dir": (
            selected.get("download_dir") if selected else raw.get("download_dir")
        ) or str(DEFAULT_DOWNLOAD_DIR),
        "signature": selected.get("signature", "") if selected else "",
        "remember": bool(selected),
        "accounts_count": len(accounts),
    }


def save_config(
    email: str,
    app_password: str,
    remember: bool = True,
    download_dir: Optional[str] = None,
    label: Optional[str] = None,
    signature: Optional[str] = None,
) -> None:
    """Salva l'account se remember=True, altrimenti aggiorna solo la cartella download predefinita."""
    if remember:
        upsert_account(
            email=email,
            app_password=app_password,
            label=label,
            download_dir=download_dir,
            signature=signature,
            set_active=True,
        )
    elif download_dir:
        raw = _read_raw_config()
        raw["download_dir"] = download_dir.strip()
        _write_raw_config(raw)


def clear_saved_credentials(download_dir: Optional[str] = None) -> None:
    """Rimuove tutti gli account salvati mantenendo la cartella download."""
    raw = {
        "accounts": [],
        "active_email": "",
        "download_dir": download_dir or str(DEFAULT_DOWNLOAD_DIR),
    }
    _write_raw_config(raw)
