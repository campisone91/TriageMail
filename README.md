# TriageMail

Un client email desktop completo, sicuro e moderno, scritto in Python (**FastAPI + IMAP/SMTP + SQLite**) con interfaccia grafica ridimensionabile a 3 colonne. Attualmente configurato per account **Gmail** (IMAP/SMTP) e predisposto per estensioni future ad altri provider.

## Funzionalità Principali
- **Finestra Desktop Nativa Windows (`TriageMail.exe` / WebView2)**: si apre come vera applicazione desktop standalone (indipendente dal browser) e chiude automaticamente anche il processo Python quando chiudi la finestra.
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

## Requisito attuale: Password per le app di Gmail (1 minuto)
Per gli account Gmail è richiesta una **Password per le app** di 16 caratteri per l'accesso IMAP/SMTP:

1. Attiva la **Verifica in due passaggi** nel tuo Account Google.
2. Apri [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Inserisci un nome (es. `TriageMail`) e clicca **Crea**.
4. Copia la password di 16 caratteri generata da Google e inseriscila nella schermata di login dell'app.

---

## Installazione e Avvio

### 1. Configurazione ambiente Python
```powershell
git clone git@github.com:campisone91/TriageMail.git
cd TriageMail
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Avvio rapido
- **Finestra desktop nativa (Windows)**: fai doppio clic su **`TriageMail.exe`** (se già compilato) oppure avvia da terminale:
  ```powershell
  .\.venv\Scripts\pythonw.exe app.py
  ```
- Chiudendo la finestra dell'app (`X`), la sessione IMAP e il processo Python terminano automaticamente in modo pulito.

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
