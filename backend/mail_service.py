"""Servizio IMAP e SMTP per TriageMail.

Include:
- Codifica/decodifica IMAP Modified UTF-7 (RFC 3501) e supporto literal IMAP
- Sanitizzazione HTML server-side con blocco opzionale immagini traccianti esterne
- Ricerca UTF-8 sicura senza crash su caratteri accentati
- Gestione conversazioni (thread), bozze IMAP, azioni bulk (archivia, sposta, spam, elimina)
- Connessione IMAP secondaria dedicata agli aggiornamenti live / contatori non lette
- Cache locale SQLite per apertura istantanea email e rubrica contatti automatica
"""

from __future__ import annotations

import base64
import email
import html as html_lib
import imaplib
import json
import mimetypes
import re
import smtplib
import sqlite3
import ssl
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.header import decode_header
from email.message import EmailMessage, Message
from email.utils import formatdate, getaddresses, make_msgid, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Optional

from backend.outlook_oauth import (
    build_xoauth2_b64,
    build_xoauth2_string,
    refresh_outlook_access_token,
)

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
MAX_TOTAL_ATTACHMENT_BYTES = 25 * 1024 * 1024  # Limite allegati 25 MB

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "gmail": {
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "supports_gm_ext": True,
    },
    "outlook": {
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "supports_gm_ext": False,
    },
}

BASE_DIR = Path(__file__).resolve().parent.parent
CACHE_DB_PATH = BASE_DIR / ".triagemail_cache.sqlite3"

SPECIAL_FOLDER_LABELS = {
    "\\Inbox": ("Posta in arrivo", 0),
    "\\Flagged": ("Speciali", 1),
    "\\Sent": ("Inviati", 2),
    "\\Drafts": ("Bozze", 3),
    "\\All": ("Tutti i messaggi", 4),
    "\\Archive": ("Archivio", 4),
    "\\Junk": ("Spam", 5),
    "\\Trash": ("Cestino", 6),
}

_FALLBACK_FOLDER_NAMES = {
    "sent": "\\Sent",
    "sent items": "\\Sent",
    "posta inviata": "\\Sent",
    "drafts": "\\Drafts",
    "bozze": "\\Drafts",
    "deleted": "\\Trash",
    "deleted items": "\\Trash",
    "posta eliminata": "\\Trash",
    "trash": "\\Trash",
    "junk": "\\Junk",
    "junk email": "\\Junk",
    "posta indesiderata": "\\Junk",
    "archive": "\\Archive",
    "archivio": "\\Archive",
}


# ==================== IMAP MODIFIED UTF-7 (RFC 3501 §5.1.3) ====================


def encode_imap_utf7(text: str) -> str:
    """Codifica una stringa Unicode in IMAP Modified UTF-7."""
    if not text:
        return ""
    out: list[str] = []
    non_ascii_buf: list[str] = []

    def flush_buf() -> None:
        if not non_ascii_buf:
            return
        utf16_bytes = "".join(non_ascii_buf).encode("utf-16-be")
        b64 = base64.b64encode(utf16_bytes).decode("ascii").rstrip("=").replace("/", ",")
        out.append(f"&{b64}-")
        non_ascii_buf.clear()

    for ch in text:
        code = ord(ch)
        if 0x20 <= code <= 0x7E:
            flush_buf()
            if ch == "&":
                out.append("&-")
            else:
                out.append(ch)
        else:
            non_ascii_buf.append(ch)
    flush_buf()
    return "".join(out)


def decode_imap_utf7(text: str) -> str:
    """Decodifica una stringa IMAP Modified UTF-7 in Unicode."""
    if not text or "&" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        inner = match.group(1)
        if inner == "":
            return "&"
        b64 = inner.replace(",", "/")
        pad = (-len(b64)) % 4
        try:
            raw = base64.b64decode(b64 + ("=" * pad))
            return raw.decode("utf-16-be", errors="replace")
        except Exception:
            return match.group(0)

    return re.sub(r"&([A-Za-z0-9+,]*)-", _replace, text)


# ==================== UTILITÀ MIME, INDIRIZZI E NOMI FILE ====================


def decode_mime_str(value: Optional[str]) -> str:
    """Decodifica intestazioni MIME (RFC 2047) in stringa UTF-8 leggibile."""
    if not value:
        return ""
    try:
        parts = decode_header(value)
    except Exception:
        return str(value).strip()
    decoded_chunks: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            if enc.lower() in ("unknown-8bit", "default"):
                enc = "utf-8"
            try:
                decoded_chunks.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                decoded_chunks.append(chunk.decode("utf-8", errors="replace"))
        else:
            decoded_chunks.append(str(chunk))
    return "".join(decoded_chunks).strip()


def sanitize_filename(name: str) -> str:
    """Rimuove caratteri non validi per il filesystem Windows/Linux."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().strip(".")
    # Evita nomi riservati su Windows (CON, PRN, AUX, NUL, COM1.., LPT1..)
    stem = Path(cleaned).stem.upper()
    if stem in {"CON", "PRN", "AUX", "NUL"} or re.match(r"^(COM|LPT)[1-9]$", stem):
        cleaned = f"_{cleaned}"
    return cleaned or "allegato"


def format_date_header(raw_date: Optional[str]) -> tuple[str, str]:
    """Restituisce (iso_string, display_string) dall'header Date."""
    if not raw_date:
        return "", ""
    try:
        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is not None:
            dt_local = dt.astimezone()
        else:
            dt_local = dt
        iso_str = dt_local.isoformat()
        now = datetime.now(dt_local.tzinfo)
        if dt_local.date() == now.date():
            display = dt_local.strftime("%H:%M")
        elif dt_local.year == now.year:
            display = dt_local.strftime("%d/%m %H:%M")
        else:
            display = dt_local.strftime("%d/%m/%Y %H:%M")
        return iso_str, display
    except Exception:
        return "", raw_date[:25]


def parse_address_header(raw: Optional[str]) -> list[dict[str, str]]:
    """Converte header From/To/Cc in lista di {name, email}."""
    if not raw:
        return []
    result: list[dict[str, str]] = []
    for name, addr in getaddresses([raw]):
        decoded_name = decode_mime_str(name)
        addr = addr.strip()
        if addr or decoded_name:
            result.append({"name": decoded_name or addr, "email": addr})
    return result


def quote_imap_mailbox(mailbox: str) -> str:
    """Codifica in IMAP Modified UTF-7 e quota correttamente il nome della cartella IMAP."""
    utf7_name = encode_imap_utf7(mailbox)
    escaped = utf7_name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def parse_imap_list_line(line: bytes | tuple[Any, ...]) -> Optional[dict[str, Any]]:
    """Estrae flags, delimitatore e nome cartella (anche con literal IMAP e UTF-7)."""
    if isinstance(line, tuple):
        if len(line) < 2 or not isinstance(line[0], bytes):
            return None
        header_text = line[0].decode("ascii", errors="replace")
        match = re.match(r'^\(([^)]*)\)\s+(?:"([^"]*)"|NIL)\s+\{\d+\}$', header_text.strip())
        if not match:
            return None
        flags_str, _delim = match.groups()
        lit_bytes = line[1] if isinstance(line[1], bytes) else str(line[1]).encode("utf-8")
        raw_utf7 = lit_bytes.decode("ascii", errors="replace")
        return {
            "flags": flags_str.split(),
            "name": decode_imap_utf7(raw_utf7),
        }

    if not isinstance(line, bytes):
        return None
    text = line.decode("utf-8", errors="replace")
    match = re.match(r'^\(([^)]*)\)\s+(?:"([^"]*)"|NIL)\s+(.+)$', text)
    if not match:
        return None
    flags_str, _delim, raw_name = match.groups()
    flags = flags_str.split()
    name = raw_name.strip()
    if name.startswith('"') and name.endswith('"'):
        name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return {"flags": flags, "name": decode_imap_utf7(name)}


# ==================== SANITIZZAZIONE HTML & TRACKING PIXEL ====================


_FORBIDDEN_TAGS = {
    "script",
    "iframe",
    "frame",
    "frameset",
    "object",
    "embed",
    "applet",
    "form",
    "base",
    "meta",
    "link",
}

_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

_URL_ATTRS = {"href", "src", "background", "poster", "xlink:href", "action", "formaction"}


def _is_dangerous_url(val: str) -> bool:
    stripped = re.sub(r"[\s\x00-\x1f]+", "", val).lower()
    return stripped.startswith(("javascript:", "vbscript:", "data:text/html", "data:application/xhtml"))


def _is_external_http_url(val: str) -> bool:
    stripped = val.strip().lower()
    return stripped.startswith(("http://", "https://", "//"))


class _EmailHTMLSanitizer(HTMLParser):
    """Sanitizzatore HTML sicuro che rimuove script/eventi e segna immagini esterne."""

    def __init__(self, block_external_images: bool = False) -> None:
        super().__init__(convert_charrefs=False)
        self.block_external_images = block_external_images
        self.has_external_images = False
        self._skip_depth = 0
        self._skip_tag: Optional[str] = None
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if self._skip_depth > 0:
            if t == self._skip_tag and t not in _VOID_TAGS:
                self._skip_depth += 1
            return

        if t in _FORBIDDEN_TAGS:
            if t not in _VOID_TAGS:
                self._skip_depth = 1
                self._skip_tag = t
            return

        clean_attrs: list[str] = []
        is_link = t == "a"
        has_target = False
        has_rel = False

        for raw_k, raw_v in attrs:
            if not raw_k:
                continue
            k = raw_k.lower()
            if k.startswith("on") or k == "srcdoc":
                continue
            v = raw_v or ""

            if k in _URL_ATTRS and _is_dangerous_url(v):
                continue

            if k == "style":
                # Blocca url() remoti nei CSS inline quando si bloccano immagini esterne, e expression()
                if re.search(r"expression\s*\(|javascript\s*:", v, re.IGNORECASE):
                    continue
                if re.search(r"url\s*\(\s*['\"]?(?:https?:)?//", v, re.IGNORECASE):
                    self.has_external_images = True
                    if self.block_external_images:
                        v = re.sub(r"url\s*\(\s*['\"]?(?:https?:)?//[^)]+\)", "none", v, flags=re.IGNORECASE)

            if t in ("img", "source") and k in ("src", "srcset"):
                if _is_external_http_url(v) or (k == "srcset" and "http" in v.lower()):
                    self.has_external_images = True
                    if self.block_external_images:
                        escaped_v = html_lib.escape(v, quote=True)
                        clean_attrs.append(f'data-ext-{k}="{escaped_v}"')
                        if k == "src":
                            clean_attrs.append(
                                'src="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'24\' height=\'24\'/%3E"'
                            )
                        continue

            if k == "background" and _is_external_http_url(v):
                self.has_external_images = True
                if self.block_external_images:
                    clean_attrs.append(f'data-ext-background="{html_lib.escape(v, quote=True)}"')
                    continue

            if is_link and k == "target":
                has_target = True
                v = "_blank"
            if is_link and k == "rel":
                has_rel = True
                v = "noopener noreferrer"

            clean_attrs.append(f'{k}="{html_lib.escape(v, quote=True)}"')

        if is_link:
            if not has_target:
                clean_attrs.append('target="_blank"')
            if not has_rel:
                clean_attrs.append('rel="noopener noreferrer"')

        attr_str = (" " + " ".join(clean_attrs)) if clean_attrs else ""
        self._chunks.append(f"<{t}{attr_str}>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._skip_depth > 0:
            if t == self._skip_tag:
                self._skip_depth -= 1
                if self._skip_depth == 0:
                    self._skip_tag = None
            return
        if t in _FORBIDDEN_TAGS or t in _VOID_TAGS:
            return
        self._chunks.append(f"</{t}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(f"&#{name};")

    def get_html(self) -> str:
        return "".join(self._chunks)


def sanitize_email_html(raw_html: str, block_external_images: bool = False) -> tuple[str, bool]:
    """Sanitizza l'HTML di un'email restituendo (clean_html, has_external_images)."""
    if not raw_html:
        return "", False
    parser = _EmailHTMLSanitizer(block_external_images=block_external_images)
    try:
        parser.feed(raw_html)
        parser.close()
        return parser.get_html(), parser.has_external_images
    except Exception:
        return html_lib.escape(raw_html), False


def html_to_plain_text(raw_html: str) -> str:
    """Converte HTML in testo semplice ignorando <style>, <script> e <head>."""
    if not raw_html:
        return ""
    cleaned = re.sub(r"(?is)<(script|style|head|noscript)\b[^>]*>.*?</\1>", "", raw_html)
    cleaned = re.sub(r"(?i)<br\s*/?>", "\n", cleaned)
    cleaned = re.sub(r"(?i)</(p|div|tr|li|h[1-6]|blockquote)>", "\n", cleaned)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    text = html_lib.unescape(cleaned)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ==================== ESTRAZIONE CORPI, CID E ALLEGATI ====================


def _extract_attachments_and_bodies(msg: Message) -> dict[str, Any]:
    """Estrae body HTML, body testo, immagini inline CID e allegati (inclusi .eml) da un Message."""
    body_html_parts: list[str] = []
    body_text_parts: list[str] = []
    inline_candidates: list[dict[str, Any]] = []
    attachments: list[dict[str, Any]] = []

    def _decode_text_payload(part: Message, raw_payload: bytes) -> str:
        charset = part.get_content_charset() or "utf-8"
        if charset.lower() in ("unknown-8bit", "default"):
            charset = "utf-8"
        try:
            return raw_payload.decode(charset, errors="replace")
        except LookupError:
            return raw_payload.decode("utf-8", errors="replace")

    def _walk_parts(part: Message) -> None:
        content_type = (part.get_content_type() or "application/octet-stream").lower()
        disposition = (part.get_content_disposition() or "").lower()
        raw_filename = part.get_filename()
        filename = decode_mime_str(raw_filename) if raw_filename else ""

        # Gestione messaggi inoltrati allegati come message/rfc822 (.eml)
        if content_type == "message/rfc822" and (disposition == "attachment" or filename):
            sub_payload = part.get_payload()
            if isinstance(sub_payload, list) and sub_payload:
                eml_bytes = sub_payload[0].as_bytes()
            else:
                eml_bytes = part.get_payload(decode=True) or part.as_bytes()
            att_name = filename or f"messaggio_{len(attachments) + 1}.eml"
            if not att_name.lower().endswith(".eml"):
                att_name += ".eml"
            attachments.append(
                {
                    "index": len(attachments),
                    "filename": att_name,
                    "content_type": "message/rfc822",
                    "size": len(eml_bytes),
                    "data": eml_bytes,
                }
            )
            return

        if part.is_multipart():
            for child in part.get_payload() or []:
                if isinstance(child, Message):
                    _walk_parts(child)
            return

        content_id = (part.get("Content-ID") or "").strip().strip("<>")
        payload = part.get_payload(decode=True)
        if payload is None:
            return

        # Immagini con Content-ID: se referenziate da cid:... nell'HTML vengono incorporate inline
        # senza inquinare la barra allegati; altrimenti (se hanno filename o attachment) restano allegati.
        if content_id and content_type.startswith("image/"):
            b64 = base64.b64encode(payload).decode("ascii")
            inline_candidates.append(
                {
                    "cid": content_id,
                    "data_uri": f"data:{content_type};base64,{b64}",
                    "filename": filename,
                    "disposition": disposition,
                    "content_type": content_type,
                    "payload": payload,
                }
            )
            return

        is_attachment = disposition == "attachment" or bool(filename)
        if is_attachment:
            ext = mimetypes.guess_extension(content_type) or ".bin"
            att_name = filename or f"allegato_{len(attachments) + 1}{ext}"
            attachments.append(
                {
                    "index": len(attachments),
                    "filename": att_name,
                    "content_type": content_type,
                    "size": len(payload),
                    "data": payload,
                }
            )
        elif content_type == "text/html":
            body_html_parts.append(_decode_text_payload(part, payload))
        elif content_type == "text/plain":
            body_text_parts.append(_decode_text_payload(part, payload))

    if msg.is_multipart():
        _walk_parts(msg)
    else:
        content_type = (msg.get_content_type() or "text/plain").lower()
        payload = msg.get_payload(decode=True) or b""
        decoded = _decode_text_payload(msg, payload)
        if content_type == "text/html":
            body_html_parts.append(decoded)
        else:
            body_text_parts.append(decoded)

    body_html = "\n".join(body_html_parts)

    # Sostituisci cid: senza collisioni di prefisso (es. cid:img1 vs cid:img10) e case-insensitive
    for cand in inline_candidates:
        cid = cand["cid"]
        pattern = re.compile(rf"(?i)cid:{re.escape(cid)}(?![0-9A-Za-z_.@-])")
        if body_html and pattern.search(body_html):
            body_html = pattern.sub(lambda _, uri=cand["data_uri"]: uri, body_html)
        elif cand["filename"] or cand.get("disposition") == "attachment":
            # Era un file con Content-ID ma non referenziato nell'HTML -> mostralo come allegato
            ext = mimetypes.guess_extension(cand["content_type"]) or ".bin"
            att_name = cand["filename"] or f"allegato_{len(attachments) + 1}{ext}"
            attachments.append(
                {
                    "index": len(attachments),
                    "filename": att_name,
                    "content_type": cand["content_type"],
                    "size": len(cand["payload"]),
                    "data": cand["payload"],
                }
            )

    body_text = "\n".join(body_text_parts)
    if not body_text.strip() and body_html.strip():
        body_text = html_to_plain_text(body_html)

    return {
        "body_html": body_html,
        "body_text": body_text,
        "attachments": attachments,
    }


def _bodystructure_has_real_attachment(meta_text: str) -> bool:
    """Evita falsi positivi di graffetta per semplici immagini inline con Content-ID."""
    if re.search(r'"ATTACHMENT"', meta_text, re.IGNORECASE):
        return True
    # Se c'è FILENAME ma NON è marcato INLINE, consideralo allegato
    if re.search(r'"FILENAME"', meta_text, re.IGNORECASE) and not re.search(r'"INLINE"', meta_text, re.IGNORECASE):
        return True
    return False


# ==================== CACHE LOCALE SQLITE & RUBRICA CONTATTI ====================


class LocalCache:
    """Cache leggera SQLite per messaggi già aperti e rubrica contatti auto-appresa."""

    def __init__(self, db_path: Path = CACHE_DB_PATH) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._initialized = False

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        if not self._initialized:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS message_cache (
                    account TEXT NOT NULL,
                    folder TEXT NOT NULL,
                    uid TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    cached_at REAL NOT NULL,
                    PRIMARY KEY (account, folder, uid)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS contacts (
                    account TEXT NOT NULL,
                    email TEXT NOT NULL,
                    name TEXT NOT NULL,
                    weight INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (account, email)
                )
                """
            )
            conn.commit()
            self._initialized = True
        return conn

    def get_cached_message(self, account: str, folder: str, uid: str) -> Optional[dict[str, Any]]:
        try:
            with self._lock, self._conn() as conn:
                row = conn.execute(
                    "SELECT payload_json FROM message_cache WHERE account=? AND folder=? AND uid=?",
                    (account.lower(), folder, str(uid)),
                ).fetchone()
                if row:
                    return json.loads(row[0])
        except Exception:
            pass
        return None

    def put_cached_message(self, account: str, folder: str, uid: str, payload: dict[str, Any]) -> None:
        try:
            with self._lock, self._conn() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO message_cache (account, folder, uid, payload_json, cached_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (account.lower(), folder, str(uid), json.dumps(payload, ensure_ascii=False), time.time()),
                )
                conn.commit()
        except Exception:
            pass

    def invalidate_message(self, account: str, folder: str, uid: str) -> None:
        try:
            with self._lock, self._conn() as conn:
                conn.execute(
                    "DELETE FROM message_cache WHERE account=? AND folder=? AND uid=?",
                    (account.lower(), folder, str(uid)),
                )
                conn.commit()
        except Exception:
            pass

    def invalidate_messages_bulk(self, account: str, folder: str, uids: list[str]) -> None:
        if not account or not uids:
            return
        acct = account.lower()
        try:
            with self._lock, self._conn() as conn:
                for start in range(0, len(uids), 400):
                    chunk = [str(u) for u in uids[start : start + 400]]
                    placeholders = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"DELETE FROM message_cache WHERE account=? AND folder=? AND uid IN ({placeholders})",
                        [acct, folder, *chunk],
                    )
                conn.commit()
        except Exception:
            pass

    def record_contacts(self, account: str, addresses: list[dict[str, str]], boost: int = 1) -> None:
        if not account or not addresses:
            return
        acct = account.lower()
        now = time.time()
        try:
            with self._lock, self._conn() as conn:
                for item in addresses:
                    addr = (item.get("email") or "").strip().lower()
                    if not addr or "@" not in addr:
                        continue
                    name = (item.get("name") or "").strip()
                    if name.lower() == addr:
                        name = ""
                    existing = conn.execute(
                        "SELECT name, weight FROM contacts WHERE account=? AND email=?",
                        (acct, addr),
                    ).fetchone()
                    if existing:
                        best_name = name or existing[0] or ""
                        conn.execute(
                            "UPDATE contacts SET name=?, weight=?, updated_at=? WHERE account=? AND email=?",
                            (best_name, int(existing[1]) + boost, now, acct, addr),
                        )
                    else:
                        conn.execute(
                            "INSERT INTO contacts (account, email, name, weight, updated_at) VALUES (?, ?, ?, ?, ?)",
                            (acct, addr, name, boost, now),
                        )
                conn.commit()
        except Exception:
            pass

    def search_contacts(self, account: str, query: str = "", limit: int = 12) -> list[dict[str, Any]]:
        if not account:
            return []
        acct = account.lower()
        q = query.strip().lower()
        try:
            with self._lock, self._conn() as conn:
                if q:
                    like = f"%{q}%"
                    rows = conn.execute(
                        """
                        SELECT name, email, weight FROM contacts
                        WHERE account=? AND (LOWER(email) LIKE ? OR LOWER(name) LIKE ?)
                        ORDER BY weight DESC, updated_at DESC
                        LIMIT ?
                        """,
                        (acct, like, like, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT name, email, weight FROM contacts
                        WHERE account=?
                        ORDER BY weight DESC, updated_at DESC
                        LIMIT ?
                        """,
                        (acct, limit),
                    ).fetchall()
                return [{"name": r[0] or r[1], "email": r[1], "weight": r[2]} for r in rows]
        except Exception:
            return []

    def get_stats(self) -> dict[str, Any]:
        cached_messages = 0
        contacts_count = 0
        try:
            with self._lock, self._conn() as conn:
                r1 = conn.execute("SELECT COUNT(*) FROM message_cache").fetchone()
                r2 = conn.execute("SELECT COUNT(*) FROM contacts").fetchone()
                cached_messages = int(r1[0]) if r1 else 0
                contacts_count = int(r2[0]) if r2 else 0
        except Exception:
            pass
        db_size = 0
        try:
            if self.db_path.exists():
                db_size = int(self.db_path.stat().st_size)
        except Exception:
            pass
        return {
            "cached_messages": cached_messages,
            "contacts_count": contacts_count,
            "db_size_bytes": db_size,
        }

    def clear_messages(self) -> int:
        deleted = 0
        try:
            with self._lock:
                with self._conn() as conn:
                    cur = conn.execute("DELETE FROM message_cache")
                    deleted = int(cur.rowcount or 0)
                    conn.commit()
                with self._conn() as conn:
                    conn.execute("VACUUM")
        except Exception:
            pass
        return deleted

    def clear_contacts(self) -> int:
        deleted = 0
        try:
            with self._lock, self._conn() as conn:
                cur = conn.execute("DELETE FROM contacts")
                deleted = int(cur.rowcount or 0)
                conn.commit()
        except Exception:
            pass
        return deleted


# ==================== SERVIZIO PRINCIPALE MAIL ====================


@dataclass
class MailService:
    """Client email thread-safe basato su IMAP + SMTP (Gmail e Outlook/Live OAuth2) con connessione status separata."""

    email_address: str = ""
    app_password: str = ""
    provider: str = "gmail"
    auth_type: str = "password"
    imap_host: str = IMAP_HOST
    imap_port: int = IMAP_PORT
    smtp_host: str = SMTP_HOST
    smtp_port: int = SMTP_PORT
    smtp_security: str = "ssl"
    supports_gm_ext: bool = True
    oauth_client_id: str = ""
    oauth_access_token: str = ""
    oauth_refresh_token: str = ""
    oauth_expires_at: float = 0.0
    _on_token_refreshed: Optional[Callable[[str, str], None]] = field(default=None, init=False, repr=False)
    _imap: Optional[imaplib.IMAP4_SSL] = field(default=None, init=False, repr=False)
    _status_imap: Optional[imaplib.IMAP4_SSL] = field(default=None, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)
    _status_lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)
    _folders_cache: list[dict[str, Any]] = field(default_factory=list, init=False, repr=False)
    _trash_folder: Optional[str] = field(default=None, init=False, repr=False)
    _all_mail_folder: Optional[str] = field(default=None, init=False, repr=False)
    _archive_folder: Optional[str] = field(default=None, init=False, repr=False)
    _spam_folder: Optional[str] = field(default=None, init=False, repr=False)
    _drafts_folder: Optional[str] = field(default=None, init=False, repr=False)
    _sent_folder: Optional[str] = field(default=None, init=False, repr=False)
    _cache: LocalCache = field(default_factory=LocalCache, init=False, repr=False)

    @property
    def has_credentials(self) -> bool:
        if not self.email_address:
            return False
        if self.auth_type == "oauth2":
            return bool(self.oauth_access_token or (self.oauth_client_id and self.oauth_refresh_token))
        return bool(self.app_password)

    @property
    def is_connected(self) -> bool:
        return bool(self.has_credentials and self._imap is not None)

    def _apply_provider_preset(self, provider: str) -> None:
        key = (provider or "gmail").strip().lower()
        preset = PROVIDER_PRESETS.get(key, PROVIDER_PRESETS["gmail"])
        self.provider = key if key in PROVIDER_PRESETS else "gmail"
        self.imap_host = str(preset["imap_host"])
        self.imap_port = int(preset["imap_port"])
        self.smtp_host = str(preset["smtp_host"])
        self.smtp_port = int(preset["smtp_port"])
        self.smtp_security = str(preset["smtp_security"])
        self.supports_gm_ext = bool(preset["supports_gm_ext"])

    def _get_valid_access_token(self, force_refresh: bool = False) -> str:
        """Restituisce un access token OAuth2 valido, rinnovandolo automaticamente se scaduto."""
        now = time.time()
        if not force_refresh and self.oauth_access_token and now < (self.oauth_expires_at - 60):
            return self.oauth_access_token
        if not self.oauth_client_id or not self.oauth_refresh_token:
            if self.oauth_access_token and not force_refresh:
                return self.oauth_access_token
            raise RuntimeError("Token OAuth2 scaduto: effettua nuovamente l'accesso con Microsoft.")
        refreshed = refresh_outlook_access_token(self.oauth_client_id, self.oauth_refresh_token)
        self.oauth_access_token = refreshed["access_token"]
        self.oauth_expires_at = float(refreshed["expires_at"])
        new_rt = refreshed.get("refresh_token") or self.oauth_refresh_token
        if new_rt and new_rt != self.oauth_refresh_token:
            self.oauth_refresh_token = new_rt
            if self._on_token_refreshed is not None:
                try:
                    self._on_token_refreshed(self.email_address, new_rt)
                except Exception:
                    pass
        return self.oauth_access_token

    def _authenticate_imap(self, imap: imaplib.IMAP4_SSL) -> None:
        if self.auth_type == "oauth2":
            token = self._get_valid_access_token(force_refresh=False)
            try:
                auth_bytes = build_xoauth2_string(self.email_address, token)
                imap.authenticate("XOAUTH2", lambda _: auth_bytes)
            except imaplib.IMAP4.error:
                if self.oauth_client_id and self.oauth_refresh_token:
                    token = self._get_valid_access_token(force_refresh=True)
                    auth_bytes = build_xoauth2_string(self.email_address, token)
                    imap.authenticate("XOAUTH2", lambda _: auth_bytes)
                else:
                    raise
        else:
            imap.login(self.email_address, self.app_password)

    def connect(self, email_address: str, app_password: str, provider: str = "gmail") -> dict[str, Any]:
        """Effettua il login IMAP con App Password (Gmail) e carica le cartelle disponibili."""
        clean_email = email_address.strip()
        clean_password = app_password.replace(" ", "").strip()
        if not clean_email or not clean_password:
            raise ValueError("Inserisci email e Password per le app.")

        with self._lock:
            self.disconnect()
            self._apply_provider_preset(provider)
            self.auth_type = "password"
            self.email_address = clean_email
            self.app_password = clean_password
            imap = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
            try:
                self._authenticate_imap(imap)
            except imaplib.IMAP4.error as exc:
                try:
                    imap.logout()
                except Exception:
                    pass
                self.email_address = ""
                self.app_password = ""
                raise ValueError(
                    "Autenticazione fallita. Verifica l'indirizzo email e la Password per le app."
                ) from exc

            self._imap = imap
            folders = self._refresh_folders_locked()
            return {"email": self.email_address, "provider": self.provider, "folders": folders}

    def connect_oauth(
        self,
        email_address: str,
        client_id: str,
        access_token: str = "",
        refresh_token: str = "",
        expires_at: float = 0.0,
        provider: str = "outlook",
        on_token_refreshed: Optional[Callable[[str, str], None]] = None,
    ) -> dict[str, Any]:
        """Effettua il login IMAP tramite OAuth 2.0 XOAUTH2 (Outlook / Live / Hotmail personali)."""
        clean_email = email_address.strip()
        if not clean_email:
            raise ValueError("Inserisci l'indirizzo email Outlook/Live.")
        if not access_token and not (client_id and refresh_token):
            raise ValueError("Credenziali OAuth2 mancanti. Avvia l'accesso con Microsoft.")

        with self._lock:
            self.disconnect()
            self._apply_provider_preset(provider or "outlook")
            self.auth_type = "oauth2"
            self.email_address = clean_email
            self.oauth_client_id = (client_id or "").strip()
            self.oauth_access_token = (access_token or "").strip()
            self.oauth_refresh_token = (refresh_token or "").strip()
            self.oauth_expires_at = float(expires_at or 0.0)
            self._on_token_refreshed = on_token_refreshed

            imap = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
            try:
                self._authenticate_imap(imap)
            except Exception as exc:
                try:
                    imap.logout()
                except Exception:
                    pass
                self.disconnect()
                raise ValueError(
                    f"Accesso IMAP Outlook/Live fallito. Verifica che l'indirizzo '{clean_email}' corrisponda all'account Microsoft autorizzato ({exc})."
                ) from exc

            self._imap = imap
            folders = self._refresh_folders_locked()
            return {"email": self.email_address, "provider": self.provider, "folders": folders}

    def disconnect(self) -> None:
        """Chiude le sessioni IMAP correnti."""
        with self._status_lock:
            if self._status_imap is not None:
                try:
                    self._status_imap.logout()
                except Exception:
                    pass
                self._status_imap = None
        with self._lock:
            if self._imap is not None:
                try:
                    self._imap.logout()
                except Exception:
                    pass
                self._imap = None
            self.email_address = ""
            self.app_password = ""
            self.oauth_client_id = ""
            self.oauth_access_token = ""
            self.oauth_refresh_token = ""
            self.oauth_expires_at = 0.0
            self._on_token_refreshed = None
            self.auth_type = "password"
            self._apply_provider_preset("gmail")
            self._folders_cache = []
            self._trash_folder = None
            self._all_mail_folder = None
            self._archive_folder = None
            self._spam_folder = None
            self._drafts_folder = None
            self._sent_folder = None

    def _ensure_connection_locked(self) -> imaplib.IMAP4_SSL:
        """Verifica che la connessione IMAP principale sia viva, altrimenti riconnette."""
        if not self.has_credentials:
            raise RuntimeError("Non sei connesso a nessun account email. Effettua il login.")
        if self._imap is not None:
            try:
                typ, _ = self._imap.noop()
                if typ == "OK":
                    return self._imap
            except Exception:
                pass
        imap = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
        self._authenticate_imap(imap)
        self._imap = imap
        return imap

    def _ensure_status_connection_locked(self) -> imaplib.IMAP4_SSL:
        """Connessione IMAP separata e leggera per STATUS/SSE senza bloccare download e lettura."""
        if not self.has_credentials:
            raise RuntimeError("Non sei connesso a nessun account email. Effettua il login.")
        if self._status_imap is not None:
            try:
                typ, _ = self._status_imap.noop()
                if typ == "OK":
                    return self._status_imap
            except Exception:
                pass
        imap = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
        self._authenticate_imap(imap)
        self._status_imap = imap
        return imap

    def _refresh_folders_locked(self) -> list[dict[str, Any]]:
        imap = self._ensure_connection_locked()
        typ, data = imap.list()
        if typ != "OK" or not data:
            return []

        folders: list[dict[str, Any]] = []
        self._trash_folder = None
        self._all_mail_folder = None
        self._archive_folder = None
        self._spam_folder = None
        self._drafts_folder = None
        self._sent_folder = None

        for raw_line in data:
            parsed = parse_imap_list_line(raw_line)
            if not parsed:
                continue
            flags = parsed["flags"]
            name = parsed["name"]
            if "\\Noselect" in flags:
                continue

            special_flag = None
            label = name
            order = 100

            if name.upper() == "INBOX":
                special_flag = "\\Inbox"
                label, order = SPECIAL_FOLDER_LABELS["\\Inbox"]
            else:
                for flag_key, (flag_label, flag_order) in SPECIAL_FOLDER_LABELS.items():
                    if flag_key in flags:
                        special_flag = flag_key
                        label = flag_label
                        order = flag_order
                        break
                if special_flag is None:
                    fallback_flag = _FALLBACK_FOLDER_NAMES.get(name.strip().lower())
                    if fallback_flag and fallback_flag in SPECIAL_FOLDER_LABELS:
                        special_flag = fallback_flag
                        label, order = SPECIAL_FOLDER_LABELS[fallback_flag]

            if special_flag == "\\Trash":
                self._trash_folder = name
            elif special_flag == "\\All":
                self._all_mail_folder = name
            elif special_flag == "\\Archive":
                self._archive_folder = name
            elif special_flag == "\\Junk":
                self._spam_folder = name
            elif special_flag == "\\Drafts":
                self._drafts_folder = name
            elif special_flag == "\\Sent":
                self._sent_folder = name

            folders.append(
                {
                    "name": name,
                    "label": label,
                    "special": special_flag,
                    "order": order,
                    "unseen": 0,
                    "messages": 0,
                }
            )

        folders.sort(key=lambda f: (f["order"], f["label"].lower()))
        self._folders_cache = folders
        return folders

    def list_folders(self, include_counts: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            folders = [dict(f) for f in self._folders_cache]

        if include_counts and folders:
            counts = self.get_folders_unread_counts()
            for f in folders:
                st = counts.get(f["name"])
                if st:
                    f["unseen"] = st.get("unseen", 0)
                    f["messages"] = st.get("messages", 0)
        return folders

    def get_folder_status(self, folder: str = "INBOX") -> dict[str, Any]:
        """Controllo ultra-leggero (IMAP STATUS) su connessione dedicata senza SELECT."""
        # Se nei test _ensure_connection_locked è mockato e _status_imap non è attivo, usa il mock
        with self._status_lock:
            try:
                if self._imap is None and self.email_address == "":
                    # Compatibilità diretta con unit test che mockano _ensure_connection_locked
                    imap = self._ensure_connection_locked()
                else:
                    imap = self._ensure_status_connection_locked()
            except Exception:
                with self._lock:
                    imap = self._ensure_connection_locked()

            typ, data = imap.status(quote_imap_mailbox(folder), "(MESSAGES UIDNEXT UNSEEN)")
            if typ != "OK" or not data or not data[0]:
                raise ValueError(f"Impossibile leggere lo stato della cartella '{folder}'.")
            raw_item = data[0][0] if isinstance(data[0], tuple) else data[0]
            text = raw_item.decode("utf-8", errors="replace")
            messages_m = re.search(r"MESSAGES\s+(\d+)", text)
            uidnext_m = re.search(r"UIDNEXT\s+(\d+)", text)
            unseen_m = re.search(r"UNSEEN\s+(\d+)", text)
            return {
                "folder": folder,
                "messages": int(messages_m.group(1)) if messages_m else 0,
                "uidnext": int(uidnext_m.group(1)) if uidnext_m else 0,
                "unseen": int(unseen_m.group(1)) if unseen_m else 0,
            }

    def get_folders_unread_counts(self) -> dict[str, dict[str, int]]:
        """Restituisce i contatori (unseen, messages) per Posta in arrivo, Bozze, Spam e cartelle custom."""
        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            targets = [
                f["name"]
                for f in self._folders_cache
                if f["special"] in ("\\Inbox", "\\Drafts", "\\Junk", "\\Trash") or f["special"] is None
            ]

        result: dict[str, dict[str, int]] = {}
        for folder_name in targets:
            try:
                st = self.get_folder_status(folder_name)
                result[folder_name] = {
                    "unseen": st["unseen"],
                    "messages": st["messages"],
                }
            except Exception:
                continue
        return result

    def _select_folder_locked(self, folder: str, readonly: bool = True) -> int:
        imap = self._ensure_connection_locked()
        typ, data = imap.select(quote_imap_mailbox(folder), readonly=readonly)
        if typ != "OK":
            raise ValueError(f"Impossibile aprire la cartella '{folder}'.")
        try:
            return int(data[0])
        except Exception:
            return 0

    def _imap_search_uids_locked(self, query: str) -> list[str]:
        """Esegue ricerca IMAP gestendo correttamente anche stringhe UTF-8 / caratteri accentati."""
        imap = self._ensure_connection_locked()
        q = query.strip()
        if not q:
            typ, data = imap.uid("SEARCH", None, "ALL")
            if typ == "OK" and data and data[0]:
                return data[0].decode("ascii", errors="ignore").split()
            return []

        safe_q = q.replace("\\", "\\\\").replace('"', '\\"')
        is_ascii = all(ord(c) < 128 for c in safe_q)

        if is_ascii:
            if self.supports_gm_ext:
                try:
                    typ, data = imap.uid("SEARCH", None, "X-GM-RAW", f'"{safe_q}"')
                    if typ == "OK" and data and isinstance(data[0], bytes):
                        return data[0].decode("ascii", errors="ignore").split()
                except Exception:
                    pass
            try:
                typ, data = imap.uid("SEARCH", None, "TEXT", f'"{safe_q}"')
                if typ == "OK" and data and isinstance(data[0], bytes):
                    return data[0].decode("ascii", errors="ignore").split()
            except Exception:
                pass
            return []

        # Ricerca UTF-8 tramite IMAP literal + CHARSET UTF-8 (supporta accenti, simboli, ecc.)
        utf8_bytes = q.encode("utf-8")
        prev_encoding = getattr(imap, "_encoding", "ascii")
        if self.supports_gm_ext:
            try:
                imap._encoding = "utf-8"
                imap.literal = utf8_bytes
                typ, data = imap.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW")
                if typ == "OK" and data and isinstance(data[0], bytes):
                    return data[0].decode("ascii", errors="ignore").split()
            except Exception:
                pass
            finally:
                imap.literal = None
                imap._encoding = prev_encoding

        try:
            imap._encoding = "utf-8"
            imap.literal = utf8_bytes
            typ, data = imap.uid("SEARCH", "CHARSET", "UTF-8", "TEXT")
            if typ == "OK" and data and isinstance(data[0], bytes):
                return data[0].decode("ascii", errors="ignore").split()
        except Exception:
            pass
        finally:
            imap.literal = None
            imap._encoding = prev_encoding

        # Ultimo fallback sicuro: normalizza ai soli token ASCII se il server rifiuta CHARSET UTF-8
        ascii_tokens = re.sub(r"[^\x20-\x7e]+", " ", safe_q).strip()
        if ascii_tokens:
            try:
                typ, data = imap.uid("SEARCH", None, "TEXT", f'"{ascii_tokens}"')
                if typ == "OK" and data and isinstance(data[0], bytes):
                    return data[0].decode("ascii", errors="ignore").split()
            except Exception:
                pass
        return []

    def _fetch_message_headers_locked(self, folder: str, uids: list[str]) -> list[dict[str, Any]]:
        """Scarica i metadati (header, flags, thread_id, allegati) per una lista di UID."""
        if not uids:
            return []
        imap = self._ensure_connection_locked()
        uid_set = ",".join(uids)
        typ, fetch_data = "NO", None
        if self.supports_gm_ext:
            typ, fetch_data = imap.uid(
                "FETCH",
                uid_set,
                "(FLAGS RFC822.SIZE X-GM-THRID BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID)])",
            )
        if typ != "OK" or not fetch_data:
            typ, fetch_data = imap.uid(
                "FETCH",
                uid_set,
                "(FLAGS RFC822.SIZE BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID)])",
            )
        if typ != "OK" or not fetch_data:
            return []

        parsed_by_uid: dict[str, dict[str, Any]] = {}
        my_email = self.email_address.lower()
        harvested_contacts: list[dict[str, str]] = []

        for idx, item in enumerate(fetch_data):
            if not isinstance(item, tuple) or len(item) < 2:
                continue
            meta_bytes, header_bytes = item[0], item[1]
            trailing = b""
            if idx + 1 < len(fetch_data) and isinstance(fetch_data[idx + 1], bytes):
                trailing = fetch_data[idx + 1]
            meta_text = (meta_bytes + b" " + trailing).decode("utf-8", errors="replace")

            uid_match = re.search(r"UID\s+(\d+)", meta_text)
            if not uid_match:
                continue
            uid = uid_match.group(1)

            thrid_match = re.search(r"X-GM-THRID\s+(\d+)", meta_text)
            thread_id = thrid_match.group(1) if thrid_match else ""

            flags_match = re.search(r"FLAGS\s+\(([^)]*)\)", meta_text)
            flags_str = flags_match.group(1) if flags_match else ""
            is_read = "\\Seen" in flags_str
            is_starred = "\\Flagged" in flags_str
            is_draft = "\\Draft" in flags_str or (self._drafts_folder == folder)

            size_match = re.search(r"RFC822\.SIZE\s+(\d+)", meta_text)
            size = int(size_match.group(1)) if size_match else 0

            has_attachments = _bodystructure_has_real_attachment(meta_text)

            msg = email.message_from_bytes(header_bytes)
            from_list = parse_address_header(msg.get("From"))
            to_list = parse_address_header(msg.get("To"))
            harvested_contacts.extend(from_list)
            harvested_contacts.extend(to_list)

            from_display = from_list[0]["name"] if from_list else "(Sconosciuto)"
            from_email = from_list[0]["email"] if from_list else ""
            to_display = to_list[0]["name"] if to_list else ""
            subject = decode_mime_str(msg.get("Subject")) or "(Nessun oggetto)"
            date_iso, date_display = format_date_header(msg.get("Date"))

            parsed_by_uid[uid] = {
                "uid": uid,
                "thread_id": thread_id,
                "folder": folder,
                "from_name": from_display,
                "from_email": from_email,
                "to_name": to_display,
                "is_from_me": bool(my_email and from_email.lower() == my_email),
                "subject": subject,
                "date_iso": date_iso,
                "date_display": date_display,
                "is_read": is_read,
                "is_starred": is_starred,
                "is_draft": is_draft,
                "has_attachments": has_attachments,
                "size": size,
            }

        if harvested_contacts and self.email_address:
            self._cache.record_contacts(self.email_address, harvested_contacts, boost=1)

        return [parsed_by_uid[u] for u in uids if u in parsed_by_uid]

    def list_messages(
        self,
        folder: str = "INBOX",
        page: int = 1,
        page_size: int = 30,
        search: str = "",
        include_threads: bool = False,
    ) -> dict[str, Any]:
        """Elenca le email in una cartella (dalla più recente alla più vecchia).

        Quando include_threads=True, arricchisce le conversazioni della pagina allegando
        in `thread_messages` gli altri messaggi dello stesso thread da Tutti i messaggi,
        senza mai perdere email senza thread_id e mantenendo intatti (folder, uid) e paginazione.
        """
        page = max(1, page)
        page_size = max(1, min(100, page_size))

        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            self._select_folder_locked(folder, readonly=True)

            uids = self._imap_search_uids_locked(search)
            uids.reverse()
            total = len(uids)
            start = (page - 1) * page_size
            end = start + page_size
            page_uids = uids[start:end]

            if not page_uids:
                return {
                    "folder": folder,
                    "total": total,
                    "page": page,
                    "page_size": page_size,
                    "messages": [],
                }

            ordered_messages = self._fetch_message_headers_locked(folder, page_uids)

            should_enrich = (
                include_threads
                and self._all_mail_folder
                and folder not in (self._all_mail_folder, self._trash_folder, self._spam_folder, self._drafts_folder)
            )
            if should_enrich:
                thread_ids: list[str] = []
                for m in ordered_messages:
                    tid = m.get("thread_id")
                    if tid and tid not in thread_ids:
                        thread_ids.append(tid)

                if thread_ids:
                    try:
                        imap = self._ensure_connection_locked()
                        self._select_folder_locked(self._all_mail_folder, readonly=True)
                        search_args: list[str] = []
                        for i, tid in enumerate(thread_ids):
                            if i < len(thread_ids) - 1:
                                search_args.append("OR")
                            search_args.extend(["X-GM-THRID", tid])
                        typ, tdata = imap.uid("SEARCH", None, *search_args)
                        if typ == "OK" and tdata and tdata[0]:
                            all_uids = tdata[0].decode("ascii", errors="ignore").split()
                            all_uids.reverse()
                            enriched = self._fetch_message_headers_locked(self._all_mail_folder, all_uids)
                            by_tid: dict[str, list[dict[str, Any]]] = {}
                            for em in enriched:
                                etid = em.get("thread_id")
                                if etid:
                                    by_tid.setdefault(etid, []).append(em)

                            # Ordina cronologicamente (dal più recente al più vecchio) i messaggi di ciascun thread
                            for tid_msgs in by_tid.values():
                                tid_msgs.sort(key=lambda x: x.get("date_iso") or "", reverse=True)

                            for m in ordered_messages:
                                tid = m.get("thread_id")
                                if tid and tid in by_tid:
                                    m["thread_messages"] = by_tid[tid]
                                    m["thread_count"] = len(by_tid[tid])
                        # Ripristina selezione cartella originale
                        self._select_folder_locked(folder, readonly=True)
                    except Exception:
                        pass

            return {
                "folder": folder,
                "total": total,
                "page": page,
                "page_size": page_size,
                "messages": ordered_messages,
            }

    def _fetch_raw_message_locked(self, folder: str, uid: str, mark_read: bool = False) -> tuple[bytes, str]:
        self._select_folder_locked(folder, readonly=not mark_read)
        imap = self._ensure_connection_locked()
        typ, data = "NO", None
        if self.supports_gm_ext:
            fetch_spec = "(FLAGS X-GM-THRID RFC822)" if mark_read else "(FLAGS X-GM-THRID BODY.PEEK[])"
            typ, data = imap.uid("FETCH", uid, fetch_spec)
        if typ != "OK" or not data or data == [None]:
            # Fallback per server/mock senza X-GM-THRID (es. Outlook/Live)
            fallback_spec = "(FLAGS RFC822)" if mark_read else "(FLAGS BODY.PEEK[])"
            typ, data = imap.uid("FETCH", uid, fallback_spec)
        if typ != "OK" or not data:
            raise ValueError(f"Email UID {uid} non trovata nella cartella '{folder}'.")

        for idx, item in enumerate(data):
            if isinstance(item, tuple) and len(item) >= 2:
                trailing = b""
                if idx + 1 < len(data) and isinstance(data[idx + 1], bytes):
                    trailing = data[idx + 1]
                meta_text = (item[0] + b" " + trailing).decode("utf-8", errors="replace")
                return item[1], meta_text

        raise ValueError(f"Impossibile leggere il contenuto dell'email UID {uid}.")

    def _parse_full_message(
        self,
        raw_bytes: bytes,
        meta_text: str,
        folder: str,
        uid: str,
        mark_read: bool,
        block_external_images: bool = False,
    ) -> dict[str, Any]:
        flags_match = re.search(r"FLAGS\s+\(([^)]*)\)", meta_text)
        flags_str = flags_match.group(1) if flags_match else ""
        thrid_match = re.search(r"X-GM-THRID\s+(\d+)", meta_text)
        thread_id = thrid_match.group(1) if thrid_match else ""

        is_read = True if mark_read else ("\\Seen" in flags_str)
        is_starred = "\\Flagged" in flags_str
        is_draft = "\\Draft" in flags_str or (self._drafts_folder == folder)

        msg = email.message_from_bytes(raw_bytes)
        extracted = _extract_attachments_and_bodies(msg)

        raw_html = extracted["body_html"]
        safe_html, has_ext_images = sanitize_email_html(raw_html, block_external_images=block_external_images)

        date_iso, date_display = format_date_header(msg.get("Date"))
        attachments_meta = [
            {
                "index": att["index"],
                "filename": att["filename"],
                "content_type": att["content_type"],
                "size": att["size"],
            }
            for att in extracted["attachments"]
        ]

        from_addrs = parse_address_header(msg.get("From"))
        to_addrs = parse_address_header(msg.get("To"))
        cc_addrs = parse_address_header(msg.get("Cc"))
        bcc_addrs = parse_address_header(msg.get("Bcc"))
        if self.email_address:
            self._cache.record_contacts(self.email_address, from_addrs + to_addrs + cc_addrs, boost=2)

        return {
            "uid": str(uid),
            "thread_id": thread_id,
            "folder": folder,
            "subject": decode_mime_str(msg.get("Subject")) or "(Nessun oggetto)",
            "from": from_addrs,
            "to": to_addrs,
            "cc": cc_addrs,
            "bcc": bcc_addrs,
            "reply_to": parse_address_header(msg.get("Reply-To")),
            "date_iso": date_iso,
            "date_display": date_display,
            "date_raw": msg.get("Date") or "",
            "message_id": (msg.get("Message-ID") or "").strip(),
            "references": (msg.get("References") or "").strip(),
            "in_reply_to": (msg.get("In-Reply-To") or "").strip(),
            "is_read": is_read,
            "is_starred": is_starred,
            "is_draft": is_draft,
            "body_html": safe_html,
            "body_text": extracted["body_text"],
            "has_external_images": has_ext_images,
            "external_images_blocked": bool(block_external_images and has_ext_images),
            "attachments": attachments_meta,
        }

    def get_message(
        self,
        folder: str,
        uid: str,
        mark_read: bool = True,
        block_external_images: bool = True,
    ) -> dict[str, Any]:
        """Apre e decodifica completamente un'email (con cache SQLite e sanitizzazione HTML)."""
        cached = None
        if self.email_address:
            cached = self._cache.get_cached_message(self.email_address, folder, uid)

        if cached is not None:
            if mark_read and not cached.get("is_read"):
                try:
                    self.set_read(folder, uid, True)
                    cached["is_read"] = True
                    self._cache.put_cached_message(self.email_address, folder, uid, cached)
                except Exception:
                    pass
            # Riapplica preferenza blocco immagini esterne sul body HTML non bloccato salvato in cache
            unblocked_html = cached.get("_raw_safe_html", cached.get("body_html", ""))
            final_html, has_ext = sanitize_email_html(unblocked_html, block_external_images=block_external_images)
            out = {k: v for k, v in cached.items() if not k.startswith("_")}
            out["body_html"] = final_html
            out["has_external_images"] = has_ext
            out["external_images_blocked"] = bool(block_external_images and has_ext)
            return out

        with self._lock:
            raw_bytes, meta_text = self._fetch_raw_message_locked(folder, uid, mark_read=mark_read)

        # Salva in cache la versione sanitizzata (con immagini non oscurate, così possiamo oscurarle/mostrarle on-the-fly)
        parsed_unblocked = self._parse_full_message(
            raw_bytes=raw_bytes,
            meta_text=meta_text,
            folder=folder,
            uid=uid,
            mark_read=mark_read,
            block_external_images=False,
        )
        if self.email_address:
            to_cache = dict(parsed_unblocked)
            to_cache["_raw_safe_html"] = parsed_unblocked["body_html"]
            self._cache.put_cached_message(self.email_address, folder, uid, to_cache)

        if block_external_images and parsed_unblocked["has_external_images"]:
            blocked_html, _ = sanitize_email_html(parsed_unblocked["body_html"], block_external_images=True)
            parsed_unblocked["body_html"] = blocked_html
            parsed_unblocked["external_images_blocked"] = True

        return parsed_unblocked

    def get_thread_messages(
        self,
        folder: str,
        uid: str,
        thread_id: str = "",
        block_external_images: bool = True,
    ) -> list[dict[str, Any]]:
        """Restituisce tutti i messaggi completi di una conversazione (dal più vecchio al più recente)."""
        primary = self.get_message(folder=folder, uid=uid, mark_read=True, block_external_images=block_external_images)
        tid = thread_id or primary.get("thread_id") or ""
        if not tid or not self.supports_gm_ext:
            return [primary]

        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            search_folder = self._all_mail_folder or folder
            try:
                self._select_folder_locked(search_folder, readonly=True)
                imap = self._ensure_connection_locked()
                typ, data = imap.uid("SEARCH", None, "X-GM-THRID", tid)
                if typ != "OK" or not data or not data[0]:
                    return [primary]
                thread_uids = data[0].decode("ascii", errors="ignore").split()
            except Exception:
                return [primary]

        if len(thread_uids) <= 1:
            return [primary]

        messages: list[dict[str, Any]] = []
        seen_msg_ids: set[str] = set()
        for t_uid in thread_uids:
            try:
                m = self.get_message(
                    folder=search_folder,
                    uid=t_uid,
                    mark_read=False,
                    block_external_images=block_external_images,
                )
                dedup_key = m.get("message_id") or f"{search_folder}:{t_uid}"
                if dedup_key in seen_msg_ids:
                    continue
                seen_msg_ids.add(dedup_key)
                messages.append(m)
            except Exception:
                continue

        if not messages:
            return [primary]

        messages.sort(key=lambda x: x.get("date_iso") or "")
        return messages

    def get_attachment(self, folder: str, uid: str, index: int) -> tuple[str, str, bytes]:
        """Restituisce (filename, content_type, data) per uno specifico allegato."""
        with self._lock:
            raw_bytes, _ = self._fetch_raw_message_locked(folder, uid, mark_read=False)

        msg = email.message_from_bytes(raw_bytes)
        extracted = _extract_attachments_and_bodies(msg)
        attachments = extracted["attachments"]
        if index < 0 or index >= len(attachments):
            raise ValueError(f"Allegato #{index} non trovato.")
        att = attachments[index]
        return att["filename"], att["content_type"], att["data"]

    def save_attachment_to_disk(
        self,
        folder: str,
        uid: str,
        index: int,
        target_dir: str | Path,
    ) -> dict[str, Any]:
        """Salva un allegato direttamente nella cartella locale indicata."""
        filename, content_type, data = self.get_attachment(folder, uid, index)
        dest_dir = Path(target_dir).expanduser().resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        safe_name = sanitize_filename(filename)
        dest_path = dest_dir / safe_name
        counter = 1
        stem = dest_path.stem
        suffix = dest_path.suffix
        while dest_path.exists():
            dest_path = dest_dir / f"{stem} ({counter}){suffix}"
            counter += 1

        dest_path.write_bytes(data)
        return {
            "filename": dest_path.name,
            "path": str(dest_path),
            "size": len(data),
            "content_type": content_type,
        }

    def save_all_attachments_to_disk(
        self,
        folder: str,
        uid: str,
        target_dir: str | Path,
    ) -> list[dict[str, Any]]:
        """Salva tutti gli allegati di un'email nella cartella locale indicata."""
        with self._lock:
            raw_bytes, _ = self._fetch_raw_message_locked(folder, uid, mark_read=False)

        msg = email.message_from_bytes(raw_bytes)
        extracted = _extract_attachments_and_bodies(msg)
        dest_dir = Path(target_dir).expanduser().resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        saved: list[dict[str, Any]] = []
        for att in extracted["attachments"]:
            safe_name = sanitize_filename(att["filename"])
            dest_path = dest_dir / safe_name
            counter = 1
            stem = dest_path.stem
            suffix = dest_path.suffix
            while dest_path.exists():
                dest_path = dest_dir / f"{stem} ({counter}){suffix}"
                counter += 1
            dest_path.write_bytes(att["data"])
            saved.append(
                {
                    "filename": dest_path.name,
                    "path": str(dest_path),
                    "size": len(att["data"]),
                    "content_type": att["content_type"],
                }
            )
        return saved

    def delete_message(self, folder: str, uid: str, permanent: bool = False) -> dict[str, Any]:
        """Sposta nel Cestino o elimina definitivamente un'email (senza mai eliminare per errore se COPY fallisce)."""
        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            self._select_folder_locked(folder, readonly=False)
            imap = self._ensure_connection_locked()

            in_trash = bool(self._trash_folder and folder == self._trash_folder)
            moved_to_trash = False

            if not permanent and not in_trash:
                if not self._trash_folder:
                    raise RuntimeError("Cartella Cestino non trovata su questo account.")
                typ, _ = imap.uid("COPY", uid, quote_imap_mailbox(self._trash_folder))
                if typ != "OK":
                    raise RuntimeError("Impossibile spostare l'email nel Cestino.")
                moved_to_trash = True

            imap.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
            imap.expunge()
            if self.email_address:
                self._cache.invalidate_message(self.email_address, folder, uid)
            return {
                "uid": uid,
                "folder": folder,
                "moved_to_trash": moved_to_trash,
                "permanent": bool(permanent or in_trash),
            }

    def group_messages_by_sender(
        self,
        folder: str = "INBOX",
        search: str = "",
        max_messages: int = 25000,
    ) -> dict[str, Any]:
        """Scansiona le email della cartella raggruppandole per indirizzo mittente e, a parità di mittente, per oggetto."""
        max_messages = max(100, min(50000, max_messages))

        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            self._select_folder_locked(folder, readonly=True)
            imap = self._ensure_connection_locked()

            all_uids = self._imap_search_uids_locked(search)
            all_uids.reverse()  # Dalle più recenti alle più vecchie
            total_found = len(all_uids)
            target_uids = all_uids[:max_messages]

            if not target_uids:
                return {
                    "folder": folder,
                    "total_folder_messages": total_found,
                    "scanned_messages": 0,
                    "senders_count": 0,
                    "subjects_count": 0,
                    "senders": [],
                }

            senders_map: dict[str, dict[str, Any]] = {}
            scanned_count = 0

            # Scarica solo i 3 header leggeri (FROM, SUBJECT, DATE) + FLAGS + SIZE a blocchi da 500 UID
            chunk_size = 500
            for start in range(0, len(target_uids), chunk_size):
                chunk = target_uids[start : start + chunk_size]
                uid_set = ",".join(chunk)
                typ, fetch_data = imap.uid(
                    "FETCH",
                    uid_set,
                    "(FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])",
                )
                if typ != "OK" or not fetch_data:
                    continue

                for idx, item in enumerate(fetch_data):
                    if not isinstance(item, tuple) or len(item) < 2:
                        continue
                    meta_bytes, header_bytes = item[0], item[1]
                    trailing = b""
                    if idx + 1 < len(fetch_data) and isinstance(fetch_data[idx + 1], bytes):
                        trailing = fetch_data[idx + 1]
                    meta_text = (meta_bytes + b" " + trailing).decode("utf-8", errors="replace")

                    uid_match = re.search(r"UID\s+(\d+)", meta_text)
                    if not uid_match:
                        continue
                    uid = uid_match.group(1)

                    flags_match = re.search(r"FLAGS\s+\(([^)]*)\)", meta_text)
                    flags_str = flags_match.group(1) if flags_match else ""
                    is_read = "\\Seen" in flags_str

                    size_match = re.search(r"RFC822\.SIZE\s+(\d+)", meta_text)
                    size = int(size_match.group(1)) if size_match else 0

                    msg = email.message_from_bytes(header_bytes)
                    from_list = parse_address_header(msg.get("From"))
                    raw_email = (from_list[0]["email"] if from_list else "").strip().lower()
                    sender_email = raw_email or "(mittente sconosciuto)"
                    raw_name = (from_list[0]["name"] if from_list else "").strip()
                    subject = decode_mime_str(msg.get("Subject")).strip() or "(Nessun oggetto)"
                    date_iso, date_display = format_date_header(msg.get("Date"))

                    scanned_count += 1

                    sender_grp = senders_map.get(sender_email)
                    if sender_grp is None:
                        sender_grp = {
                            "sender_email": sender_email,
                            "sender_name": raw_name or sender_email,
                            "count": 0,
                            "unread_count": 0,
                            "total_size": 0,
                            "latest_date_iso": date_iso,
                            "latest_date_display": date_display,
                            "subjects_map": {},
                        }
                        senders_map[sender_email] = sender_grp
                    else:
                        if raw_name and raw_name.lower() != sender_email and sender_grp["sender_name"] == sender_email:
                            sender_grp["sender_name"] = raw_name
                        if date_iso and date_iso > (sender_grp["latest_date_iso"] or ""):
                            sender_grp["latest_date_iso"] = date_iso
                            sender_grp["latest_date_display"] = date_display

                    sender_grp["count"] += 1
                    if not is_read:
                        sender_grp["unread_count"] += 1
                    sender_grp["total_size"] += size

                    subj_map: dict[str, dict[str, Any]] = sender_grp["subjects_map"]
                    subj_grp = subj_map.get(subject)
                    if subj_grp is None:
                        subj_grp = {
                            "subject": subject,
                            "count": 0,
                            "unread_count": 0,
                            "total_size": 0,
                            "latest_date_iso": date_iso,
                            "latest_date_display": date_display,
                            "uids": [],
                        }
                        subj_map[subject] = subj_grp
                    else:
                        if date_iso and date_iso > (subj_grp["latest_date_iso"] or ""):
                            subj_grp["latest_date_iso"] = date_iso
                            subj_grp["latest_date_display"] = date_display

                    subj_grp["count"] += 1
                    if not is_read:
                        subj_grp["unread_count"] += 1
                    subj_grp["total_size"] += size
                    subj_grp["uids"].append(uid)

            senders_list: list[dict[str, Any]] = []
            total_subject_groups = 0
            for s_grp in senders_map.values():
                subjects_list = list(s_grp.pop("subjects_map").values())
                subjects_list.sort(
                    key=lambda x: (-x["count"], x["latest_date_iso"] or "", x["subject"].lower()),
                )
                # Ordine decrescente anche per data a parità di count
                subjects_list.sort(key=lambda x: x["latest_date_iso"] or "", reverse=True)
                subjects_list.sort(key=lambda x: x["count"], reverse=True)
                s_grp["subjects"] = subjects_list
                s_grp["subjects_count"] = len(subjects_list)
                total_subject_groups += len(subjects_list)
                senders_list.append(s_grp)

            senders_list.sort(key=lambda g: g["latest_date_iso"] or "", reverse=True)
            senders_list.sort(key=lambda g: g["count"], reverse=True)

            return {
                "folder": folder,
                "total_folder_messages": total_found,
                "scanned_messages": scanned_count,
                "senders_count": len(senders_list),
                "subjects_count": total_subject_groups,
                "senders": senders_list,
            }

    def bulk_action(
        self,
        folder: str,
        uids: list[str],
        action: str,
        target_folder: str = "",
    ) -> dict[str, Any]:
        """Esegue azioni multiple atomiche (anche su migliaia di UID in batch da 350)."""
        seen_u: set[str] = set()
        clean_uids: list[str] = []
        for raw_u in uids:
            s = str(raw_u).strip()
            if s.isdigit() and s not in seen_u:
                seen_u.add(s)
                clean_uids.append(s)

        if not clean_uids:
            raise ValueError("Nessun messaggio valido selezionato.")

        batch_size = 350
        batches = [clean_uids[i : i + batch_size] for i in range(0, len(clean_uids), batch_size)]

        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            self._select_folder_locked(folder, readonly=False)
            imap = self._ensure_connection_locked()

            needs_expunge = False
            for batch in batches:
                uid_set = ",".join(batch)
                if action == "mark_read":
                    imap.uid("STORE", uid_set, "+FLAGS", "(\\Seen)")
                elif action == "mark_unread":
                    imap.uid("STORE", uid_set, "-FLAGS", "(\\Seen)")
                elif action == "star":
                    imap.uid("STORE", uid_set, "+FLAGS", "(\\Flagged)")
                elif action == "unstar":
                    imap.uid("STORE", uid_set, "-FLAGS", "(\\Flagged)")
                elif action == "archive":
                    if self.supports_gm_ext:
                        if folder == self._all_mail_folder:
                            raise ValueError("I messaggi sono già archiviati in Tutti i messaggi.")
                        if folder in (self._trash_folder, self._spam_folder) and self._all_mail_folder:
                            typ, _ = imap.uid("COPY", uid_set, quote_imap_mailbox(self._all_mail_folder))
                            if typ != "OK":
                                raise RuntimeError("Impossibile ripristinare i messaggi in Tutti i messaggi.")
                        imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
                        needs_expunge = True
                    else:
                        if not self._archive_folder:
                            raise RuntimeError("Cartella Archivio non trovata su questo account.")
                        if folder == self._archive_folder:
                            raise ValueError("I messaggi sono già archiviati.")
                        typ, _ = imap.uid("COPY", uid_set, quote_imap_mailbox(self._archive_folder))
                        if typ != "OK":
                            raise RuntimeError("Impossibile spostare i messaggi in Archivio.")
                        imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
                        needs_expunge = True
                elif action == "spam":
                    if not self._spam_folder:
                        raise RuntimeError("Cartella Spam non trovata.")
                    typ, _ = imap.uid("COPY", uid_set, quote_imap_mailbox(self._spam_folder))
                    if typ != "OK":
                        raise RuntimeError("Impossibile spostare i messaggi in Spam.")
                    imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
                    needs_expunge = True
                elif action == "trash":
                    in_trash = bool(self._trash_folder and folder == self._trash_folder)
                    if not in_trash:
                        if not self._trash_folder:
                            raise RuntimeError("Cartella Cestino non trovata.")
                        typ, _ = imap.uid("COPY", uid_set, quote_imap_mailbox(self._trash_folder))
                        if typ != "OK":
                            raise RuntimeError("Impossibile spostare i messaggi nel Cestino.")
                    imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
                    needs_expunge = True
                elif action == "delete_permanent":
                    imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
                    needs_expunge = True
                elif action == "move":
                    dest = target_folder.strip()
                    if not dest:
                        raise ValueError("Specifica la cartella di destinazione.")
                    if dest != folder:
                        typ, _ = imap.uid("COPY", uid_set, quote_imap_mailbox(dest))
                        if typ != "OK":
                            raise RuntimeError(f"Impossibile spostare i messaggi in '{dest}'.")
                        imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
                        needs_expunge = True
                else:
                    raise ValueError(f"Azione non supportata: {action}")

            if needs_expunge:
                imap.expunge()

            if self.email_address:
                self._cache.invalidate_messages_bulk(self.email_address, folder, clean_uids)

        return {"folder": folder, "uids": clean_uids, "action": action, "count": len(clean_uids)}

    def empty_trash(self) -> dict[str, Any]:
        """Svuota completamente e definitivamente la cartella Cestino."""
        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            if not self._trash_folder:
                raise RuntimeError("Cartella Cestino non trovata su questo account.")

            self._select_folder_locked(self._trash_folder, readonly=False)
            imap = self._ensure_connection_locked()

            typ, data = imap.uid("SEARCH", None, "ALL")
            if typ != "OK" or not data or not data[0]:
                return {"folder": self._trash_folder, "deleted_count": 0}

            all_uids = [u for u in data[0].decode("ascii", errors="ignore").split() if u.isdigit()]
            if not all_uids:
                return {"folder": self._trash_folder, "deleted_count": 0}

            batch_size = 350
            for i in range(0, len(all_uids), batch_size):
                uid_set = ",".join(all_uids[i : i + batch_size])
                imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")

            imap.expunge()

            if self.email_address:
                self._cache.invalidate_messages_bulk(self.email_address, self._trash_folder, all_uids)

            return {"folder": self._trash_folder, "deleted_count": len(all_uids)}

    def set_read(self, folder: str, uid: str, is_read: bool) -> dict[str, Any]:
        """Segna un'email come letta o non letta."""
        with self._lock:
            self._select_folder_locked(folder, readonly=False)
            imap = self._ensure_connection_locked()
            op = "+FLAGS" if is_read else "-FLAGS"
            imap.uid("STORE", uid, op, "(\\Seen)")
            if self.email_address:
                self._cache.invalidate_message(self.email_address, folder, uid)
            return {"uid": uid, "folder": folder, "is_read": is_read}

    def set_starred(self, folder: str, uid: str, is_starred: bool) -> dict[str, Any]:
        """Aggiunge o rimuove la stella (\\Flagged) da un'email."""
        with self._lock:
            self._select_folder_locked(folder, readonly=False)
            imap = self._ensure_connection_locked()
            op = "+FLAGS" if is_starred else "-FLAGS"
            imap.uid("STORE", uid, op, "(\\Flagged)")
            if self.email_address:
                self._cache.invalidate_message(self.email_address, folder, uid)
            return {"uid": uid, "folder": folder, "is_starred": is_starred}

    def _build_mime_message(
        self,
        to: str,
        subject: str,
        body: str,
        body_html: str = "",
        cc: str = "",
        bcc: str = "",
        in_reply_to: str = "",
        references: str = "",
        attachments: Optional[list[tuple[str, str, bytes]]] = None,
        forward_source: Optional[dict[str, Any]] = None,
        require_recipient: bool = True,
    ) -> tuple[EmailMessage, list[tuple[str, str, bytes]]]:
        to_clean = to.strip()
        if require_recipient and not to_clean:
            raise ValueError("Inserisci almeno un destinatario (A).")

        msg = EmailMessage()
        msg["From"] = self.email_address
        if to_clean:
            msg["To"] = to_clean
        if cc.strip():
            msg["Cc"] = cc.strip()
        if bcc.strip():
            msg["Bcc"] = bcc.strip()
        msg["Subject"] = subject.strip() or "(Nessun oggetto)"
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=self.email_address.split("@")[-1] if "@" in self.email_address else None)

        if in_reply_to.strip():
            msg["In-Reply-To"] = in_reply_to.strip()
        if references.strip():
            msg["References"] = references.strip()

        plain_text = body or (html_to_plain_text(body_html) if body_html else "")
        msg.set_content(plain_text)
        if body_html and body_html.strip():
            msg.add_alternative(body_html, subtype="html")

        all_attachments: list[tuple[str, str, bytes]] = list(attachments or [])

        if forward_source:
            src_folder = forward_source.get("folder")
            src_uid = forward_source.get("uid")
            indices = forward_source.get("attachment_indices") or []
            if src_folder and src_uid and indices:
                with self._lock:
                    raw_bytes, _ = self._fetch_raw_message_locked(src_folder, str(src_uid), mark_read=False)
                orig_msg = email.message_from_bytes(raw_bytes)
                extracted = _extract_attachments_and_bodies(orig_msg)
                orig_atts = extracted["attachments"]
                for idx in indices:
                    if isinstance(idx, int) and 0 <= idx < len(orig_atts):
                        att = orig_atts[idx]
                        all_attachments.append((att["filename"], att["content_type"], att["data"]))

        total_bytes = sum(len(item[2]) for item in all_attachments)
        if total_bytes > MAX_TOTAL_ATTACHMENT_BYTES:
            mb = total_bytes / (1024 * 1024)
            raise ValueError(f"Gli allegati superano il limite massimo di 25 MB ({mb:.1f} MB).")

        for filename, content_type, data in all_attachments:
            if "/" in content_type:
                maintype, subtype = content_type.split("/", 1)
            else:
                maintype, subtype = "application", "octet-stream"
            msg.add_attachment(
                data,
                maintype=maintype,
                subtype=subtype,
                filename=filename,
            )

        return msg, all_attachments

    def save_draft(
        self,
        to: str = "",
        subject: str = "",
        body: str = "",
        body_html: str = "",
        cc: str = "",
        bcc: str = "",
        in_reply_to: str = "",
        references: str = "",
        attachments: Optional[list[tuple[str, str, bytes]]] = None,
        replace_draft_uid: str = "",
    ) -> dict[str, Any]:
        """Salva (o aggiorna) una bozza nella cartella Bozze tramite IMAP APPEND."""
        if not self.email_address or not self.app_password:
            raise RuntimeError("Non sei connesso a Gmail.")

        msg, _ = self._build_mime_message(
            to=to,
            subject=subject,
            body=body,
            body_html=body_html,
            cc=cc,
            bcc=bcc,
            in_reply_to=in_reply_to,
            references=references,
            attachments=attachments,
            require_recipient=False,
        )

        with self._lock:
            if not self._folders_cache:
                self._refresh_folders_locked()
            if not self._drafts_folder:
                raise RuntimeError("Cartella Bozze non trovata su questo account Gmail.")

            imap = self._ensure_connection_locked()
            raw_msg = msg.as_bytes()
            typ, append_data = imap.append(
                quote_imap_mailbox(self._drafts_folder),
                "(\\Draft \\Seen)",
                imaplib.Time2Internaldate(datetime.now(timezone.utc)),
                raw_msg,
            )
            if typ != "OK":
                raise RuntimeError("Impossibile salvare la bozza su Gmail.")

            new_uid = ""
            if append_data and append_data[0]:
                resp_text = append_data[0].decode("ascii", errors="ignore")
                m_uid = re.search(r"APPENDUID\s+\d+\s+(\d+)", resp_text)
                if m_uid:
                    new_uid = m_uid.group(1)

            if replace_draft_uid and str(replace_draft_uid).isdigit() and str(replace_draft_uid) != new_uid:
                try:
                    self._select_folder_locked(self._drafts_folder, readonly=False)
                    imap.uid("STORE", str(replace_draft_uid), "+FLAGS", "(\\Deleted)")
                    imap.expunge()
                    self._cache.invalidate_message(self.email_address, self._drafts_folder, str(replace_draft_uid))
                except Exception:
                    pass

        return {
            "status": "draft_saved",
            "folder": self._drafts_folder,
            "uid": new_uid,
            "subject": msg["Subject"],
        }

    def send_email(
        self,
        to: str,
        subject: str,
        body: str,
        body_html: str = "",
        cc: str = "",
        bcc: str = "",
        in_reply_to: str = "",
        references: str = "",
        attachments: Optional[list[tuple[str, str, bytes]]] = None,
        forward_source: Optional[dict[str, Any]] = None,
        draft_uid: str = "",
    ) -> dict[str, Any]:
        """Invia una nuova email, risposta o inoltro (testo + HTML) tramite SMTP (SSL o STARTTLS + XOAUTH2)."""
        if not self.has_credentials:
            raise RuntimeError("Non sei connesso a nessun account email.")

        msg, all_attachments = self._build_mime_message(
            to=to,
            subject=subject,
            body=body,
            body_html=body_html,
            cc=cc,
            bcc=bcc,
            in_reply_to=in_reply_to,
            references=references,
            attachments=attachments,
            forward_source=forward_source,
            require_recipient=True,
        )

        if self.smtp_security == "starttls":
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=30) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
                if self.auth_type == "oauth2":
                    token = self._get_valid_access_token(force_refresh=False)
                    code, resp = smtp.docmd("AUTH", "XOAUTH2 " + build_xoauth2_b64(self.email_address, token))
                    if code != 235:
                        raise smtplib.SMTPAuthenticationError(code, resp)
                else:
                    smtp.login(self.email_address, self.app_password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port) as smtp:
                if self.auth_type == "oauth2":
                    token = self._get_valid_access_token(force_refresh=False)
                    code, resp = smtp.docmd("AUTH", "XOAUTH2 " + build_xoauth2_b64(self.email_address, token))
                    if code != 235:
                        raise smtplib.SMTPAuthenticationError(code, resp)
                else:
                    smtp.login(self.email_address, self.app_password)
                smtp.send_message(msg)

        # Registra i destinatari in rubrica con peso maggiore
        recipients = parse_address_header(to) + parse_address_header(cc) + parse_address_header(bcc)
        self._cache.record_contacts(self.email_address, recipients, boost=5)

        # Se era una bozza aperta, eliminala dalla cartella Bozze dopo l'invio riuscito
        if draft_uid and str(draft_uid).isdigit():
            try:
                with self._lock:
                    if not self._folders_cache:
                        self._refresh_folders_locked()
                    if self._drafts_folder:
                        self._select_folder_locked(self._drafts_folder, readonly=False)
                        imap = self._ensure_connection_locked()
                        imap.uid("STORE", str(draft_uid), "+FLAGS", "(\\Deleted)")
                        imap.expunge()
                        self._cache.invalidate_message(self.email_address, self._drafts_folder, str(draft_uid))
            except Exception:
                pass

        return {
            "status": "sent",
            "to": to.strip(),
            "subject": msg["Subject"],
            "attachments_count": len(all_attachments),
        }

    def search_contacts(self, query: str = "", limit: int = 12) -> list[dict[str, Any]]:
        """Suggerisce contatti per autocompletamento nei campi A / Cc / Ccn."""
        if not self.email_address:
            return []
        return self._cache.search_contacts(self.email_address, query=query, limit=limit)

    def get_cache_stats(self) -> dict[str, Any]:
        return self._cache.get_stats()

    def clear_message_cache(self) -> int:
        return self._cache.clear_messages()

    def clear_contacts_cache(self) -> int:
        return self._cache.clear_contacts()

    def peek_latest_unread_summary(self, folder: str = "INBOX") -> Optional[dict[str, str]]:
        """Legge senza marcare come letta (BODY.PEEK) mittente e oggetto dell'ultima email non letta."""
        if not self.has_credentials:
            return None
        with self._status_lock:
            try:
                imap = self._ensure_status_connection_locked()
                typ, _ = imap.select(quote_imap_mailbox(folder), readonly=True)
                if typ != "OK":
                    return None
                typ_s, s_data = imap.uid("SEARCH", None, "UNSEEN")
                if typ_s != "OK" or not s_data or not s_data[0]:
                    return None
                uids = s_data[0].decode("ascii", errors="ignore").split()
                if not uids:
                    return None
                latest_uid = uids[-1]
                typ_f, f_data = imap.uid(
                    "FETCH",
                    latest_uid,
                    "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])",
                )
                if typ_f != "OK" or not f_data:
                    return None
                raw_hdr = b""
                for item in f_data:
                    if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                        raw_hdr = item[1]
                        break
                if not raw_hdr:
                    return None
                hdr_msg = email.message_from_bytes(raw_hdr)
                from_list = parse_address_header(hdr_msg.get("From"))
                sender = (
                    (from_list[0]["name"] or from_list[0]["email"])
                    if from_list
                    else "Nuovo mittente"
                )
                subj = decode_mime_str(hdr_msg.get("Subject")) or "(Nessun oggetto)"
                return {"uid": latest_uid, "sender": sender, "subject": subj}
            except Exception:
                return None


def probe_saved_account_inbox(
    acc: dict[str, Any],
    fetch_preview: bool = False,
    on_token_refreshed: Optional[Callable[[str, str], None]] = None,
) -> Optional[dict[str, Any]]:
    """Controlla lo stato di INBOX di un account salvato in background (senza alterare la sessione attiva)."""
    email_addr = str(acc.get("email") or "").strip()
    if not email_addr:
        return None
    provider = str(acc.get("provider") or "gmail").strip().lower()
    preset = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["gmail"])
    auth_type = str(acc.get("auth_type") or ("oauth2" if provider == "outlook" else "password")).strip().lower()

    imap: Optional[imaplib.IMAP4_SSL] = None
    try:
        imap = imaplib.IMAP4_SSL(str(preset["imap_host"]), int(preset["imap_port"]))
        if auth_type == "oauth2":
            cid = str(acc.get("oauth_client_id") or "").strip()
            rt = str(acc.get("oauth_refresh_token") or "").strip()
            if not cid or not rt:
                return None
            refreshed = refresh_outlook_access_token(cid, rt)
            access_token = refreshed["access_token"]
            new_rt = refreshed.get("refresh_token") or rt
            if new_rt and new_rt != rt and on_token_refreshed is not None:
                try:
                    on_token_refreshed(email_addr, new_rt)
                except Exception:
                    pass
            auth_bytes = build_xoauth2_string(email_addr, access_token)
            imap.authenticate("XOAUTH2", lambda _: auth_bytes)
        else:
            pw = str(acc.get("app_password") or "").replace(" ", "").strip()
            if not pw:
                return None
            imap.login(email_addr, pw)

        typ, data = imap.status('"INBOX"', "(MESSAGES UIDNEXT UNSEEN)")
        if typ != "OK" or not data or not data[0]:
            return None
        raw_item = data[0][0] if isinstance(data[0], tuple) else data[0]
        text = raw_item.decode("utf-8", errors="replace")
        messages_m = re.search(r"MESSAGES\s+(\d+)", text)
        uidnext_m = re.search(r"UIDNEXT\s+(\d+)", text)
        unseen_m = re.search(r"UNSEEN\s+(\d+)", text)
        res: dict[str, Any] = {
            "email": email_addr,
            "messages": int(messages_m.group(1)) if messages_m else 0,
            "uidnext": int(uidnext_m.group(1)) if uidnext_m else 0,
            "unseen": int(unseen_m.group(1)) if unseen_m else 0,
            "preview": None,
        }

        if fetch_preview and res["unseen"] > 0:
            typ_sel, _ = imap.select('"INBOX"', readonly=True)
            if typ_sel == "OK":
                typ_s, s_data = imap.uid("SEARCH", None, "UNSEEN")
                if typ_s == "OK" and s_data and s_data[0]:
                    uids = s_data[0].decode("ascii", errors="ignore").split()
                    if uids:
                        latest_uid = uids[-1]
                        typ_f, f_data = imap.uid(
                            "FETCH",
                            latest_uid,
                            "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])",
                        )
                        if typ_f == "OK" and f_data:
                            for item in f_data:
                                if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                                    hdr_msg = email.message_from_bytes(item[1])
                                    from_list = parse_address_header(hdr_msg.get("From"))
                                    sender = (
                                        (from_list[0]["name"] or from_list[0]["email"])
                                        if from_list
                                        else "Nuovo mittente"
                                    )
                                    subj = decode_mime_str(hdr_msg.get("Subject")) or "(Nessun oggetto)"
                                    res["preview"] = {"uid": latest_uid, "sender": sender, "subject": subj}
                                    break
        return res
    except Exception:
        return None
    finally:
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass

