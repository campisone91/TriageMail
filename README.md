# TriageMail `v2.6.0`

![Versione](https://img.shields.io/badge/versione-v2.6.0-4f8cff)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![Piattaforma](https://img.shields.io/badge/Windows-10%20%2F%2011%20Desktop-0078D6)
![Sicurezza](https://img.shields.io/badge/Segreti-Windows%20DPAPI-10b981)

Un client email desktop completo, sicuro e moderno, scritto in Python (**FastAPI + IMAP/SMTP + SQLite**) con finestra nativa Windows (**WebView2 / WinForms**) e interfaccia grafica ridimensionabile a 3 colonne. Supporta **Gmail** (App Password) e account personali **Outlook / Live / Hotmail / MSN** (OAuth 2.0 XOAUTH2).

---

## Funzionalità Principali

- **Installazione Guidata al Primo Avvio**: all'apertura su un nuovo PC verifica e installa automaticamente **Python 3**, **Microsoft Edge WebView2 Runtime**, l'ambiente isolato **`.venv`**, i pacchetti di `requirements.txt` e l'eseguibile nativo `TriageMail.exe` con barra di avanzamento e log in tempo reale.
- **Finestra Desktop Nativa (`TriageMail.exe`) & Esecuzione in Background (System Tray)**: si apre come applicazione desktop standalone con icona nella barra di sistema; cliccando `X` può restare attiva in background nella **System Tray** continuando a monitorare tutti gli account configurati e inviando **notifiche desktop di Windows** all'arrivo di nuove email.
- **Pannello Impostazioni Generali completo (scorciatoia `,`)**: configurazione centralizzata a 5 schede per:
  - *Generale e Aspetto*: tema (*Scuro*, *Chiaro*, *Automatico di sistema*), densità lista (*Confortevole*, *Standard*, *Compatta*), dimensione testo lettura, email per pagina, avvio automatico con Windows e avvio ridotto in System Tray.
  - *Lettura e Privacy*: vista conversazioni (*Thread*), marcatura automatica come letta (*Subito*, *Dopo 2 secondi*, *Manuale*), azione dopo eliminazione/archiviazione, conferma spostamento nel Cestino, blocco immagini remote e cartella predefinita allegati.
  - *Notifiche e Background*: chiusura in System Tray, notifiche desktop, controllo in background di tutti gli account salvati, anteprima mittente/oggetto, suono discreto, frequenza di controllo (10s – 5 min) e test notifica immediato.
  - *Account, Colori e Firme*: personalizzazione per ciascun profilo di **colore distintivo** (12 colori rapidi + selettore libero), nome visualizzato, cartella allegati dedicata e firma automatica.
  - *Microsoft OAuth2 e Dati*: selezione modalità Client ID Microsoft (standard locale protetto o personalizzato) e gestione/pulizia della cache locale SQLite.
- **Sicurezza locale avanzata**: cifratura trasparente su disco di **App Password**, **Refresh Token OAuth2** e **Client ID Microsoft** tramite **Windows DPAPI** (`CryptProtectData`, legati esclusivamente all'utente Windows corrente e oscurati/non copiabili nella UI), protezione **CSRF + Origin / Sec-Fetch-Site** e sanitizzazione HTML lato server contro XSS e tracking pixel.
- **Pagina Raggruppa per Mittente e Oggetto**: vista dedicata che analizza le email di una cartella raggruppandole per *indirizzo mittente* e per *oggetto*, mostrando conteggio e peso totale per ogni gruppo con **eliminazione massiva in blocco**.
- **Drag & Drop tra cartelle & Azioni Bulk**: trascina singole email, conversazioni o selezioni multiple direttamente su *Cestino*, *Spam*, *Archivio / Tutti i messaggi*, *Speciali*, *Posta in arrivo* o *etichette personalizzate*.
- **Editor Rich Text (HTML), Bozze & Allegati**: composizione formattata, citazione fedele in *Rispondi / Rispondi a tutti / Inoltra*, sincronizzazione **Bozze** via IMAP, **anteprima integrata** (PDF, immagini, testo), drag & drop allegati con indicatore 25 MB, salvataggio rapido su PC e rubrica contatti automatica.

---

## Installazione e Avvio

### 1. Primo avvio guidato automatico (Consigliato)
Su Windows 10/11 non è richiesto alcun comando manuale da terminale:

```powershell
git clone git@github.com:campisone91/TriageMail.git
cd TriageMail
```

- Fai doppio clic su **`Avvia_TriageMail.bat`** (oppure su **`TriageMail.exe`** se già presente, o esegui `python app.py`).
- Al primo avvio si aprirà automaticamente la finestra **Installazione Guidata Primo Avvio** che configurerà `.venv`, dipendenze, WebView2 Runtime e compilerà `TriageMail.exe`.
- Per forzare in qualsiasi momento la verifica/riparazione delle dipendenze:
  ```powershell
  .\TriageMail.exe --setup
  # oppure
  python app.py --setup
  ```

### 2. Configurazione manuale da terminale (Alternativa)
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\pythonw.exe app.py
```

### 3. Utilizzo con System Tray e opzioni CLI
- Con **Chiudi in background** attivo (predefinito nelle Impostazioni), il pulsante `X` nasconde la finestra nella **System Tray** mantenendo attivo il monitoraggio email.
- Fai **doppio clic** sull'icona in System Tray (o clicca su una notifica email) per riaprire la finestra; usa **tasto destro → Esci completamente** (oppure *Menu Account → Chiudi applicazione*) per terminare del tutto il processo.
- Opzioni da riga di comando supportate da `app.py` / `TriageMail.exe`:
  - `--minimized` — avvia l'app direttamente ridotta nella System Tray
  - `--setup` — apre l'installazione guidata di verifica/riparazione dipendenze
  - `--browser` — apre l'interfaccia nel browser invece della finestra desktop nativa (`app.py`)
  - `--port 8765` — specifica la porta locale del server API (`app.py`)

### 4. (Opzionale) Ricompilare manualmente `TriageMail.exe`
```powershell
$wv = ".\.venv\Lib\site-packages\webview\lib"
C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /platform:x64 /optimize+ `
  /out:TriageMail.exe /win32icon:frontend\app_icon.ico `
  /r:System.Windows.Forms.dll /r:System.Drawing.dll `
  "/r:$wv\Microsoft.Web.WebView2.Core.dll" "/r:$wv\Microsoft.Web.WebView2.WinForms.dll" `
  backend\native_launcher.cs
```

---

## Configurazione Account

### Gmail (Password per le app — 1 minuto)
Per gli account Gmail è richiesta una **Password per le app** di 16 caratteri per l'accesso IMAP/SMTP:

1. Attiva la **Verifica in due passaggi** nel tuo Account Google.
2. Apri [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Inserisci un nome (es. `TriageMail`) e clicca **Crea**.
4. Incolla la password di 16 caratteri nella schermata di login di TriageMail (viene cifrata localmente con Windows DPAPI).

### Outlook / Live / Hotmail personali (OAuth 2.0 XOAUTH2)
Microsoft richiede **OAuth 2.0 (Device Code Flow + XOAUTH2)** per IMAP/SMTP sugli account personali (`@outlook.*`, `@live.*`, `@hotmail.*`, `@msn.com`):

- **Se il Client ID standard locale è già registrato sul PC**: seleziona **Outlook / Live**, lascia attiva l'opzione **Usa standard integrato**, clicca **Accedi con Microsoft (OAuth2)** e conferma il codice mostrato su `microsoft.com/devicelogin`.
- **Per configurare un proprio Client ID Microsoft (Azure / Entra ID)**:
  1. Apri [portal.azure.com](https://portal.azure.com) → **App registrations** → **New registration**.
  2. Nome: `TriageMail` · Tipo account: **Personal Microsoft accounts only** (lascia vuoto il Redirect URI) → **Register**.
  3. In **Authentication** imposta **Allow public client flows = Yes** e clicca **Save**.
  4. In TriageMail apri **Impostazioni → Microsoft OAuth2 e Dati** (oppure scegli *Usa Client ID personalizzato* nella schermata di login) e inserisci l'**Application (client) ID**: verrà cifrato su disco con **Windows DPAPI** e rimarrà sempre nascosto e non copiabile.

---

## Scorciatoie da Tastiera

| Tasto | Azione |
| :--- | :--- |
| `C` | Scrivi nuova email |
| `/` | Cerca email nella cartella corrente |
| `J` / `↓` · `K` / `↑` | Email successiva / precedente |
| `R` / `A` / `F` | Rispondi / Rispondi a tutti / Inoltra |
| `E` | Archivia email |
| `S` / `U` | Aggiungi o rimuovi stella / Segna letta o non letta |
| `Canc` | Sposta nel Cestino |
| `,` | Apri Pannello Impostazioni Generali |
| `?` | Mostra guida scorciatoie |
| `Ctrl + Invio` | Invia email in composizione |

---

## Test Automatici

```powershell
cd TriageMail
.\.venv\Scripts\python.exe -m pytest -v
```
