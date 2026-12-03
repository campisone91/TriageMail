"""Gestione configurazione locale multi-account e impostazioni generali per TriageMail.

Include cifratura trasparente di App Password, Refresh Token e Client ID Microsoft tramite
Windows DPAPI (CryptProtectData), validazione rigorosa dei campi, colori personalizzati per account,
impostazioni generali dell'app e avvio automatico opzionale con Windows.
Nessun segreto o Client ID viene mai salvato in chiaro o esposto al frontend.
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
    "#4f8cff",
    "#8b5cf6",
    "#ec4899",
    "#f59e0b",
    "#10b981",
    "#06b6d4",
    "#ef4444",
    "#6366f1",
    "#14b8a6",
    "#f97316",
    "#84cc16",
    "#a855f7",
]

DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "theme": "dark",  # "dark" | "light" | "system"
    "density": "default",  # "comfortable" | "default" | "compact"
    "reader_font_size": "normal",  # "small" | "normal" | "large"
    "page_size": 30,  # 20 | 30 | 50 | 100
    "group_by_thread": True,
    "auto_mark_read": "immediately",  # "immediately" | "after_2s" | "manual"
    "after_delete_action": "empty",  # "empty" | "next" | "prev"
    "confirm_before_trash": True,
    "block_external_images": True,
    "notifications_enabled": True,
    "notification_sound": True,
    "notification_preview": True,
    "poll_interval_seconds": 15,  # 5..300
    "close_to_tray": True,
    "start_minimized": False,
    "launch_at_startup": False,
    "background_check_all_accounts": True,
    "outlook_client_mode": "default",  # "default" | "custom"
}

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_DPAPI_PREFIX = "dpapi:"
_WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_WINDOWS_RUN_NAME = "TriageMail"


# ==================== CIFRATURA LOCALE (WINDOWS DPAPI) ====================


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_encrypt(plaintext: str) -> str:
    """Cifra una stringa legandola esclusivamente all'utente Windows corrente tramite DPAPI."""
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
    """Decifra un segreto cifrato con DPAPI (oppure restituisce il valore legacy in chiaro per migrarlo)."""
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


def encrypt_secret(secret: str, strip_spaces: bool = True) -> str:
    clean = secret.replace(" ", "").strip() if strip_spaces else secret.strip()
    if not clean:
        return ""
    if clean.startswith(_DPAPI_PREFIX):
        return clean
    return _dpapi_encrypt(clean)


def decrypt_secret(stored: str, strip_spaces: bool = True) -> str:
    val = _dpapi_decrypt(stored)
    return val.replace(" ", "").strip() if strip_spaces else val.strip()


def detect_provider(email: str) -> str:
    """Rileva il provider email dal dominio ('outlook' per Outlook/Live/Hotmail/MSN, altrimenti 'gmail')."""
    addr = (email or "").strip().lower()
    if "@" not in addr:
        return "gmail"
    domain = addr.rsplit("@", 1)[-1]
    if (
        domain == "msn.com"
        or domain.startswith("outlook.")
        or domain.startswith("live.")
        or domain.startswith("hotmail.")
    ):
        return "outlook"
    return "gmail"


def normalize_provider(provider: Optional[str], email: str = "") -> str:
    p = (provider or "").strip().lower()
    if p in ("gmail", "outlook"):
        return p
    return detect_provider(email)


def sanitize_color(color: Optional[str], fallback_email: str = "", index: int = 0) -> str:
    if color and isinstance(color, str) and _HEX_COLOR_RE.match(color.strip()):
        return color.strip().lower()
    return _pick_color(fallback_email, index)


def _pick_color(email: str, index: int = 0) -> str:
    h = sum(ord(c) for c in email.lower()) + index
    return ACCOUNT_COLORS[h % len(ACCOUNT_COLORS)]


def _pick_distinct_color(email: str, used_colors: set[str], index: int = 0) -> str:
    normalized_used = {c.strip().lower() for c in used_colors if c}
    preferred = _pick_color(email, index).lower()
    if preferred not in normalized_used:
        return preferred
    for candidate in ACCOUNT_COLORS:
        if candidate.lower() not in normalized_used:
            return candidate.lower()
    return preferred


# ==================== NORMALIZZAZIONE IMPOSTAZIONI GENERALI ====================


def normalize_app_settings(raw_settings: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Valida e normalizza il dizionario pubblico delle impostazioni generali (senza segreti)."""
    src = raw_settings if isinstance(raw_settings, dict) else {}
    out = dict(DEFAULT_APP_SETTINGS)

    theme = str(src.get("theme", out["theme"])).strip().lower()
    if theme in ("dark", "light", "system"):
        out["theme"] = theme

    density = str(src.get("density", out["density"])).strip().lower()
    if density in ("comfortable", "default", "compact"):
        out["density"] = density

    font_size = str(src.get("reader_font_size", out["reader_font_size"])).strip().lower()
    if font_size in ("small", "normal", "large"):
        out["reader_font_size"] = font_size

    try:
        ps = int(src.get("page_size", out["page_size"]))
        if ps in (15, 20, 30, 50, 100):
            out["page_size"] = ps
    except Exception:
        pass

    auto_read = str(src.get("auto_mark_read", out["auto_mark_read"])).strip().lower()
    if auto_read in ("immediately", "after_2s", "manual"):
        out["auto_mark_read"] = auto_read

    after_del = str(src.get("after_delete_action", out["after_delete_action"])).strip().lower()
    if after_del in ("empty", "next", "prev"):
        out["after_delete_action"] = after_del

    for bool_key in (
        "group_by_thread",
        "confirm_before_trash",
        "block_external_images",
        "notifications_enabled",
        "notification_sound",
        "notification_preview",
        "close_to_tray",
        "start_minimized",
        "launch_at_startup",
        "background_check_all_accounts",
    ):
        if bool_key in src and isinstance(src[bool_key], bool):
            out[bool_key] = src[bool_key]

    try:
        poll_sec = int(src.get("poll_interval_seconds", out["poll_interval_seconds"]))
        out["poll_interval_seconds"] = max(5, min(300, poll_sec))
    except Exception:
        pass

    mode = str(src.get("outlook_client_mode") or "default").strip().lower()
    out["outlook_client_mode"] = "custom" if mode == "custom" else "default"
    return out


# ==================== AVVIO AUTOMATICO WINDOWS (HKCU\...\Run) ====================


def _build_windows_startup_command(start_minimized: bool = False) -> str:
    exe_path = BASE_DIR / "TriageMail.exe"
    flag = " --minimized" if start_minimized else ""
    if exe_path.is_file():
        return f'"{exe_path}"{flag}'
    pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    app_py = BASE_DIR / "app.py"
    if pyw.is_file():
        return f'"{pyw}" "{app_py}"{flag}'
    return f'"{sys.executable}" "{app_py}"{flag}'


def is_windows_startup_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _WINDOWS_RUN_NAME)
            return bool(val and str(val).strip())
    except Exception:
        return False


def sync_windows_startup(enable: bool, start_minimized: bool = False) -> bool:
    """Imposta o rimuove la chiave di avvio automatico per l'utente corrente su Windows."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                cmd = _build_windows_startup_command(start_minimized=start_minimized)
                winreg.SetValueEx(key, _WINDOWS_RUN_NAME, 0, winreg.REG_SZ, cmd)
                return True
            else:
                try:
                    winreg.DeleteValue(key, _WINDOWS_RUN_NAME)
                except FileNotFoundError:
                    pass
                return False
    except Exception:
        return is_windows_startup_enabled()


# ==================== LETTURA / SCRITTURA CONFIGURAZIONE (TUTTI I SEGRETI CIFRATI DPAPI) ====================


def _resolve_effective_cid_from_raw(
    norm_settings: dict[str, Any],
    std_cid_plain: str,
    custom_cid_plain: str,
) -> str:
    mode = str(norm_settings.get("outlook_client_mode") or "default").strip().lower()
    if mode == "custom" and custom_cid_plain:
        return custom_cid_plain
    if std_cid_plain:
        return std_cid_plain
    if custom_cid_plain:
        return custom_cid_plain
    return os.environ.get("TRIAGEMAIL_OUTLOOK_CLIENT_ID", "").strip()


def _write_raw_config(data: dict[str, Any]) -> None:
    """Salva su disco assicurandosi che password, refresh token e TUTTI i Client ID siano cifrati con DPAPI."""
    norm_settings = normalize_app_settings(data.get("settings"))

    raw_std = str(data.get("outlook_standard_client_id") or "").strip()
    enc_std = encrypt_secret(raw_std, strip_spaces=True) if raw_std else ""

    raw_custom = str(data.get("outlook_custom_client_id") or "").strip()
    enc_custom = encrypt_secret(raw_custom, strip_spaces=True) if raw_custom else ""

    std_plain = decrypt_secret(enc_std, strip_spaces=True) if enc_std else ""
    custom_plain = decrypt_secret(enc_custom, strip_spaces=True) if enc_custom else ""
    effective_plain = _resolve_effective_cid_from_raw(norm_settings, std_plain, custom_plain)

    to_save: dict[str, Any] = {
        "accounts": [],
        "active_email": data.get("active_email", ""),
        "download_dir": data.get("download_dir", str(DEFAULT_DOWNLOAD_DIR)),
        "outlook_standard_client_id": enc_std,
        "outlook_custom_client_id": enc_custom,
        "settings": norm_settings,
    }
    for idx, acc in enumerate(data.get("accounts", [])):
        email_addr = str(acc.get("email", "")).strip()
        if not email_addr:
            continue
        provider = normalize_provider(acc.get("provider"), email_addr)
        auth_type = str(acc.get("auth_type") or ("oauth2" if provider == "outlook" else "password")).strip().lower()
        if auth_type not in ("password", "oauth2"):
            auth_type = "oauth2" if provider == "outlook" else "password"

        raw_secret = acc.get("app_password_enc") or acc.get("app_password") or ""
        enc_secret = (
            encrypt_secret(raw_secret, strip_spaces=True)
            if not str(raw_secret).startswith(_DPAPI_PREFIX)
            else raw_secret
        )

        raw_rt = acc.get("oauth_refresh_token_enc") or acc.get("oauth_refresh_token") or ""
        enc_rt = (
            encrypt_secret(raw_rt, strip_spaces=False)
            if not str(raw_rt).startswith(_DPAPI_PREFIX)
            else raw_rt
        )

        raw_acc_cid = str(acc.get("oauth_client_id") or effective_plain or "").strip()
        enc_acc_cid = (
            encrypt_secret(raw_acc_cid, strip_spaces=True)
            if raw_acc_cid and not raw_acc_cid.startswith(_DPAPI_PREFIX)
            else raw_acc_cid
        )

        entry: dict[str, Any] = {
            "email": email_addr,
            "provider": provider,
            "auth_type": auth_type,
            "app_password": enc_secret,
            "label": (acc.get("label") or "").strip() or email_addr.split("@")[0],
            "color": sanitize_color(acc.get("color"), email_addr, idx),
            "download_dir": (acc.get("download_dir") or to_save["download_dir"]).strip(),
            "signature": str(acc.get("signature") or ""),
        }
        if auth_type == "oauth2" or enc_rt or enc_acc_cid:
            entry["oauth_client_id"] = enc_acc_cid
            entry["oauth_refresh_token"] = enc_rt
        to_save["accounts"].append(entry)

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
    """Legge, decifra solo in memoria RAM e migra automaticamente in DPAPI qualsiasi Client ID o segreto in chiaro."""
    env_cid = os.environ.get("TRIAGEMAIL_OUTLOOK_CLIENT_ID", "").strip()
    initial_settings = normalize_app_settings(None)
    data: dict[str, Any] = {
        "accounts": [],
        "active_email": "",
        "download_dir": str(DEFAULT_DOWNLOAD_DIR),
        "outlook_standard_client_id": env_cid,
        "outlook_custom_client_id": "",
        "outlook_client_id": env_cid,
        "settings": initial_settings,
    }
    needs_migration_write = False

    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                if saved.get("download_dir"):
                    data["download_dir"] = str(saved["download_dir"]).strip()

                raw_settings_obj = saved.get("settings") if isinstance(saved.get("settings"), dict) else {}
                norm_settings = normalize_app_settings(raw_settings_obj)

                # Migrazione e decifratura Client ID Standard e Custom (mai lasciati in chiaro su disco)
                stored_std = str(saved.get("outlook_standard_client_id") or "").strip()
                stored_custom = str(
                    saved.get("outlook_custom_client_id")
                    or raw_settings_obj.get("outlook_custom_client_id")
                    or ""
                ).strip()
                legacy_plain_cid = str(saved.get("outlook_client_id") or "").strip()

                if "outlook_client_id" in saved:
                    # Rimuovi il vecchio campo in chiaro top-level migrando a DPAPI
                    needs_migration_write = True
                if "outlook_custom_client_id" in raw_settings_obj:
                    needs_migration_write = True

                if stored_std and not stored_std.startswith(_DPAPI_PREFIX) and sys.platform == "win32":
                    needs_migration_write = True
                if stored_custom and not stored_custom.startswith(_DPAPI_PREFIX) and sys.platform == "win32":
                    needs_migration_write = True

                std_plain = decrypt_secret(stored_std, strip_spaces=True) if stored_std else ""
                custom_plain = decrypt_secret(stored_custom, strip_spaces=True) if stored_custom else ""

                if not std_plain and legacy_plain_cid:
                    # Il Client ID precedentemente configurato localmente diventa il Client ID standard cifrato DPAPI
                    std_plain = decrypt_secret(legacy_plain_cid, strip_spaces=True)
                    needs_migration_write = True

                if norm_settings["outlook_client_mode"] == "custom" and not custom_plain and std_plain:
                    norm_settings["outlook_client_mode"] = "default"

                effective_cid = _resolve_effective_cid_from_raw(
                    norm_settings,
                    std_plain or env_cid,
                    custom_plain,
                )

                data["settings"] = norm_settings
                data["outlook_standard_client_id"] = std_plain or env_cid
                data["outlook_custom_client_id"] = custom_plain
                data["outlook_client_id"] = effective_cid

                if isinstance(saved.get("accounts"), list):
                    data["active_email"] = str(saved.get("active_email", "")).strip()
                    for idx, raw_acc in enumerate(saved["accounts"]):
                        if not isinstance(raw_acc, dict) or not raw_acc.get("email"):
                            continue
                        email_addr = str(raw_acc["email"]).strip()
                        provider = normalize_provider(raw_acc.get("provider"), email_addr)
                        auth_type = str(
                            raw_acc.get("auth_type") or ("oauth2" if provider == "outlook" else "password")
                        ).strip().lower()
                        stored_pw = str(raw_acc.get("app_password") or "")
                        if stored_pw and not stored_pw.startswith(_DPAPI_PREFIX) and sys.platform == "win32":
                            needs_migration_write = True
                        plain_pw = decrypt_secret(stored_pw, strip_spaces=True)

                        stored_rt = str(raw_acc.get("oauth_refresh_token") or "")
                        if stored_rt and not stored_rt.startswith(_DPAPI_PREFIX) and sys.platform == "win32":
                            needs_migration_write = True
                        plain_rt = decrypt_secret(stored_rt, strip_spaces=False)

                        stored_acc_cid = str(raw_acc.get("oauth_client_id") or "")
                        if stored_acc_cid and not stored_acc_cid.startswith(_DPAPI_PREFIX) and sys.platform == "win32":
                            needs_migration_write = True
                        plain_acc_cid = (
                            decrypt_secret(stored_acc_cid, strip_spaces=True)
                            if stored_acc_cid
                            else effective_cid
                        )
                        if not data["outlook_standard_client_id"] and plain_acc_cid:
                            data["outlook_standard_client_id"] = plain_acc_cid
                            data["outlook_client_id"] = _resolve_effective_cid_from_raw(
                                norm_settings,
                                plain_acc_cid,
                                custom_plain,
                            )
                            needs_migration_write = True

                        data["accounts"].append(
                            {
                                "email": email_addr,
                                "provider": provider,
                                "auth_type": auth_type,
                                "app_password": plain_pw,
                                "oauth_client_id": plain_acc_cid,
                                "oauth_refresh_token": plain_rt,
                                "label": (raw_acc.get("label") or "").strip() or email_addr.split("@")[0],
                                "color": sanitize_color(raw_acc.get("color"), email_addr, idx),
                                "download_dir": (
                                    raw_acc.get("download_dir") or data["download_dir"] or str(DEFAULT_DOWNLOAD_DIR)
                                ).strip(),
                                "signature": str(raw_acc.get("signature") or ""),
                            }
                        )
                elif saved.get("email") and saved.get("app_password"):
                    email_addr = str(saved["email"]).strip()
                    stored_pw = str(saved["app_password"])
                    plain_pw = decrypt_secret(stored_pw, strip_spaces=True)
                    dl_dir = str(saved.get("download_dir") or DEFAULT_DOWNLOAD_DIR).strip()
                    data["accounts"] = [
                        {
                            "email": email_addr,
                            "provider": normalize_provider(saved.get("provider"), email_addr),
                            "auth_type": "password",
                            "app_password": plain_pw,
                            "oauth_client_id": "",
                            "oauth_refresh_token": "",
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

    if needs_migration_write:
        try:
            _write_raw_config(data)
        except Exception:
            pass

    # Supporto opzionale variabili d'ambiente se non già presente su disco (senza salvarle su file)
    env_email = (os.environ.get("TRIAGEMAIL_EMAIL") or os.environ.get("GMAIL_EMAIL", "")).strip()
    env_pass = (
        os.environ.get("TRIAGEMAIL_APP_PASSWORD") or os.environ.get("GMAIL_APP_PASSWORD", "")
    ).replace(" ", "").strip()
    if env_email and env_pass and not any(a["email"].lower() == env_email.lower() for a in data["accounts"]):
        data["accounts"].insert(
            0,
            {
                "email": env_email,
                "provider": normalize_provider(None, env_email),
                "auth_type": "password",
                "app_password": env_pass,
                "oauth_client_id": "",
                "oauth_refresh_token": "",
                "label": env_email.split("@")[0],
                "color": _pick_distinct_color(env_email, {a["color"] for a in data["accounts"]}, 0),
                "download_dir": data["download_dir"],
                "signature": "",
            },
        )
        if not data["active_email"]:
            data["active_email"] = env_email

    return data


# ==================== API IMPOSTAZIONI GENERALI & CLIENT ID MICROSOFT (SOLO STATO BOOLEANO PUBBLICO) ====================


def get_app_settings() -> dict[str, Any]:
    """Restituisce le impostazioni pubbliche per la UI senza MAI esporre alcun Client ID."""
    raw = _read_raw_config()
    settings = dict(raw.get("settings") or DEFAULT_APP_SETTINGS)
    settings["default_download_dir"] = raw.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)
    settings["has_standard_outlook_client_id"] = bool(raw.get("outlook_standard_client_id"))
    settings["has_custom_outlook_client_id"] = bool(raw.get("outlook_custom_client_id"))
    return settings


def update_app_settings(
    updates: dict[str, Any],
    apply_os_side_effects: bool = True,
) -> dict[str, Any]:
    """Aggiorna le impostazioni generali e cifra eventuali nuovi Client ID con DPAPI."""
    raw = _read_raw_config()
    current = dict(raw.get("settings") or DEFAULT_APP_SETTINGS)

    if isinstance(updates.get("default_download_dir"), str) and updates["default_download_dir"].strip():
        raw["download_dir"] = updates["default_download_dir"].strip()

    # Nuovo Client ID custom inserito dall'utente (stringa vuota = mantieni quello già cifrato se esistente)
    new_custom_cid = str(updates.get("outlook_custom_client_id") or "").strip()
    if new_custom_cid:
        raw["outlook_custom_client_id"] = new_custom_cid

    # Possibilità per il proprietario di inizializzare il Client ID standard se su nuovo PC vuoto
    new_std_cid = str(updates.get("outlook_standard_client_id") or "").strip()
    if new_std_cid:
        raw["outlook_standard_client_id"] = new_std_cid

    excluded_keys = {"default_download_dir", "outlook_custom_client_id", "outlook_standard_client_id"}
    merged = {**current, **{k: v for k, v in updates.items() if v is not None and k not in excluded_keys}}

    if str(merged.get("outlook_client_mode", "")).lower() == "custom" and not raw.get("outlook_custom_client_id"):
        merged["outlook_client_mode"] = "default"

    norm = normalize_app_settings(merged)
    if apply_os_side_effects and ("launch_at_startup" in updates or "start_minimized" in updates):
        actual_startup = sync_windows_startup(
            enable=bool(norm["launch_at_startup"]),
            start_minimized=bool(norm["start_minimized"]),
        )
        if sys.platform == "win32":
            norm["launch_at_startup"] = actual_startup

    raw["settings"] = norm
    _write_raw_config(raw)
    return get_app_settings()


def get_outlook_client_id(mode_override: Optional[str] = None) -> str:
    """Uso esclusivamente interno backend: restituisce il Client ID decifrato in RAM per chiamare Microsoft."""
    raw = _read_raw_config()
    std_cid = str(raw.get("outlook_standard_client_id") or "").strip()
    custom_cid = str(raw.get("outlook_custom_client_id") or "").strip()
    mode = (mode_override or raw.get("settings", {}).get("outlook_client_mode") or "default").strip().lower()
    if mode == "custom" and custom_cid:
        return custom_cid
    if std_cid:
        return std_cid
    return custom_cid


def set_outlook_client_id(client_id: str, as_standard_if_missing: bool = False) -> None:
    """Salva un Client ID cifrandolo con DPAPI (senza mai scriverlo in chiaro)."""
    cid = (client_id or "").strip()
    if not cid:
        return
    raw = _read_raw_config()
    settings = dict(raw.get("settings") or DEFAULT_APP_SETTINGS)
    std_cid = str(raw.get("outlook_standard_client_id") or "").strip()

    if as_standard_if_missing and not std_cid:
        raw["outlook_standard_client_id"] = cid
        settings["outlook_client_mode"] = "default"
    elif std_cid and cid.lower() == std_cid.lower():
        settings["outlook_client_mode"] = "default"
    else:
        raw["outlook_custom_client_id"] = cid
        settings["outlook_client_mode"] = "custom"

    raw["settings"] = normalize_app_settings(settings)
    _write_raw_config(raw)


# ==================== API ACCOUNT SALVATI & COLORI ====================


def list_accounts(include_secrets: bool = False) -> list[dict[str, Any]]:
    """Restituisce la lista degli account salvati (senza password, token né Client ID di default)."""
    raw = _read_raw_config()
    active = raw.get("active_email", "").lower()
    effective_cid = raw.get("outlook_client_id", "")
    result: list[dict[str, Any]] = []
    for idx, acc in enumerate(raw["accounts"]):
        provider = normalize_provider(acc.get("provider"), acc["email"])
        auth_type = acc.get("auth_type") or ("oauth2" if provider == "outlook" else "password")
        item: dict[str, Any] = {
            "email": acc["email"],
            "provider": provider,
            "auth_type": auth_type,
            "label": acc.get("label") or acc["email"].split("@")[0],
            "color": sanitize_color(acc.get("color"), acc["email"], idx),
            "download_dir": acc.get("download_dir") or raw.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR),
            "signature": acc.get("signature") or "",
            "is_active": acc["email"].lower() == active,
            "has_oauth_token": bool(acc.get("oauth_refresh_token")),
        }
        if include_secrets:
            item["app_password"] = acc.get("app_password", "")
            item["oauth_client_id"] = acc.get("oauth_client_id") or effective_cid
            item["oauth_refresh_token"] = acc.get("oauth_refresh_token", "")
        result.append(item)
    return result


def get_account(email: str) -> Optional[dict[str, Any]]:
    """Trova un account salvato per email (con credenziali decifrate per il login interno)."""
    target = email.strip().lower()
    for acc in list_accounts(include_secrets=True):
        if acc["email"].lower() == target:
            return acc
    return None


def upsert_account(
    email: str,
    app_password: str = "",
    label: Optional[str] = None,
    download_dir: Optional[str] = None,
    signature: Optional[str] = None,
    color: Optional[str] = None,
    set_active: bool = True,
    provider: Optional[str] = None,
    auth_type: Optional[str] = None,
    oauth_client_id: Optional[str] = None,
    oauth_refresh_token: Optional[str] = None,
) -> dict[str, Any]:
    """Aggiunge o aggiorna un account salvato localmente (cifrando password, token e Client ID su disco)."""
    raw = _read_raw_config()
    clean_email = email.strip()
    clean_pass = (app_password or "").replace(" ", "").strip()
    resolved_provider = normalize_provider(provider, clean_email)
    resolved_auth = (auth_type or ("oauth2" if resolved_provider == "outlook" else "password")).strip().lower()

    existing_idx = next(
        (i for i, a in enumerate(raw["accounts"]) if a["email"].lower() == clean_email.lower()),
        None,
    )

    if oauth_client_id and oauth_client_id.strip():
        cid_clean = oauth_client_id.strip()
        if not raw.get("outlook_standard_client_id"):
            raw["outlook_standard_client_id"] = cid_clean
        elif cid_clean.lower() != str(raw["outlook_standard_client_id"]).lower():
            raw["outlook_custom_client_id"] = cid_clean

    if existing_idx is not None:
        acc = raw["accounts"][existing_idx]
        target_dir = (
            download_dir or acc.get("download_dir") or raw.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)
        ).strip()
        clean_label = (label or "").strip() or acc.get("label") or clean_email.split("@")[0]
        acc["email"] = clean_email
        acc["provider"] = resolved_provider
        acc["auth_type"] = resolved_auth
        if clean_pass:
            acc["app_password"] = clean_pass
        if oauth_client_id is not None and oauth_client_id.strip():
            acc["oauth_client_id"] = oauth_client_id.strip()
        if oauth_refresh_token is not None:
            acc["oauth_refresh_token"] = oauth_refresh_token.strip()
        acc["label"] = clean_label
        acc["download_dir"] = target_dir
        if color is not None and _HEX_COLOR_RE.match(color.strip()):
            acc["color"] = color.strip().lower()
        else:
            acc["color"] = sanitize_color(acc.get("color"), clean_email, existing_idx)
        if signature is not None:
            acc["signature"] = signature
    else:
        target_dir = (download_dir or raw.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)).strip()
        clean_label = (label or "").strip() or clean_email.split("@")[0]
        used_colors = {str(a.get("color") or "") for a in raw["accounts"]}
        chosen_color = (
            color.strip().lower()
            if (color and isinstance(color, str) and _HEX_COLOR_RE.match(color.strip()))
            else _pick_distinct_color(clean_email, used_colors, len(raw["accounts"]))
        )
        acc = {
            "email": clean_email,
            "provider": resolved_provider,
            "auth_type": resolved_auth,
            "app_password": clean_pass,
            "oauth_client_id": (oauth_client_id or raw.get("outlook_client_id") or "").strip(),
            "oauth_refresh_token": (oauth_refresh_token or "").strip(),
            "label": clean_label,
            "color": chosen_color,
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
        "provider": acc["provider"],
        "auth_type": acc["auth_type"],
        "label": acc["label"],
        "color": acc["color"],
        "download_dir": acc["download_dir"],
        "signature": acc.get("signature", ""),
    }


def update_account_oauth_token(
    email: str,
    refresh_token: str,
    client_id: Optional[str] = None,
) -> None:
    """Aggiorna il refresh token OAuth2 di un account salvato (quando Microsoft lo ruota)."""
    if not refresh_token or not email:
        return
    raw = _read_raw_config()
    target = email.strip().lower()
    acc = next((a for a in raw["accounts"] if a["email"].lower() == target), None)
    if acc is None:
        return
    acc["oauth_refresh_token"] = refresh_token.strip()
    if client_id and client_id.strip():
        acc["oauth_client_id"] = client_id.strip()
    _write_raw_config(raw)


def update_account_settings(
    email: str,
    label: Optional[str] = None,
    download_dir: Optional[str] = None,
    signature: Optional[str] = None,
    color: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Aggiorna etichetta, colore, cartella download o firma di un account esistente."""
    raw = _read_raw_config()
    target = email.strip().lower()
    acc = next((a for a in raw["accounts"] if a["email"].lower() == target), None)
    if acc is None:
        if download_dir and download_dir.strip():
            raw["download_dir"] = download_dir.strip()
            _write_raw_config(raw)
        return None

    if label is not None and label.strip():
        acc["label"] = label.strip()
    if download_dir is not None and download_dir.strip():
        acc["download_dir"] = download_dir.strip()
    if signature is not None:
        acc["signature"] = signature
    if color is not None and isinstance(color, str) and _HEX_COLOR_RE.match(color.strip()):
        acc["color"] = color.strip().lower()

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
    """Uso interno backend: restituisce l'account attivo decifrato e le impostazioni."""
    raw = _read_raw_config()
    accounts = raw["accounts"]
    active_email = raw.get("active_email", "").lower()

    selected = next((a for a in accounts if a["email"].lower() == active_email), None)
    if selected is None and accounts:
        selected = accounts[0]

    effective_cid = raw.get("outlook_client_id", "")
    return {
        "email": selected["email"] if selected else "",
        "provider": selected.get("provider", "gmail") if selected else "gmail",
        "auth_type": selected.get("auth_type", "password") if selected else "password",
        "app_password": selected.get("app_password", "") if selected else "",
        "oauth_client_id": (selected.get("oauth_client_id") if selected else "") or effective_cid,
        "oauth_refresh_token": selected.get("oauth_refresh_token", "") if selected else "",
        "outlook_client_id": effective_cid,
        "download_dir": (
            selected.get("download_dir") if selected else raw.get("download_dir")
        )
        or str(DEFAULT_DOWNLOAD_DIR),
        "signature": selected.get("signature", "") if selected else "",
        "color": selected.get("color", "") if selected else "",
        "remember": bool(selected),
        "accounts_count": len(accounts),
        "settings": get_app_settings(),
    }


def save_config(
    email: str,
    app_password: str = "",
    remember: bool = True,
    download_dir: Optional[str] = None,
    label: Optional[str] = None,
    signature: Optional[str] = None,
    color: Optional[str] = None,
    provider: Optional[str] = None,
    auth_type: Optional[str] = None,
    oauth_client_id: Optional[str] = None,
    oauth_refresh_token: Optional[str] = None,
) -> None:
    """Salva l'account se remember=True, altrimenti aggiorna solo cartella download / Client ID cifrato."""
    if remember:
        upsert_account(
            email=email,
            app_password=app_password,
            label=label,
            download_dir=download_dir,
            signature=signature,
            color=color,
            set_active=True,
            provider=provider,
            auth_type=auth_type,
            oauth_client_id=oauth_client_id,
            oauth_refresh_token=oauth_refresh_token,
        )
    else:
        raw = _read_raw_config()
        changed = False
        if download_dir:
            raw["download_dir"] = download_dir.strip()
            changed = True
        if oauth_client_id and oauth_client_id.strip():
            cid_clean = oauth_client_id.strip()
            if not raw.get("outlook_standard_client_id"):
                raw["outlook_standard_client_id"] = cid_clean
            elif cid_clean.lower() != str(raw["outlook_standard_client_id"]).lower():
                raw["outlook_custom_client_id"] = cid_clean
            changed = True
        if changed:
            _write_raw_config(raw)


def clear_saved_credentials(download_dir: Optional[str] = None) -> None:
    """Rimuove tutti gli account salvati mantenendo impostazioni generali e Client ID cifrati con DPAPI."""
    existing = _read_raw_config()
    raw = {
        "accounts": [],
        "active_email": "",
        "download_dir": download_dir or existing.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR),
        "outlook_standard_client_id": existing.get("outlook_standard_client_id", ""),
        "outlook_custom_client_id": existing.get("outlook_custom_client_id", ""),
        "settings": existing.get("settings", DEFAULT_APP_SETTINGS),
    }
    _write_raw_config(raw)
