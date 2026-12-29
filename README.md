# 📚 Wishlist Manager

Een webgebaseerde wishlist manager die automatisch boeken/ebooks zoekt in Spotweb en toevoegt aan SABnzbd.

## ✨ Nieuwe Features

- 🌐 **Web Interface** - Beheer je wishlist via een moderne webinterface
- 📧 **Email Integratie** - Voeg items toe via Gmail
- 📱 **Instagram** - Deel een post naar een iOS-Opdracht en zet de boeken erin op je wishlist
- 🗄️ **Database** - SQLite database voor betere tracking en status management
- 📊 **Status Tracking** - Zie de status van elk item (pending, searching, found, failed)
- 📝 **Activity Logs** - Volg alle activiteit in real-time
- 🔐 **Beveiliging** - Basic authentication voor web toegang

## 🏗️ Architectuur

```
┌─────────────┐
│  Web UI     │ ← Beheer wishlist via browser
└──────┬──────┘
       │
┌──────▼──────┐
│  REST API   │ ← Flask applicatie
└──────┬──────┘
       │
   ┌───┴────┐
   ▼        ▼
┌──────┐ ┌──────────┐
│ DB   │ │  Email   │ ← Gmail IMAP monitoring
└───┬──┘ │  Monitor │
    │    └─────┬────┘
    │          │
    └────┬─────┘
         ▼
    ┌─────────┐
    │ Worker  │ ← Zoekt in Spotweb
    └────┬────┘
         │
    ┌────┴────┐
    ▼         ▼
┌─────────┐ ┌──────────┐
│Spotweb  │ │ SABnzbd  │
└─────────┘ └──────────┘
```

## 🚀 Snelstart (Synology)

### 1. Voorbereidingen

**Benodigde systemen:**
- Spotweb installatie met API toegang
- SABnzbd installatie
- (Optioneel) Gmail account voor email integratie

**Haal Spotweb API key op:**
1. Log in op Spotweb
2. Ga naar Settings → API
3. Kopieer je API key

**Haal SABnzbd API key op:**
1. Log in op SABnzbd
2. Ga naar Config → General
3. Kopieer je API Key

### 2. Installatie op Synology

**Via Docker (aanbevolen):**

1. Clone deze repository naar je Synology:
```bash
cd /volume1/docker/
git clone https://github.com/jouw-username/Wishlist.git
cd Wishlist
```

2. Maak een `data` directory:
```bash
mkdir data
```

3. Kopieer en bewerk de configuratie:
```bash
cp .env.example .env
nano .env
```

4. Pas minimaal deze waarden aan in `.env`:
```bash
SPOTWEB_BASE_URL=http://your-spotweb-url
SPOTWEB_APIKEY=your-spotweb-api-key
SAB_BASE_URL=http://your-sabnzbd-url:8080
SAB_APIKEY=your-sabnzbd-api-key
WEB_PASSWORD=kies-een-veilig-wachtwoord
```

5. Start de container:
```bash
docker-compose up -d
```

6. Check de logs:
```bash
docker-compose logs -f
```

7. Open de web interface:
```
http://synology-ip:5000
```
Login: `admin` / `<jouw-wachtwoord>`

### 3. Via Synology Docker GUI

1. Open **Docker** in DSM
2. Ga naar **Image** → **Add** → **Add from URL**
3. Bouw de image vanuit de Dockerfile
4. Maak een nieuwe container met deze instellingen:

**Poorten:**
- Lokale poort: `5000` → Container poort: `5000`

**Volume:**
- Map: `/volume1/docker/wishlist/data` → Mount path: `/data`

**Environment variables:**
```
SPOTWEB_BASE_URL=http://your-spotweb-url
SPOTWEB_APIKEY=your-api-key
SAB_BASE_URL=http://your-sabnzbd-url:8080
SAB_APIKEY=your-api-key
WEB_USERNAME=admin
WEB_PASSWORD=your-password
```

## 📧 Gmail Integratie Setup

### Stap 1: Gmail voorbereiden

1. **Schakel IMAP in:**
   - Ga naar Gmail Settings → "Forwarding and POP/IMAP"
   - Schakel "Enable IMAP" in

2. **Schakel 2-Factor Authentication in:**
   - Ga naar [Google Account Security](https://myaccount.google.com/security)
   - Schakel "2-Step Verification" in

3. **Maak App Password aan:**
   - Ga naar [App Passwords](https://myaccount.google.com/apppasswords)
   - Selecteer "Mail" en je device
   - Kopieer het gegenereerde wachtwoord (16 karakters)

### Stap 2: Configureer Wishlist

Voeg toe aan je `.env` of docker-compose.yml:

```bash
EMAIL_ADDRESS=jouw-email@gmail.com
EMAIL_PASSWORD=jouw-app-password-hier
EMAIL_ALLOWED_SENDERS=jouw-email@gmail.com,vriend@gmail.com
```

### Stap 3: Items toevoegen via email

Stuur een email naar jezelf met:

**Subject of body:**
```
Lapidus - "Grande finale"
```

Of meerdere items:
```
Mikkelsen - "Vrijstaat"
Horst - "Droog land"
Jonasson - "Het eiland"
```

**Formaat:** `auteur - "titel"`

De email monitor checkt elke 5 minuten je mailbox en voegt nieuwe items automatisch toe!

## 📱 Boek uit Instagram op de wishlist

Zie je op Instagram een boek dat je wilt lezen, dan zet je het vanuit Instagram zelf op de wishlist: deel de post naar de Opdracht "Naar wishlist", vink aan welke boeken je wilt, klaar. Wishlist leest de post uit (bijschrift en beelden, bij een carrousel alle dia's) en laat een Claude-model bepalen welke boeken erin staan.

Dit is alleen voor de beheerder en werkt pas als `ANTHROPIC_API_KEY` is ingesteld.

**Wat er wel en niet gelezen kan worden**

- Een foto of carrousel: het bijschrift en alle beelden. Dit werkt het best.
- Een reel: het bijschrift, het omslagbeeld en de video. Wishlist haalt de video op en knipt er tot 40 beelden uit, gelijkmatig verdeeld over de eerste drie minuten. Een boek wordt herkend als titel en auteur leesbaar in beeld komen; wat alleen gezegd wordt, hoort Wishlist niet. Een reel duurt daardoor wat langer dan een foto. Lukt het ophalen van de video een keer niet, dan blijft het bij bijschrift en omslagbeeld, en kun je een screenshot delen (zie "Screenshot delen").
- Een post van een privé-account is niet uit te lezen; ook daar helpt een screenshot.

### Stap 1: token maken

1. Open Wishlist als beheerder en ga naar **Instellingen** (in de zijbalk, op de telefoon het tandwiel).
2. Tik bij **Token voor de Opdracht** op **Token maken**.
3. Kopieer het token. Het wordt één keer getoond; kwijt is opnieuw maken, het oude vervalt dan.

### Stap 2: de Opdracht "Naar wishlist" maken

Open de app **Opdrachten** op de iPhone, tik op **+** en geef de opdracht de naam `Naar wishlist`. Voeg daarna deze acties toe, in deze volgorde:

1. **Invoer instellen.** Tik onderaan op de **(i)** en zet **Toon in deelblad** aan. Tik bovenaan in de opdracht op "Ontvang **Alles**" en laat alleen **URL's** en **Tekst** aangevinkt (Instagram geeft de link soms als tekst door; Wishlist haalt de link er zelf uit). Kies bij "Als er geen invoer is": **Stop en reageer**.
2. **Haal inhoud van URL op.**
   - URL: `https://wishlist.gerdjan.nl/api/wishlist/from-share`
   - Tik op het pijltje om de opties te tonen. Methode: **POST**.
   - Koppen: voeg er een toe met sleutel `Authorization` en waarde `Bearer ` gevolgd door je token (met een spatie na `Bearer`).
   - Aanvraagtekst: **Formulier**. Voeg een veld van het type **Tekst** toe met sleutel `url` en als waarde de variabele **Opdrachtinvoer**.
3. **Haal woordenboekwaarde op.** Haal **Waarde** voor sleutel `labels` uit **Inhoud van URL**.
4. **Als.** Voorwaarde: **Woordenboekwaarde** *heeft een waarde*. Binnen het Als-blok:
   1. **Kies uit lijst**: kies uit **Woordenboekwaarde**, met **Selecteer meerdere** aan en als vraag `Welke boeken?`.
   2. **Combineer tekst**: combineer **Gekozen onderdeel** met **Nieuwe regels**.
   3. **Haal inhoud van URL op**: dezelfde URL, methode en kop als bij actie 2, maar nu met een formulierveld `chosen` (Tekst) met als waarde **Gecombineerde tekst**.
   4. **Haal woordenboekwaarde op**: sleutel `message` uit de **Inhoud van URL** van de vorige actie.
   5. **Toon melding**: **Woordenboekwaarde**.
5. **Anders** (in hetzelfde Als-blok):
   1. **Haal woordenboekwaarde op**: sleutel `message` uit de **Inhoud van URL** van actie 2.
   2. **Toon melding**: **Woordenboekwaarde**. Hier komt bijvoorbeeld "Geen boek herkend…" of "Staat al op de wishlist…" te staan.

### Stap 3: gebruiken

1. Tik in Instagram bij een post of reel op het **deel-icoon** (het papieren vliegtuigje).
2. Tik in de onderste rij op **Delen naar…** (soms achter **Meer**). Het deelblad van iOS opent.
3. Kies **Naar wishlist**. De eerste keer vraagt iOS of de opdracht verbinding mag maken met wishlist.gerdjan.nl: kies **Sta altijd toe**.
4. Na een paar seconden zie je de herkende boeken. Vink aan welke je wilt en tik op **Gereed**.
5. De melding zegt wat er is toegevoegd. Het zoeken start direct; ligt een boek al in het magazijn, dan wordt het daaruit geleverd.

Tip: zet de opdracht vooraan in het deelblad via **Bewerk acties…** onderaan het deelblad.

**Plank kiezen.** Wil je na het kiezen van de boeken ook de plank kiezen, zet dan tussen stap 4.2 en 4.3 twee acties: **Lijst** met de regels `Kobo GJ` en `Geen plank`, en **Kies uit lijst** met als vraag `Op welke plank?`. Voeg in stap 4.3 een tweede formulierveld toe: sleutel `shelf_name`, waarde **Gekozen onderdeel** van die laatste actie. Een korte naam is genoeg: `Kobo GJ` of `GJ` wordt de plank `Kobo GJ (Openbaar)`, zolang de naam maar bij één plank past. Zonder het veld, of met `Geen plank`, komt een boek zonder plank in de bibliotheek. Een onbekende plank geeft een foutmelding en er wordt niets toegevoegd.

### Screenshot delen

Voor als de link niets oplevert, bijvoorbeeld bij een privé-account of als de video van een reel niet op te halen is. Maak een tweede opdracht, `Screenshot naar wishlist`, precies zoals hierboven met twee verschillen:

- Bij actie 1: ontvang alleen **Afbeeldingen**.
- Zet vóór actie 2 de actie **Converteer afbeelding** (naar **JPEG**), en geef het formulierveld in actie 2 het type **Bestand**, sleutel `image`, waarde **Geconverteerde afbeelding**.

Maak de screenshot, tik op het voorbeeld linksonder, tik op het deel-icoon en kies **Screenshot naar wishlist**.

### Mailen in plaats van de Opdracht

Deel de post vanuit Instagram naar **Mail** en stuur hem naar het Wishlist-adres (`EMAIL_ADDRESS`). Bij de volgende mailcontrole leest Wishlist de post uit en zet **alle** herkende boeken op je wishlist; er is hier geen keuzemoment. Je krijgt één mail terug met wat er is toegevoegd, of met de reden als er niets herkend is. Noem je in het onderwerp of de tekst van de mail een plank, bijvoorbeeld `Kobo GJ` of een regel `plank: GJ`, dan komen de boeken op die plank. Zonder plank in de mail komen ze in de bibliotheek zonder plank; die kies je daarna per boek op de pagina (klik op het boek).

Dit werkt alleen als de mail komt van het e-mailadres dat bij een beheerder is ingevuld (Admin → gebruikers); dat adres hoeft niet ook bij de toegestane afzenders te staan. Klopt het adres niet, dan staat in het containerlogboek welk adres de mail had en welke adressen bij beheerders zijn ingevuld. Een Instagram-link van iemand anders wordt niet uitgelezen. Wil je kiezen welke boeken erop komen, gebruik dan de Opdracht of de pagina.

### Zonder Opdracht

Op de Wishlist-pagina staat onder "Boek aanvragen" hetzelfde: plak de link van de post of kies een screenshot, vink de boeken aan en tik op **Toevoegen**.

### Het endpoint

`POST /api/wishlist/from-share`, met de kop `Authorization: Bearer <token>` (of een ingelogde beheerder).

| Veld | Betekenis |
|------|-----------|
| `url` | Tekst met de link van een Instagram-post of -reel |
| `image` | Screenshot als bestand (JPEG, PNG, WebP of GIF), in plaats van `url` |
| `chosen` | Tweede aanroep: de gekozen regels uit `labels`, één per regel. Deze boeken worden toegevoegd |
| `books` | Tweede aanroep als JSON: lijst van `{"author": …, "title": …}` |
| `confirm` | `1` = direct toevoegen, maar alleen als er precies één nieuw boek is herkend |
| `shelf_name` | Plank waarop het boek komt; een korte naam als `Kobo GJ` of `GJ` mag. Zonder dit veld, of met `Geen plank`, komt het boek in de bibliotheek zonder plank |

De eerste aanroep voegt niets toe. Het antwoord bevat `books` (per boek `author`, `title`, `label`, `on_wishlist` en `in_magazijn`), `labels` (de boeken die nog niet op de wishlist staan, als "Auteur - Titel"), `added`, `skipped` en een `message` om te tonen. Er geldt een grens van 30 herkenningen per uur.

## 🌐 Web Interface Gebruik

### Items Toevoegen

1. Open `http://synology-ip:5000`
2. Vul auteur en titel in
3. Klik "Toevoegen"

### Status Betekenis

- **Pending** 🟡 - Wacht op verwerking
- **Searching** 🔵 - Wordt gezocht in Spotweb
- **Found** 🟢 - Gevonden en toegevoegd aan SABnzbd
- **Failed** 🔴 - Niet gevonden of fout opgetreden

### Items Verwijderen

Klik op "Verwijder" bij een item.

**Tip:** Items met status "Found" kun je veilig verwijderen - ze staan al in SABnzbd!

## 🔧 Configuratie Opties

### Environment Variables

| Variable | Default | Beschrijving |
|----------|---------|--------------|
| `SPOTWEB_BASE_URL` | - | **VERPLICHT** - URL van Spotweb |
| `SPOTWEB_APIKEY` | - | **VERPLICHT** - Spotweb API key |
| `SPOTWEB_CAT` | 7020 | Spotweb categorie (7020 = Ebook) |
| `SAB_BASE_URL` | - | **VERPLICHT** - URL van SABnzbd |
| `SAB_APIKEY` | - | **VERPLICHT** - SABnzbd API key |
| `SAB_CATEGORY` | books | SABnzbd categorie |
| `BOEKENPAKKET_QUERY` | boekenpakket | Nieuwe Spotweb-posts met deze term in de titel worden in z'n geheel gedownload (bestaande posts bij de eerste run worden overgeslagen). Leeg = uit |
| `BOEKENPAKKET_SERIES` | `E-Books::E-Books \d\d-\d+-\d\d\d\d` | Extra reeksen pakketten, gescheiden door `;`, elk als `zoekterm::regex`; de regex moet op de hele titel passen |
| `MAGAZIJN_ONTDUBBELEN` | 1 | Een nieuw boek in het magazijn dat al in het magazijn of de bibliotheek staat (zelfde titel en auteur) wordt weggegooid. 0 = uit |
| `BOEKENPAKKET_SAB_CATEGORY` | `SAB_CATEGORY` | SABnzbd categorie voor boekenpakketten |
| `BOEKENPAKKET_CALIBRE_DELAY` | 3600 | Seconden na een nieuw pakket waarna pending items tegen Calibre-Web worden gecheckt |
| `MAGAZIJN_DIR` | - | Map waar SABnzbd de boekenpakketten neerzet. Samen met `CALIBRE_IMPORT_DIR` zet dit het magazijn aan: pakketten worden geïndexeerd en een boek gaat pas naar Calibre als iemand erom vraagt |
| `CALIBRE_IMPORT_DIR` | - | Importmap van Calibre (auto-add). Hier komt een aangevraagd boek uit het magazijn terecht |
| `WEB_USERNAME` | admin | Web UI gebruikersnaam |
| `WEB_PASSWORD` | wishlist | Web UI wachtwoord |
| `ANTHROPIC_API_KEY` | - | Sleutel van de Claude API. Nodig voor boeken herkennen uit een Instagram-post of screenshot (zonder sleutel staat dat uit) en voor de spellingcorrectie van e-mailaanvragen |
| `BOEKHERKENNING_MODEL` | claude-haiku-5-5 | Claude-model dat de boeken herkent |
| `EMAIL_ADDRESS` | - | Gmail adres (optioneel) |
| `EMAIL_PASSWORD` | - | Gmail app password (optioneel) |
| `EMAIL_ALLOWED_SENDERS` | - | Whitelist van senders (optioneel) |
| `EMAIL_CHECK_INTERVAL` | 300 | Check interval in seconden |
| `INTERVAL_SECONDS` | 900 | Worker interval (15 minuten) |
| `DB_PATH` | /data/wishlist.db | Database pad |

## 📊 API Endpoints

De REST API is beschikbaar voor custom integratie:

```bash
# Haal alle items op
curl -u admin:password http://localhost:5000/api/wishlist

# Voeg item toe
curl -u admin:password -X POST http://localhost:5000/api/wishlist \
  -H "Content-Type: application/json" \
  -d '{"author": "Lapidus", "title": "Grande finale"}'

# Verwijder item
curl -u admin:password -X DELETE http://localhost:5000/api/wishlist/1

# Haal logs op
curl -u admin:password http://localhost:5000/api/logs

# Statistics
curl -u admin:password http://localhost:5000/api/stats
```

## 🔄 Migratie van Oude Setup

Als je al een `wishlist.txt` had:

1. Plaats `wishlist.txt` in de `data` directory
2. Start de container
3. Items worden automatisch gemigreerd naar database
4. Een backup wordt gemaakt als `wishlist.txt.backup`

De oude `wishlist.txt` workflow blijft compatibel!

## 🐛 Troubleshooting

### Container start niet

**Check logs:**
```bash
docker-compose logs
```

**Veel voorkomende problemen:**
- Missende environment variables
- Verkeerde Spotweb/SABnzbd URLs
- Poort 5000 al in gebruik

### Email monitoring werkt niet

**Check:**
1. IMAP enabled in Gmail?
2. App Password gebruikt (niet normaal wachtwoord)?
3. Juiste email formaat: `auteur - "titel"`?

**Debug:**
```bash
docker-compose logs email
```

### Items worden niet gevonden

**Check:**
1. Is Spotweb bereikbaar?
2. Juiste categorie ingesteld?
3. Item bestaat in Spotweb?

**Tip:** Check de logs in de web interface voor details.

### Web UI niet bereikbaar

**Check:**
1. Container draait?
   ```bash
   docker ps
   ```
2. Poort 5000 open in firewall?
3. Juiste IP/hostname gebruikt?

## 🔒 Beveiliging

### Productie Deployment

1. **Verander standaard wachtwoord:**
   ```bash
   WEB_PASSWORD=sterker-wachtwoord-hier
   ```

2. **Gebruik HTTPS:**
   - Plaats achter reverse proxy (nginx/Traefik)
   - Gebruik Let's Encrypt certificaat

3. **Email whitelist:**
   ```bash
   EMAIL_ALLOWED_SENDERS=alleen-jouw-email@gmail.com
   ```

4. **Firewall:**
   - Limiteer toegang tot poort 5000
   - Of bind alleen op localhost: `FLASK_HOST=127.0.0.1`

## 📝 Changelog

### v2.0.0 (2026-01-24)

- ✨ Web interface toegevoegd
- ✨ Gmail email integratie
- ✨ SQLite database voor tracking
- ✨ Status management (pending/searching/found/failed)
- ✨ Activity logs
- ✨ REST API
- 🔐 Basic authentication
- 🐳 Verbeterde Docker setup
- 📚 Uitgebreide documentatie

### v1.0.0

- 🎯 Basis functionaliteit: wishlist.txt → Spotweb → SABnzbd

## 🤝 Bijdragen

Issues en pull requests zijn welkom!

## 📄 Licentie

MIT License - zie [LICENSE](LICENSE) bestand.

## 💡 Tips

- Items met status "Found" kun je veilig verwijderen
- Check logs regelmatig voor problemen
- Email subject werkt ook: "Wishlist: auteur - \"titel\""
- Meerdere items per email mogelijk (1 per regel)
- Worker draait elke 15 minuten (configureerbaar)

## 🆘 Support

Problemen? Maak een issue aan op GitHub!
