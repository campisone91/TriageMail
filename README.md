# TriageMail

Un client email desktop completo, sicuro e moderno, scritto in Python (**FastAPI + IMAP/SMTP + SQLite**) con interfaccia grafica ridimensionabile a 3 colonne. Supporta **Gmail** (App Password) e account personali **Outlook / Live / Hotmail** (OAuth 2.0 XOAUTH2).

## Funzionalità Principali
- **Finestra Desktop Nativa Windows (`TriageMail.exe` / WebView2) & System Tray**: si apre come vera applicazione desktop standalone con icona nella barra di sistema; può essere **chiusa in background nella System Tray** (configurabile) continuando a monitorare tutti gli account e inviando **notifiche desktop di Windows** all'arrivo di nuove email.
- **Pannello Impostazioni Generali completo (scorciatoia `,`)**: configurazione centralizzata di *Tema (Scuro / Chiaro / Sistema)*, *Densità lista*, *Dimensione testo lettura*, *Email per pagina*, *Avvio automatico con Windows*, *Comportamento apertura/eliminazione*, *Privacy immagini remote*, *Frequenza e anteprima notifiche*, *Client ID Microsoft (Standard integrato o Personalizzato)* e *Manutenzione cache SQLite*.
- **Colori personalizzati per ogni account**: imposta un colore distintivo per ciascun account (tramite palette rapida o selettore libero) visibile su avatar, barra laterale, selettore account, intestazione composizione e notifiche.
- **Drag & Drop tra cartelle**: trascina singole email, intere conversazioni o selezioni multiple direttamente su *Cestino*, *Spam*, *Tutti i messaggi (Archivia)*, *Speciali*, *Posta in arrivo* o *etichette personalizzate*.
- **Pagina Raggruppa per Mittente e Oggetto**: vista dedicata che analizza tutte le email di una cartella raggruppandole per *indirizzo mittente* e, a parità di mittente, per *subject*, mostrando il conteggio esatto per ogni gruppo e permettendo l'**eliminazione massiva in blocco** della selezione.
- **Multi-account sicuro**: gestione di più account con cifratura locale automatica delle App Password tramite **Windows DPAPI** (`CryptProtectData`), colori account e **firma personalizzata** per ciascun profilo.
- **Lettura sicura & Privacy**: sanitizzazione HTML lato server contro XSS, supporto immagini inline (`cid:`) e blocco preventivo dei **tracking pixel / immagini esterne** con pulsante *"Mostra immagini esterne"*.
- **Conversazioni complete (Thread)**: raggruppamento conversazioni nella lista + navigazione rapida tra tutti i messaggi del thread nel pannello di lettura.
- **Editor Rich Text (HTML) & Bozze**: composizione formattata (grassetto, corsivo, liste, link), citazione HTML fedele in *Rispondi / Rispondi a tutti / Inoltra*, salvataggio e modifica delle **Bozze** sincronizzate via IMAP.
- **Azioni Multiple (Bulk Actions)**: selezione multipla per *Archivia*, *Segna letta/non letta*, *Segnala Spam*, *Sposta in cartella/etichetta* ed *Elimina*.
- **Allegati avanzati**: *Anteprima integrata* (PDF, immagini, testo), *Drag & Drop* in composizione con indicatore limite 25 MB, download singolo dal browser e salvataggio rapido su PC (`Salva su PC` / `Salva tutti su PC`).
- **Rubrica automatica & Scorciatoie da tastiera**: autocompletamento contatti nei campi `A / Cc / Ccn`, cache locale SQLite per apertura istantanea delle email già lette, badge contatori non lette in tempo reale (`● Live`), notifiche desktop e scorciatoie da tastiera (premi `?` nell'app).

---

## Configurazione Account

### Gmail (Password per le app — 1 minuto)
Per gli account Gmail è richiesta una **Password per le app** di 16 caratteri per l'accesso IMAP/SMTP:

1. Attiva la **Verifica in due passaggi** nel tuo Account Google.
2. Apri [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Inserisci un nome (es. `TriageMail`) e clicca **Crea**.
4. Copia la password di 16 caratteri generata da Google e inseriscila nella schermata di login dell'app.

### Outlook / Live / Hotmail personali (OAuth 2.0)
Microsoft richiede **OAuth 2.0 (XOAUTH2)** per IMAP/SMTP sugli account personali (`@outlook.*`, `@live.*`, `@hotmail.*`, `@msn.com`):

- **Modalità rapida (Predefinita)**: TriageMail include già un **Client ID Microsoft standard integrato** pronto all'uso. Ti basta selezionare **Outlook / Live**, cliccare **Accedi con Microsoft (OAuth2)** e confermare il codice su `microsoft.com/devicelogin`.
- **Modalità Client ID personalizzato (Opzionale, dal Pannello Impostazioni o al Login)**:
  1. Apri [portal.azure.com](https://portal.azure.com) → **App registrations** → **New registration**.
  2. Nome: `TriageMail` · Tipo account: **Personal Microsoft accounts only** → **Register**.
  3. In **Authentication** abilita **Allow public client flows = Yes** e salva.
  4. In TriageMail apri **Impostazioni → Microsoft OAuth2 e Dati** (oppure seleziona *Usa Client ID personalizzato* nel login) e incolla il tuo **Application (client) ID**. Il refresh token viene cifrato localmente con **Windows DPAPI**.

---

## Installazione e Avvio (Primo Avvio Guidato Automatico)

### 1. Installazione guidata automatica (Consigliata)
Al **primo avvio** su un nuovo PC non è necessario installare nulla manualmente da terminale:
- Fai doppio clic su **`TriageMail.exe`** oppure su **`Avvia_TriageMail.bat`** (oppure esegui `python app.py`).
- Se mancano dipendenze, si apre automaticamente la finestra **Installazione Guidata Primo Avvio**, che verifica e configura passo-passo con barra di avanzamento e log in tempo reale:
  1. **Python 3 (3.10+)** (rilevamento automatico o installazione tramite `winget` / installer ufficiale)
  2. **Microsoft Edge WebView2 Runtime**
  3. **Ambiente virtuale isolato (`.venv`)**
  4. **Librerie Python (`requirements.txt`)** e compilazione automatica del launcher nativo `TriageMail.exe`.
- Puoi riaprire in qualsiasi momento la procedura di verifica/riparazione dipendenze avviando `TriageMail.exe --setup` oppure `python app.py --setup`.

### 2. Configurazione manuale da terminale (Alternativa)
```powershell
git clone git@github.com:campisone91/TriageMail.git
cd TriageMail
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### 3. Avvio rapido e System Tray
- **Finestra desktop nativa (Windows)**: fai doppio clic su **`TriageMail.exe`** o **`Avvia_TriageMail.bat`**, oppure avvia da terminale:
  ```powershell
  .\.venv\Scripts\pythonw.exe app.py
  ```
- Con l'opzione **Chiudi in background** attiva (predefinita nelle Impostazioni), cliccando `X` l'app rimane attiva nella System Tray di Windows per ricevere le notifiche email; per chiuderla del tutto usa tasto destro sull'icona in basso a destra → *Esci completamente* o *Chiudi applicazione* dal menu account.

### 3. (Opzionale) Compilare `TriageMail.exe` su Windows
```powershell
$wv = ".\.venv\Lib\site-packages\webview\lib"
C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /platform:x64 /optimize+ `
  /out:TriageMail.exe /win32icon:frontend\app_icon.ico `
  /r:System.Windows.Forms.dll /r:System.Drawing.dll `
  "/r:$wv\Microsoft.Web.WebView2.Core.dll" "/r:$wv\Microsoft.Web.WebView2.WinForms.dll" `
  backend\native_launcher.cs
```

---

## Test automatici
```powershell
cd TriageMail
.\.venv\Scripts\python.exe -m pytest -v
```
