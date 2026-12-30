# Charizard Sniper

Controlla eBay, Vinted e Subito e ti avvisa su Telegram (con foto e bottone "Apri annuncio") quando compare:

1. **Charizard giapponese 1996 NO RARITY**: set base giapponese, prima tiratura, *senza* simbolo di rarità in basso a destra.
2. **Charizard italiano set base PRIMA EDIZIONE**: 4/102 con il timbro rotondo "EDIZIONE 1" a sinistra sotto l'illustrazione.

Al primo avvio analizza gli annunci **già online**; poi controlla i **nuovi** ogni ~90 secondi e ripete la scansione completa ogni 6 ore.

## Limiti da sapere prima

- **Non è istantaneo.** Nessuna piattaforma avvisa in tempo reale: lo script controlla a intervalli (eBay ~90 s, limite API 5.000 chiamate/giorno; Vinted e Subito ~90 s).
- **Vinted e Subito non hanno API pubbliche.** Lo script usa le loro API interne: funziona, ma possono bloccarti (soprattutto da server/VPS) o cambiare il sito e rompere il connettore. Se succede ricevi un avviso ⚠️ su Telegram e trovi i dettagli nel log. L'accesso automatizzato non è previsto dai loro termini d'uso: il rischio concreto è il blocco temporaneo dell'IP (lo script non usa il tuo account).
- **Il testo non certifica la carta.** Lo script legge titolo e descrizione e, se attivi la verifica AI, le foto. Non può dire se una carta è falsa: per pezzi da migliaia di euro conta la gradazione PSA/CGC/BGS o un controllo dal vivo.

## 0. Attivazione senza computer (GitHub Actions, gratis)

Lo script gira sui server di GitHub ogni 5 minuti (nei momenti di carico GitHub può ritardare i giri), salva tra un giro e l'altro gli annunci già visti e ti scrive su Telegram. Si configura tutto da telefono.

1. **Telegram:** @BotFather → `/newbot` → copia il token. Apri il tuo bot e premi **Avvia**.
2. **GitHub:** crea un account su github.com → **+** → **New repository** → nome `charizard-sniper`, **Public**, senza README → **Create**. Deve essere pubblico perché i minuti di esecuzione siano gratis e illimitati; le chiavi restano comunque segrete.
3. **Segreti:** nel repository → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**:
   - `TELEGRAM_BOT_TOKEN` = il token del punto 1 (obbligatorio)
   - `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` = chiavi eBay (punto 3 più sotto; si possono aggiungere dopo)
   - `ANTHROPIC_API_KEY` = facoltativo, per la verifica delle foto
4. **Caricare il codice:** collega GitHub a Claude e lo carica Claude, oppure carica i file del pacchetto da un computer.
5. **Avvio:** repository → **Actions** → **Charizard Sniper** → **Run workflow**. Su Telegram arrivano "collegato", "attivo" e le scansioni iniziali.

Il `chat_id` viene preso in automatico dalla chat che ha premuto Avvia. I segreti aggiunti dopo valgono dal giro successivo. Vinted e Subito bloccano spesso gli IP dei server: se succede ricevi un ⚠️, e per quelle due piattaforme ti conviene usare anche le ricerche salvate delle loro app.

## 1. Installazione su un computer

Serve Python 3.11 o più recente.

```bash
cd charizard_sniper
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp config.example.toml config.toml # Windows: copy config.example.toml config.toml
```

## 2. Bot Telegram (5 minuti)

1. Su Telegram apri **@BotFather** → `/newbot` → scegli un nome → copia il **token**.
2. Apri il tuo nuovo bot e premi **Avvia**.
3. Incolla il token in `config.toml` → `[telegram] bot_token`.
4. Lancia `python main.py --telegram-setup`: stampa il tuo **chat_id** e ti manda un messaggio di prova. Copialo in `chat_ids = ["..."]`.

Per avvisare più persone, create un gruppo, aggiungete il bot e ripetete il punto 4.

## 3. Chiavi eBay (15 minuti, gratis)

1. Registrati su https://developer.ebay.com.
2. **Application Keys** → crea un keyset **Production**.
3. eBay può chiederti di configurare le notifiche "Marketplace Account Deletion": per uso personale puoi chiedere l'esenzione, perché non conservi dati di utenti eBay.
4. Copia **App ID** → `client_id` e **Cert ID** → `client_secret`.

Senza chiavi eBay lo script funziona lo stesso, solo su Vinted e Subito.

## 4. Prova

```bash
python main.py --check "Charizard 1a edizione ita set base"   # come verrebbe classificato un titolo
python main.py --once --dry-run                                # un giro vero, stampa a schermo senza Telegram
python main.py                                                 # avvio normale
```

## 5. Farlo girare 24/7

| Dove | Pro | Contro |
|---|---|---|
| **PC di casa** | IP di casa: Vinted e Subito bloccano poco | deve restare acceso |
| **Raspberry Pi** (consigliato) | consuma poco, IP di casa | da comprare (~60 €) |
| **VPS** (Hetzner ecc.) | sempre acceso | Vinted e Subito bloccano spesso gli IP dei server: serve un proxy residenziale (`proxy` in config) |

- **Raspberry/Linux:** usa `charizard-sniper.service` (istruzioni dentro il file).
- **Windows:** Utilità di pianificazione → Crea attività → "All'avvio del computer" → programma `C:\...\charizard_sniper\.venv\Scripts\pythonw.exe`, argomento `main.py`, cartella `C:\...\charizard_sniper`.

## 6. Come leggere gli avvisi

| Simbolo | Significato |
|---|---|
| 🔥 | match forte: il testo dice esplicitamente ciò che cerchi |
| 🟡 | possibile: plausibile ma non dichiarato, guarda la foto |
| ✅🔥 | l'AI ha visto nella foto l'assenza della stella / il timbro EDIZIONE 1 |
| 🆕 / 📦 / 🔎 | annuncio nuovo / già online al primo avvio / trovato nella scansione periodica |
| 📉 | un annuncio già segnalato è sceso di prezzo |
| ⚠️ | una piattaforma non risponde (probabile blocco) |
| 📊 | report giornaliero: conferma che lo script è vivo |

Ogni annuncio viene segnalato una volta sola (database `sniper.db`).

## 7. Cosa riconosce

**Giapponese No Rarity**: nome (Charizard, リザードン, Dracaufeu, Glurak, errori comuni) + lingua giapponese + "no rarity / senza simbolo / sans symbole / ohne Seltenheitssymbol / 初版 / マークなし / first print". Se manca la dicitura ma c'è "1996 / base / No.006 / 旧裏 / LV.76" → 🟡 possibile.

**Italiana Prima Edizione**: "prima edizione / 1a / 1° / 1ª edizione / edizione 1 / 1st edition / 1 ed." + "ita / italiano". Su Subito e sugli annunci dall'Italia la lingua non scritta è accettata, con avviso. Scarta: "unlimited", "non è prima edizione", "senza timbro", altre lingue, shadowless.

**Scarta sempre**: falsi/proxy/replica/custom/metallo (ma non "non è un falso" o "no fake"), peluche e gadget, e le altre carte Charizard: VMAX, V, ex, GX, Celebrations, 25th, Evoluzioni/Evolutions, 151, Classic CLL, CP6 20th, Base Set 2, Charizard Oscuro, Charizard di Blaine, Legendary Collection, promo e simili.

**Cosa può sfuggire**: annunci senza "Charizard" (o nomi equivalenti) né nel titolo né nella descrizione, e annunci che descrivono la carta solo con le foto. Il 🟡 sul giapponese serve proprio a pescare chi non sa di avere una No Rarity.

## 8. Verifica foto con AI (facoltativa)

Con `[vision] enabled = true` e una chiave API di https://console.anthropic.com, Claude guarda fino a 3 foto dei casi dubbi:
- giapponese: c'è la stella di rarità in basso a destra?
- italiana: c'è il timbro EDIZIONE 1? Il testo è in italiano?

Se l'AI conferma, il 🟡 diventa ✅🔥; se smentisce con sicurezza, l'avviso non parte. I match forti 🔥 arrivano **sempre**: l'AI aggiunge solo il suo parere. È a consumo: `max_checks_per_day` fa da tetto alla spesa. Con foto piccole o sfocate l'AI risponde "non sicuro".

## 9. Problemi comuni

- **⚠️ Vinted/Subito HTTP 403 o 429**: installa `curl_cffi`, porta `poll_seconds` a 120–180, usa una connessione di casa o imposta `proxy`.
- **eBay 429**: limite giornaliero raggiunto; riduci `marketplaces` o `deep_queries`.
- **Troppi 🟡**: metti `notify_possible = false` o attiva la verifica AI.
- **Test**: `python -m pytest -q`.
