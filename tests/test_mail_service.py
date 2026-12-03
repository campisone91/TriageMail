"""Test unitari, di sicurezza e API per TriageMail."""

from __future__ import annotations

import email
import json
import sys
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend import config as cfg_mod
from backend.mail_service import (
    MailService,
    LocalCache,
    _extract_attachments_and_bodies,
    decode_imap_utf7,
    decode_mime_str,
    encode_imap_utf7,
    html_to_plain_text,
    parse_imap_list_line,
    sanitize_email_html,
    sanitize_filename,
)
from backend.server import SESSION_CSRF_TOKEN, app, mail_service


def _build_sample_email() -> bytes:
    msg = EmailMessage()
    msg["From"] = "Mario Rossi <mario@example.com>"
    msg["To"] = "andrea@gmail.com"
    msg["Cc"] = "luca@example.com"
    msg["Subject"] = "=?UTF-8?B?UmVwb3J0IG1lbnNpbGUgw6ggcHJvbnRv?="  # "Report mensile è pronto"
    msg["Date"] = "Wed, 02 Dec 2026 10:15:00 +0100"
    msg["Message-ID"] = "<abc123@example.com>"
    msg.set_content("Ciao Andrea,\nin allegato trovi il report.")
    msg.add_alternative(
        "<html><body><p>Ciao <b>Andrea</b>, ecco il report.</p><img src='cid:logo1'/></body></html>",
        subtype="html",
    )
    html_part = msg.get_payload()[1]
    html_part.add_related(b"\x89PNG\r\n", maintype="image", subtype="png", cid="<logo1>")
    msg.add_attachment(
        b"PDF-CONTENT-12345",
        maintype="application",
        subtype="pdf",
        filename="report_dicembre.pdf",
    )
    return msg.as_bytes()


def test_decode_mime_str_and_sanitize():
    assert decode_mime_str("=?UTF-8?B?UmVwb3J0IG1lbnNpbGUgw6ggcHJvbnRv?=") == "Report mensile è pronto"
    assert sanitize_filename("fattura:2026/12*.pdf") == "fattura_2026_12_.pdf"
    assert sanitize_filename("CON.txt") == "_CON.txt"


def test_imap_modified_utf7_and_literals():
    original = "[Gmail]/Più importanti & Lavoro"
    encoded = encode_imap_utf7(original)
    assert "&-" in encoded
    assert decode_imap_utf7(encoded) == original

    # Riga standard con Modified UTF-7
    line = b'(\\HasNoChildren \\Important) "/" "[Gmail]/Pi&APk- importanti"'
    parsed = parse_imap_list_line(line)
    assert parsed is not None
    assert parsed["name"] == "[Gmail]/Più importanti"

    # Riga restituita come literal tuple da imaplib
    lit_tuple = (b'(\\HasNoChildren) "/" {18}', b"Contabilit&AOA- 26")
    parsed_lit = parse_imap_list_line(lit_tuple)
    assert parsed_lit is not None
    assert parsed_lit["name"] == "Contabilità 26"


def test_html_sanitizer_and_external_images_blocking():
    dirty_html = """
    <html>
      <head><style>body { color: red; }</style></head>
      <body>
        <script>alert('xss')</script>
        <p onclick="evil()">Testo <b>sicuro</b></p>
        <a href="javascript:alert(1)">Link malevolo</a>
        <a href="https://example.com">Link vero</a>
        <img src="https://tracker.example.com/pixel.png" onerror="evil()" />
      </body>
    </html>
    """
    clean_blocked, has_ext = sanitize_email_html(dirty_html, block_external_images=True)
    assert has_ext is True
    assert "<script" not in clean_blocked
    assert "onclick" not in clean_blocked
    assert "onerror" not in clean_blocked
    assert "javascript:" not in clean_blocked
    assert 'data-ext-src="https://tracker.example.com/pixel.png"' in clean_blocked
    assert 'rel="noopener noreferrer"' in clean_blocked

    # Verifica che html_to_plain_text non includa mai il CSS di <style>
    plain = html_to_plain_text(dirty_html)
    assert "color: red" not in plain
    assert "alert" not in plain
    assert "Testo sicuro" in plain


def test_extract_html_cid_prefix_collision_and_inline_signature():
    msg = EmailMessage()
    msg["From"] = " mittente@example.com"
    msg["To"] = "dest@example.com"
    msg["Subject"] = "CID test"
    msg.set_content("Test")
    msg.add_alternative(
        "<html><body><img src='cid:img1'/><img src='CID:img10'/></body></html>",
        subtype="html",
    )
    html_part = msg.get_payload()[1]
    # Anche se hanno filename (come i loghi nelle firme), essendo inline referenziati non devono finire negli allegati!
    html_part.add_related(b"IMG_ONE", maintype="image", subtype="png", cid="<img1>", filename="logo1.png")
    html_part.add_related(b"IMG_TEN", maintype="image", subtype="png", cid="<img10>", filename="logo10.png")

    extracted = _extract_attachments_and_bodies(email.message_from_bytes(msg.as_bytes()))
    assert len(extracted["attachments"]) == 0
    assert "cid:img1" not in extracted["body_html"].lower()
    # Nessuna corruzione "base64,...0" sul secondo CID
    assert extracted["body_html"].count("data:image/png;base64,") == 2


def test_extract_html_cid_and_attachments():
    raw = _build_sample_email()
    msg = email.message_from_bytes(raw)
    extracted = _extract_attachments_and_bodies(msg)

    assert "Ciao Andrea" in extracted["body_text"]
    assert "data:image/png;base64," in extracted["body_html"]
    assert len(extracted["attachments"]) == 1
    att = extracted["attachments"][0]
    assert att["filename"] == "report_dicembre.pdf"
    assert att["data"] == b"PDF-CONTENT-12345"


def test_save_attachment_to_disk_deduplicates(tmp_path: Path):
    svc = MailService()
    raw = _build_sample_email()

    with patch.object(svc, "_fetch_raw_message_locked", return_value=(raw, "FLAGS (\\Seen)")):
        first = svc.save_attachment_to_disk("INBOX", "42", 0, tmp_path)
        second = svc.save_attachment_to_disk("INBOX", "42", 0, tmp_path)

    assert Path(first["path"]).name == "report_dicembre.pdf"
    assert Path(second["path"]).name == "report_dicembre (1).pdf"
    assert Path(first["path"]).read_bytes() == b"PDF-CONTENT-12345"
    assert Path(second["path"]).read_bytes() == b"PDF-CONTENT-12345"


def test_non_ascii_search_does_not_crash():
    svc = MailService()
    svc._folders_cache = [{"name": "INBOX", "label": "Posta in arrivo", "special": "\\Inbox", "order": 0}]
    mock_imap = MagicMock()
    mock_imap._encoding = "ascii"
    mock_imap.select.return_value = ("OK", [b"1"])
    mock_imap.uid.return_value = ("OK", [b""])

    with patch.object(svc, "_ensure_connection_locked", return_value=mock_imap):
        res = svc.list_messages(folder="INBOX", search="città più €")

    assert res["messages"] == []
    assert res["total"] == 0


def test_delete_message_aborts_if_copy_to_trash_fails():
    svc = MailService()
    svc._folders_cache = [{"name": "[Gmail]/Cestino", "label": "Cestino", "special": "\\Trash", "order": 6}]
    svc._trash_folder = "[Gmail]/Cestino"
    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"1"])
    mock_imap.uid.return_value = ("NO", [b"Copy failed"])

    with patch.object(svc, "_ensure_connection_locked", return_value=mock_imap):
        with pytest.raises(RuntimeError, match="Impossibile spostare"):
            svc.delete_message("INBOX", "99", permanent=False)

    mock_imap.expunge.assert_not_called()


def test_send_html_email_and_draft_save():
    svc = MailService()
    svc.email_address = "andrea@gmail.com"
    svc.app_password = "abcdabcdabcdabcd"
    svc._folders_cache = [{"name": "[Gmail]/Bozze", "label": "Bozze", "special": "\\Drafts", "order": 3}]
    svc._drafts_folder = "[Gmail]/Bozze"
    raw = _build_sample_email()

    mock_smtp = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp

    mock_imap = MagicMock()
    mock_imap.append.return_value = ("OK", [b"[APPENDUID 1 555] (Success)"])

    with (
        patch.object(svc, "_fetch_raw_message_locked", return_value=(raw, "FLAGS (\\Seen)")),
        patch.object(svc, "_ensure_connection_locked", return_value=mock_imap),
        patch("backend.mail_service.smtplib.SMTP_SSL", return_value=mock_smtp_cm),
    ):
        draft_res = svc.save_draft(
            to="bozza@example.com",
            subject="Bozza test",
            body="Testo bozza",
            body_html="<p>Testo <b>bozza</b></p>",
        )
        assert draft_res["status"] == "draft_saved"
        assert draft_res["uid"] == "555"

        res = svc.send_email(
            to="collega@example.com",
            subject="Fwd: Report",
            body="Ti inoltro il report.",
            body_html="<p>Ti inoltro il <b>report</b>.</p>",
            forward_source={"folder": "INBOX", "uid": "42", "attachment_indices": [0]},
        )

    assert res["status"] == "sent"
    assert res["attachments_count"] == 1
    mock_smtp.login.assert_called_once_with("andrea@gmail.com", "abcdabcdabcdabcd")
    mock_smtp.send_message.assert_called_once()


def test_api_serves_frontend_status_and_blocks_csrf():
    mail_service.disconnect()
    client = TestClient(app)

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "TriageMail" in r_root.text

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    data = r_status.json()
    assert data["connected"] is False
    assert data["app"] == "triagemail"
    assert data["csrf_token"] == SESSION_CSRF_TOKEN

    # Endpoint protetto risponde 401 se non connesso
    r_msgs = client.get("/api/messages")
    assert r_msgs.status_code == 401

    # Richiesta mutante senza X-CSRF-Token viene bloccata con 403
    r_no_csrf = client.post("/api/logout", json={"clear_saved": False})
    assert r_no_csrf.status_code == 403

    # Richiesta cross-site viene bloccata anche se avesse il token
    r_cross = client.post(
        "/api/logout",
        json={"clear_saved": False},
        headers={"X-CSRF-Token": SESSION_CSRF_TOKEN, "Origin": "https://evil.example.com"},
    )
    assert r_cross.status_code == 403

    # Richiesta legittima con token valido passa
    r_ok = client.post(
        "/api/logout",
        json={"clear_saved": False},
        headers={"X-CSRF-Token": SESSION_CSRF_TOKEN},
    )
    assert r_ok.status_code == 200

    # /api/open-folder richiede autenticazione (401 se non connesso)
    r_open = client.post(
        "/api/open-folder",
        json={},
        headers={"X-CSRF-Token": SESSION_CSRF_TOKEN},
    )
    assert r_open.status_code == 401


def test_get_folder_status_parses_imap_response():
    svc = MailService()
    mock_imap = MagicMock()
    mock_imap.status.return_value = ("OK", [b'"INBOX" (MESSAGES 42 UIDNEXT 1337 UNSEEN 3)'])

    with patch.object(svc, "_ensure_connection_locked", return_value=mock_imap):
        st = svc.get_folder_status("INBOX")

    assert st == {"folder": "INBOX", "messages": 42, "uidnext": 1337, "unseen": 3}


def test_multi_account_config_dpapi_encryption_and_signature(tmp_path: Path):
    fake_file = tmp_path / ".triagemail_config.json"
    fake_file.write_text(
        json.dumps({"email": "primo@gmail.com", "app_password": "aaaa bbbb cccc dddd", "remember": True}),
        encoding="utf-8",
    )

    with patch.object(cfg_mod, "CONFIG_FILE", fake_file):
        accounts = cfg_mod.list_accounts()
        assert len(accounts) == 1
        assert accounts[0]["email"] == "primo@gmail.com"

        cfg_mod.upsert_account(
            "secondo@gmail.com",
            "1111 2222 3333 4444",
            label="Lavoro",
            signature="Cordiali saluti,\nAndrea",
        )
        accounts2 = cfg_mod.list_accounts(include_secrets=True)
        assert len(accounts2) == 2
        sec = next(a for a in accounts2 if a["email"] == "secondo@gmail.com")
        assert sec["app_password"] == "1111222233334444"
        assert sec["signature"] == "Cordiali saluti,\nAndrea"

        # Verifica che su Windows il file su disco contenga password cifrate con prefisso dpapi:
        if sys.platform == "win32":
            raw_on_disk = fake_file.read_text(encoding="utf-8")
            assert "1111222233334444" not in raw_on_disk
            assert "dpapi:" in raw_on_disk

        remaining = cfg_mod.remove_account("secondo@gmail.com")
        assert len(remaining) == 1
        assert remaining[0]["email"] == "primo@gmail.com"


def test_local_cache_and_contacts(tmp_path: Path):
    cache = LocalCache(db_path=tmp_path / "cache.sqlite3")
    cache.record_contacts(
        "me@gmail.com",
        [{"name": "Mario Rossi", "email": "mario@example.com"}],
        boost=3,
    )
    found = cache.search_contacts("me@gmail.com", "mar")
    assert len(found) == 1
    assert found[0]["email"] == "mario@example.com"
    assert found[0]["name"] == "Mario Rossi"


def test_eml_rfc822_attachment_extraction():
    inner = EmailMessage()
    inner["From"] = "alice@example.com"
    inner["To"] = "bob@example.com"
    inner["Subject"] = "Messaggio interno"
    inner.set_content("Contenuto originale interno.")

    outer = EmailMessage()
    outer["From"] = "carlo@example.com"
    outer["To"] = "andrea@gmail.com"
    outer["Subject"] = "Fwd con allegato EML"
    outer.set_content("Vedi allegato.")
    outer.add_attachment(inner, filename="originale.eml")

    extracted = _extract_attachments_and_bodies(email.message_from_bytes(outer.as_bytes()))
    assert len(extracted["attachments"]) == 1
    assert extracted["attachments"][0]["filename"] == "originale.eml"
    assert b"Contenuto originale interno" in extracted["attachments"][0]["data"]


def test_thread_enrichment_preserves_non_threaded_messages_and_inbox_uids():
    svc = MailService()
    svc.email_address = "andrea@gmail.com"
    svc._folders_cache = [
        {"name": "INBOX", "label": "Posta in arrivo", "special": "\\Inbox", "order": 0},
        {"name": "[Gmail]/Tutti i messaggi", "label": "Tutti i messaggi", "special": "\\All", "order": 4},
    ]
    svc._all_mail_folder = "[Gmail]/Tutti i messaggi"

    inbox_msgs = [
        {
            "uid": "10",
            "thread_id": "99999",
            "folder": "INBOX",
            "from_name": "Mario",
            "from_email": "mario@example.com",
            "to_name": "Andrea",
            "is_from_me": False,
            "subject": "Preventivo",
            "date_iso": "2026-12-02T10:00:00+01:00",
            "date_display": "10:00",
            "is_read": False,
            "is_starred": False,
            "is_draft": False,
            "has_attachments": False,
            "size": 500,
        },
        {
            "uid": "9",
            "thread_id": "",  # Email senza thread_id: non deve mai sparire!
            "folder": "INBOX",
            "from_name": "Sistema",
            "from_email": "noreply@example.com",
            "to_name": "Andrea",
            "is_from_me": False,
            "subject": "Notifica",
            "date_iso": "2026-12-02T09:00:00+01:00",
            "date_display": "09:00",
            "is_read": True,
            "is_starred": False,
            "is_draft": False,
            "has_attachments": False,
            "size": 300,
        },
    ]
    all_mail_msgs = [
        {**inbox_msgs[0], "uid": "501", "folder": "[Gmail]/Tutti i messaggi"},
        {
            **inbox_msgs[0],
            "uid": "502",
            "folder": "[Gmail]/Tutti i messaggi",
            "from_name": "Andrea",
            "from_email": "andrea@gmail.com",
            "is_from_me": True,
            "date_iso": "2026-12-02T10:30:00+01:00",
        },
    ]

    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"2"])
    mock_imap.uid.side_effect = [
        ("OK", [b"9 10"]),  # SEARCH INBOX
        ("OK", [b"501 502"]),  # SEARCH All Mail X-GM-THRID
    ]

    def fake_fetch_headers(folder: str, uids: list[str]):
        return inbox_msgs if folder == "INBOX" else all_mail_msgs

    with (
        patch.object(svc, "_ensure_connection_locked", return_value=mock_imap),
        patch.object(svc, "_fetch_message_headers_locked", side_effect=fake_fetch_headers),
    ):
        res = svc.list_messages(folder="INBOX", include_threads=True)

    assert len(res["messages"]) == 2
    assert res["messages"][0]["uid"] == "10"
    assert res["messages"][0]["folder"] == "INBOX"
    assert res["messages"][0]["thread_count"] == 2
    assert res["messages"][1]["uid"] == "9"


def test_bulk_actions_archive_and_move():
    svc = MailService()
    svc._folders_cache = [
        {"name": "INBOX", "label": "Posta in arrivo", "special": "\\Inbox", "order": 0},
        {"name": "[Gmail]/Tutti i messaggi", "label": "Tutti i messaggi", "special": "\\All", "order": 4},
        {"name": "[Gmail]/Cestino", "label": "Cestino", "special": "\\Trash", "order": 6},
        {"name": "Fatture", "label": "Fatture", "special": None, "order": 100},
    ]
    svc._all_mail_folder = "[Gmail]/Tutti i messaggi"
    svc._trash_folder = "[Gmail]/Cestino"
    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"2"])
    mock_imap.uid.return_value = ("OK", [b"Done"])

    with patch.object(svc, "_ensure_connection_locked", return_value=mock_imap):
        r_arch = svc.bulk_action("INBOX", ["11", "12"], "archive")
        assert r_arch["count"] == 2

        # Ripristino da Cestino verso Tutti i messaggi (Archivia) o altra cartella (Drag & Drop)
        r_untrash = svc.bulk_action("[Gmail]/Cestino", ["21"], "archive")
        assert r_untrash["count"] == 1

        r_move = svc.bulk_action("INBOX", ["15"], "move", target_folder="Fatture")
        assert r_move["action"] == "move"
        assert r_move["count"] == 1


def test_window_focus_endpoint_and_webview_import():
    import app as desktop_entry
    import webview  # noqa: F401

    client = TestClient(app)
    # Chiamata locale da seconda istanza (senza Origin browser) funziona
    r_focus = client.post("/api/window/focus", json={})
    assert r_focus.status_code == 200
    assert "focused" in r_focus.json()

    # Chiamata cross-origin malevola viene bloccata
    r_evil = client.post("/api/window/focus", json={}, headers={"Origin": "https://evil.example.com"})
    assert r_evil.status_code == 403
    assert callable(desktop_entry.run_native_window)


def test_group_messages_by_sender_and_subject():
    svc = MailService()
    svc._folders_cache = [{"name": "INBOX", "label": "Posta in arrivo", "special": "\\Inbox", "order": 0}]

    fetch_items = [
        (
            b"1 (UID 101 FLAGS (\\Seen) RFC822.SIZE 1000 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {90}",
            b"From: Newsletter <INFO@shop.it>\r\nSubject: Sconti Invernali\r\nDate: Wed, 02 Dec 2026 10:00:00 +0100\r\n\r\n",
        ),
        b")",
        (
            b"2 (UID 102 FLAGS () RFC822.SIZE 1200 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {90}",
            b"From: info@shop.it\r\nSubject: Sconti Invernali\r\nDate: Wed, 02 Dec 2026 11:00:00 +0100\r\n\r\n",
        ),
        b")",
        (
            b"3 (UID 103 FLAGS () RFC822.SIZE 800 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {90}",
            b"From: info@shop.it\r\nSubject: Ordine spedito\r\nDate: Wed, 02 Dec 2026 12:00:00 +0100\r\n\r\n",
        ),
        b")",
        (
            b"4 (UID 104 FLAGS (\\Seen) RFC822.SIZE 500 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {90}",
            b"From: Banca <alert@banca.it>\r\nSubject: Estratto conto\r\nDate: Wed, 02 Dec 2026 09:00:00 +0100\r\n\r\n",
        ),
        b")",
    ]

    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"4"])
    mock_imap.uid.side_effect = [
        ("OK", [b"101 102 103 104"]),  # SEARCH
        ("OK", fetch_items),  # FETCH headers
    ]

    with patch.object(svc, "_ensure_connection_locked", return_value=mock_imap):
        grouped = svc.group_messages_by_sender(folder="INBOX")

    assert grouped["scanned_messages"] == 4
    assert grouped["senders_count"] == 2
    assert grouped["subjects_count"] == 3

    top_sender = grouped["senders"][0]
    assert top_sender["sender_email"] == "info@shop.it"
    assert top_sender["sender_name"] == "Newsletter"
    assert top_sender["count"] == 3
    assert top_sender["unread_count"] == 2
    assert len(top_sender["subjects"]) == 2
    assert top_sender["subjects"][0]["subject"] == "Sconti Invernali"
    assert top_sender["subjects"][0]["count"] == 2
    assert set(top_sender["subjects"][0]["uids"]) == {"101", "102"}
    assert top_sender["subjects"][1]["subject"] == "Ordine spedito"
    assert top_sender["subjects"][1]["count"] == 1


def test_bulk_delete_batches_large_uid_lists_and_route_not_shadowed():
    svc = MailService()
    svc._folders_cache = [
        {"name": "INBOX", "label": "Posta in arrivo", "special": "\\Inbox", "order": 0},
        {"name": "[Gmail]/Cestino", "label": "Cestino", "special": "\\Trash", "order": 6},
    ]
    svc._trash_folder = "[Gmail]/Cestino"

    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"800"])
    mock_imap.uid.return_value = ("OK", [b"Done"])

    large_uids = [str(i) for i in range(1, 801)]  # 800 UID -> 3 batch da 350 + 350 + 100
    with patch.object(svc, "_ensure_connection_locked", return_value=mock_imap):
        res = svc.bulk_action("INBOX", large_uids, "trash")

    assert res["count"] == 800
    # 3 COPY + 3 STORE = 6 chiamate uid, e un solo EXPUNGE finale
    assert mock_imap.uid.call_count == 6
    mock_imap.expunge.assert_called_once()

    # Verifica che /api/messages/grouped-by-sender non venga catturato da /api/messages/{uid}
    mail_service.disconnect()
    client = TestClient(app)
    r = client.get("/api/messages/grouped-by-sender")
    assert r.status_code == 401


def test_empty_trash_and_app_icon():
    import app as desktop_entry

    assert desktop_entry.APP_ICON_PATH.is_file()
    assert desktop_entry.APP_ICON_PATH.stat().st_size > 1000

    svc = MailService()
    svc._folders_cache = [
        {"name": "[Gmail]/Cestino", "label": "Cestino", "special": "\\Trash", "order": 6}
    ]
    svc._trash_folder = "[Gmail]/Cestino"

    mock_imap = MagicMock()
    mock_imap.select.return_value = ("OK", [b"3"])
    mock_imap.uid.side_effect = [
        ("OK", [b"501 502 503"]),  # SEARCH ALL
        ("OK", [b"Done"]),  # STORE +FLAGS (\Deleted)
    ]

    with patch.object(svc, "_ensure_connection_locked", return_value=mock_imap):
        res = svc.empty_trash()

    assert res["folder"] == "[Gmail]/Cestino"
    assert res["deleted_count"] == 3
    mock_imap.expunge.assert_called_once()



