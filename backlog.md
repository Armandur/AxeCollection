# Backlog Export

## [P2][todo] [axecollection] Sänk FILE_UPLOAD_MAX_MEMORY_SIZE så stora uppladdningar streamas till disk

FILE_UPLOAD_MAX_MEMORY_SIZE=2GB gör att hela uppladdade filen hålls i RAM innan den spills till disk - kan spränga minnet i containern vid stora backup-uppladdningar. Sänk till Django-default (~2.5MB) så filer streamas till FILE_UPLOAD_TEMP_DIR. FÖRUTSÄTTNING: i prod är TEMP_DIR /app/tmp - verifiera att den finns och är skrivbar för nobody:users (deploy-setup skapar data/media/logs/staticfiles/backups men INTE tmp), annars blir det FileNotFoundError vid varje stor uppladdning. Gäller settings_production.py + settings_production_http.py. Deploy-gated.

- ID: `01KXXJCGQKX83PTCEWTH3Y2JJD`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P2][done] [axecollection] Backup-uppladdning via webbgränssnitt - lösa stora filer (>100MB, upp till 2GB)

Uppladdning av backupfiler via webbgränssnittet fungerar inte för stora filer. Kräver fix av nginx-konfig och förbättrat AJAX-flöde. Berör produktion (yxor.pettersson-vik.se).

- ID: `01KXX7K2JE2XAFSVX4MYDHV27T`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P3][todo] [axecollection] Kasta gamla svar i snabbsöket

Sökningen kastar inte gamla svar. Ett sent svar kan skriva över ett nyare. Lägg till en räknare och avbryt förra anropet med AbortController. Mönstret står i ~/.claude/skills/nytt-projekt/monster.md, avsnitt Sökning med asynkrona resultat.

Avvikelse från standarden, hittad i utredningen agentverkstad TASK-3796 (doc 01M7Z3CK). Beslutad i beslutsvyn monster-standard 2026-11-21.

- ID: `01M7Z4JF9V6PQ9TYTQQTHZHKDT`
- Type: bug
- Actor: ai:claude-opus-5-5

---

## [P3][todo] [axecollection] Säkerhetskopiera databasen med backup-API i stället för cp

backup.sh:18 gör cp och axes/management/commands/backup_database.py:147 gör shutil.copy2 på en WAL-databas. Kopian kan missa det som ligger i WAL-filen. Använd sqlite3 .backup eller backup-API:t, och kör integrity_check på kopian. Mönstret står i ~/.claude/skills/nytt-projekt/monster.md, avsnitt SQLite: pragman och backup.

Avvikelse från standarden, hittad i utredningen agentverkstad TASK-3796 (doc 01M7Z3CK). Beslutad i beslutsvyn monster-standard 2026-11-21.

- ID: `01M7Z4JF9KQ8ESVJY1ZBYN3TSM`
- Type: bug
- Actor: ai:claude-opus-5-5

---

## [P3][todo] [axecollection] Snabbare lösenordshashning i testsviten, och städa skräpfilerna den lämnar

Två fynd från utrullningen av pytest-xdist 2026-08-16 (infra TASK-1219). Samlade i en task eftersom båda rör hur testsviten körs.

1. PBKDF2 KOSTAR 8,5 MINUTERS CPU-TID PER SVITKÖRNING.

Mätt på maskinen (12 trådar, 1068 tester, -n 6):
  som nu            128 s wall, 12 min CPU
  utan coverage     121 s wall, 11 min CPU
  MD5PasswordHasher 103 s wall, 2 min 50 CPU

Wall-clock-vinsten är 18 s (15 procent) eftersom hashandet parallelliseras bort, men CPU-tiden är det som märks för allt ANNAT på maskinen - portalen, mailpit och fyra containrar delar samma kärnor. Alla 1068 tester var gröna med MD5 i mätningen.

Samma idé som hemslojd redan använder (där sänks bcrypt till fyra varv i tests/conftest.py, se den filens kommentar). Mekanismen här: en conftest.py i repo-roten - projektet har ingen i dag - med

    def pytest_configure():
        from django.conf import settings
        settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

Produktionen rörs inte: conftest.py laddas bara av pytest. Skriv in mätningen som kommentar i filen, annars ser nästa läsare bara en osäker hasher.

Coverage däremot kostar bara 7 s av 128 - lämna --cov ifred.

2. TESTERNA SKRÄPAR NER REPO-ROTEN.

test_db.sqlite3 och test_db.sqlite3.backup ligger i ~/workspace/yxsamling/ med innehållet 'test database content'. De skapas av backup-testerna i axes/tests/test_management_commands.py, som pekar ut ett temp_dir (raderna kring 456, 461, 496) men uppenbarligen inte i alla kodvägar. Ofarligt, men de ser ut som riktiga databaser i en git-status och kan förväxlas med db.sqlite3.

Klart när: sviten kör med snabb hashning och är grön, mätningen står i conftest.py, och en full svitkörning lämnar inga nya filer i repo-roten (git status ren efteråt).

- ID: `01M0648C6S566QC2DP2D2PZ04C`
- Type: improvement
- Actor: ai:claude-code

---

## [P3][todo] [axecollection] Utveckla projektet

Utöver att både handha min egna samling har jag utvecklat projektet med lite historik kring smeder och tillverkare, samt också skapat ett system för att markera, identifiera och transkribera stämplar så att de ska bli sökbara, både bland mina egna yxor samt andra bilder.

Funderar på lite saker:
* Jag har också mitt filarkiv på yxa.pettersson-vik.se där jag har samlat kataloger, journalfilmer m.m, skulle man kunna bygga ihop dessa mer?
* Om jag stöter på annan kuriosa, typ mest det som ligger på filarkivet, hur skulle jag kunna förbättra?
* Jag har också ett försök till blogg på rasmus.pettersson-vik.se/yxa som jag inte uppdaterar så ofta, men det kanske också kunde inkluderas bättre här? Som det är nu kör jag ju allt via squarespace och jag undrar om jag inte bara skulle lyfta över allt till selfhosting igen.
* AI-modell som känner igen stämplar?
* AI-modell som automatiskt tar foton på yxorna när man placerar dem framför webbkamera och beskär, roterar osv?

- ID: `01KYF4SM2AVQVM15GQPJWGYGBN`
- Type: task
- Actor: human:rasmus

---

## [P3][done] [axecollection] Trådat/nästlat kommentarssystem (Reddit-likt) med svara-per-nivå

Rasmus 2026-07-23: bygg om kommentarerna till ett TRÅDAT system (Reddit-likt) - kommentarer ska kunna nästlas och besvaras på olika nivåer. Återanvänd hur nivåer visas med en färgad vänsterlinje från viva-engage-rescue-projektet (~/workspace/viva-engage-rescue). Separat UX för att skapa en helt ny TOPPKOMMENTAR, och en 'Svara'-knapp per kommentar för att besvara i tråden. Bygger på befintliga Comment (parent-FK för självreferens, depth/indent, rekursiv rendering, moderering per nod). STORT - designförslag efterfrågat av en kommentarssystem-expert (bifogas som plan på denna task). Överväg: modereringens interaktion med trådar (dölj underträd?), djup-tak, prestanda (prefetch), och att auto-godkänn (separat task) + inline-moderering (TASK-368) ska fungera i trådvyn.

- ID: `01KY85QR1Q9MDA5EDH9C28PHMA`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Grafiska buggar i kommentarssektionen (marginal + stämpel-bredd)

Rasmus 2026-07-23, två visuella buggar: (1) På /yxor/N saknar kommentarssektionen mellanrum/marginal till kortet/gruppen ovanför. (2) På stämpeldetaljsidan samma marginalproblem OCH kommentarssektionen är BREDARE än gruppen ovanför (troligen utanför en container/col med annan bredd - kolla hur includen placeras i stamp_detail.html vs axe_detail.html). Små CSS/layout-fixar (card mb-4 finns redan men något bryter). Kan ev. lösas i samband med trådnings-omdesignen.

- ID: `01KY85QR0NTY0V2NWPJKTTTDRH`
- Type: bug
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Auto-godkänn kommentarer från inloggad admin

Rasmus 2026-07-23: en inloggad admins egna kommentarer ska auto-godkännas (status APPROVED direkt), inte hamna i pending-kön. I _submit_comment/submit-vyerna: om request.user.is_authenticated -> status='APPROVED' (+ moderated_by=request.user, moderated_at=now). Litet.

- ID: `01KY85QQYV7AH36APC2BARXWP6`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Bättre modereringskontroller: kontextuella åtgärder, ta bort, inline-moderering på detaljsidor

Rasmus 2026-07-23, två sammanhängande delar för kommentarsmodereringen:

DEL 1 - Modereringssidan (/kommentarer/, comment_moderation.html + views_comment.py):
- Visa inte åtgärder som matchar nuvarande status: en redan GODKÄND kommentar ska inte ha 'Godkänn'-knapp (analogt: ingen 'Avvisa' på avvisad, ingen 'Skräp' på skräp). Gör knapparna kontextuella mot comment.status.
- Lägg en 'Ta bort'-åtgärd som hård-raderar kommentaren (med bekräftelse). Ny action i moderate_comment (action='delete' -> comment.delete()) eller separat delete-vy/url. Uppdatera JS att ta bort raden.

DEL 2 - Inline-moderering på detaljsidorna (för INLOGGADE):
- På yx-/tillverkar-/stämpeldetaljsidorna ska inloggade även se ICKE-godkända kommentarer (åtminstone PENDING; överväg rejected/spam) med statusmarkering OCH samma moderering-knappar (godkänn/avvisa/skräp/ta bort) som på /kommentarer - så man kan moderera i kontext där kommentaren postades, utan att gå till /kommentarer.
- Detaljvyerna (axe_detail/manufacturer_detail/stamp_detail) skickar idag bara approved_comments (status=APPROVED). För inloggade: skicka alla (eller pending+approved) med status; anonyma ser bara approved. _comment_section.html visar då status-badge + inline-kontroller när user.is_authenticated.
- Återanvänd moderate_comment-endpointen (fetch + showToast) från _comment_section.

Bägge bygger på befintlig kod (TASK-130/350/367). Medelstort - bra att delegera med tight kontrakt.

- ID: `01KY80HB11RKCJX9QMZWAXJFEN`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Modereringsfilter: auto-submit dropdown + tom Mål-kolumn för stämplar

Rasmus 2026-07-23: kommentarer visas inte när man klickat godkänd och sedan ändrar status till Godkända/Alla.

DIAGNOS (verifierat): server-side funkar - ?status=APPROVED och ?status=ALL returnerar rätt rader och de renderas synligt. Buggen är UX: status-dropdownen (comment_moderation.html rad ~31) saknar auto-submit, så att bara ändra den gör inget - man måste klicka 'Filtrera'-knappen (lätt att missa). Man förväntar sig att ändra dropdown = filtrera direkt.
FIX: lägg onchange='this.form.submit()' på <select id=status>. Behåll Filtrera-knappen för no-JS.

BONUS-BUGG (upptäckt samtidigt): 'Mål'-kolumnen är TOM för stämpel-kommentarer - modereringsmallen har bara grenar för yxa/tillverkare, ingen för stamp. Lägg en stamp-gren (länk till stamp_detail via comment.target_url, badge 'Stämpel'). comment.target/target_url hanterar redan stamp i modellen.

Bägge små, i nyss shippad kod (TASK-130/350).

- ID: `01KY8065F1SSW41DA3P0HM7DAS`
- Type: bug
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Django ser http bakom proxy: sätt SECURE_PROXY_SSL_HEADER (OG-bild blir http)

Upptäckt vid demo-deploy 2026-07-22: og:image/og:url renderas som http:// i stället för https:// (request.build_absolute_uri använder request-schemat). Discord unfurlar http-bild på en https-sida = mixed content / sämre unfurl.

Rotorsak: SECURE_PROXY_SSL_HEADER saknas i ALLA settings (settings_production*.py), så Django litar inte på X-Forwarded-Proto och ser rå http från gunicorn.

Nyans i nginx.integrated.conf rad 45: den sätter 'X-Forwarded-Proto $scheme'. Om TLS termineras av en YTTRE proxy (Caddy på Unraid-hosten?) är $scheme = http internt, så headern blir http även för https-requests. Fixen är alltså tvådelad:
1. settings_production*.py: SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https').
2. nginx: skicka igenom UPPSTRÖMS X-Forwarded-Proto (t.ex. via map $http_x_forwarded_proto) i stället för att skriva över med $scheme - annars vet den integrerade nginx:en inte att den externa requesten var https.

Verifiera med curl mot demon att og:url/og:image blir https efter fix. Påverkar även ev. HTTPS-redirect/secure-cookie-logik som beror på request.is_secure(). Deploy-gated.

- ID: `01KY4C7XBTTVTBN95J5WR7693R`
- Type: bug
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Slimma tunga testfixtures (ersätt generate_test_data i setUp med lätt data)

Uppföljning av TASK-175. Den riktiga CI-speed-fixen.

Problem: många testklasser kör 'generate_test_data --clear' (eller reset_complete_system) i setUp = ~7-33s PER testmetod. Det är därför full svit tar ~14 min även parallellt: pytest --dist=loadscope pinnar varje klass till EN worker, så tunga per-test-fixtures kan inte räddas av fler kärnor - de körs seriellt inom klassen. När fixturerna blir lätta faller både serial och parallell tid kraftigt.

Gör: ersätt generate_test_data-i-setUp med per-test skapande av bara de rader testet faktiskt behöver (eller setUpTestData där det är transaktionssäkert). OBS: generate_test_data skriver BILDFILER till disk och --clear raderar dem, så naiv setUpTestData är inte transaktionssäker - skapa minimala objekt direkt i stället.

Berörda (markerade @pytest.mark.slow tills detta är gjort): test_models, test_management_commands, test_stamp_management_commands, test_views_integration, test_templatetags (rena filtertester som INTE behöver data alls!), test_reset_complete_system. Ta bort slow-markern per modul när den slimmats.

Bonus: pytest.ini tvingar --cov + --cov-fail-under=70 på VARJE körning, så 'pytest <enskild fil>' faller på coverage-gaten. Överväg att flytta --cov till en explicit CI-körning så riktade körningar är snabba utan --no-cov.

- ID: `01KXY831P21A1QNASRNQY9H8YB`
- Type: chore
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Se över testkörning: snabbare och mer robust (parallellism, långsamma/nätberoende tester)

Todo från Rasmus 2026-07-19: se över hur tester körs och om det kan göras bättre/snabbare.

Observationer denna session:
- Full svit ~942 tester, ~11.5 min i CI (test-jobbet blockerar build). test_models ensam ~250s, test_management_commands drar igång generate_test_data (tungt).
- Nätberoende/långsamma tester: eBay-parser hämtar riktig URL (403 i CI), currency 'live'-tester, Tradera 'Network error' - gör sviten långsam och potentiellt flaky. Bör mockas hårt eller markeras (@pytest.mark.slow/network) och exkluderas från snabb-körning.
- Ett väggklocksberoende test fixades redan (eBay slutdatum, commit cada52d) - leta fler tidsberoende antaganden.
- pytest-xdist/parallell körning finns delvis (commit 745466d 'Aktivera parallell pytest-körning'); verifiera att den faktiskt används i CI och lokalt, och att DB-setup inte serialiserar.
- Blandning av 'manage.py test' och 'pytest' i docs - standardisera.

Mål: en snabb standardkörning (sekunder-minut) för inner loop + full svit i CI. Överväg markers, mocka nät, dela upp tunga management-command-tester, och pytest -n auto.

- ID: `01KXY31Z1VHW4GAPDDF9CGPA4E`
- Type: chore
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Lägg till Open Graph-taggar på yxdetaljsidan för delningskort (Discord/Slack)

## Context
Att dela en yxa-länk (`/yxor/N`) i Discord, Slack, iMessage m.fl. visar idag bara en naken URL. Med Open Graph-metataggar unfurlas länken till ett snyggt kort med bild, titel och korta stats - betydligt trevligare att dela.

## Acceptance criteria
- [ ] Yxdetaljsidan (`axe_detail`) renderar `og:title`, `og:description`, `og:image`, `og:url` och `twitter:card=summary_large_image` i `<head>`.
- [ ] `og:image` är en ABSOLUT URL (t.ex. `https://yxor.pettersson-vik.se/media/...`), byggd via `request.build_absolute_uri` - inte en relativ `/media/`-sökväg (unfurlers hämtar externt).
- [ ] `og:title` = yxans namn/tillverkare; `og:description` = korta stats (tillverkare, ev. huvudmått, status köpt/i samling).
- [ ] Publik/privat respekteras: taggarna byggs bara för yxor som är publika enligt `Settings`. För icke-publik yxa (eller utloggad + privat) visas inget känsligt - generiskt kort eller inga og-taggar.
- [ ] Verifierat att kortet unfurlar korrekt (t.ex. opengraph.xyz eller genom att klistra prod-länken i Discord efter deploy).

## Implementation hints
- Lägg og-taggarna i ett per-sida head-block. Kontrollera blocknamnet i `axes/templates/axes/base.html` (t.ex. `{% block head_extra %}` / `{% block meta %}`) och överskugga det i `axes/templates/axes/axe_detail.html`.
- Primärbild: yxan har `images` (ordnade på `order`); använd första bildens `image_url_with_cache_busting`/`webp_url` men gör den absolut. Obs: vissa unfurlers (Discord) stödjer inte webp bra - överväg original-JPEG för `og:image`.
- Publik/privat-flaggan finns i `Settings`-modellen och exponeras via `axes/context_processors.py`; återanvänd samma logik som övriga vyer använder för att dölja känsliga uppgifter.
- Kräver publik, extern-nåbar URL för att testas skarpt (prod). Kan förberedas och kodgranskas i dev, men själva unfurl-verifieringen sker efter deploy.

- ID: `01KXXZ6D6TR8H42KTWJQA3W67B`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Verifiera att eBay- och Tradera-parsern fungerar (live + edge-cases)

Todo från Rasmus 2026-07-19: kontrollera att båda auktionsparsrarna fungerar.

Redan hittat under CI-felsökning:
1. FIXAT (commit cada52d): test_extract_auction_end_date var väggklocksberoende och sprack i juli - frös nu-datum. Blockerade CI.
2. VERKLIG SVAGHET (ej åtgärdad): ebay_parser._extract_auction_end_date tappar explicit årtal. HTML 'Ended Jan 27, 2025' fångas av regex (\w+ \d+) som 'Jan 27' FÖRE den år-bärande grenen, så 2025 ignoreras och aktuellt år sätts i stället. Bör fånga 'Mon DD, YYYY' först.
3. Testsviterna för båda parsrarna passerar annars (tradera-testerna gick igenom i CI).

Kvar att göra: live-verifiera mot riktiga eBay/Tradera-annonser (CI mockar nätverk; eBay ger 403 utan riktig session - ev. via pia-proxy). Kolla att titel/pris/datum/bilder extraheras korrekt på nuvarande sidlayouter.

- ID: `01KXXQ13YQHCQFYDV7665P5YTR`
- Type: task
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Behåll senaste X backuper oavsett ålder (keep-last-N)

cleanup_old_backups() raderar idag allt äldre än keep_days (30). Risk: har ingen ny backup skapats på 30 dagar rensas allt bort. Lägg till en keep-last-N-retention (t.ex. --keep-last N) som alltid sparar de N senaste oavsett ålder, som komplement till ålderregeln.

- ID: `01KXX9PMQKD5NESX6CAFETGDZC`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Bulk-redigering av bilder (redigera flera bilder samtidigt)

Bulk-redigering: markera flera bilder + åtgärda alla. Bekräftad omfattning (Rasmus 2026-07-19):

Operationer (alla tre):
1. Ändra bildtyp på markerade (STAMP <-> OTHER)
2. Ta bort flera markerade (med bekräftelse)
3. Ladda ner / flytta markerade till unlinked

Galleri: BÅDA - tillverkarbilder (manufacturer_detail) OCH yxbilder (axe_form/axe_detail).

Ej bulk: caption/beskrivning (unika per bild) - lämnas i enskild-redigeringen.

Approach: nya bulk-endpoints (lista av bild-id, atomiskt i transaktion), kryssrute-UI + åtgärdsrad i respektive galleri. Browser-verifiera vid 390px + 1280px mot speglad data.

- ID: `01KXX7K2N8NNTVYC1F343Y2ZS8`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Automatisk bildrotation baserat på EXIF-data

- ID: `01KXX7K2N582QQ0TQT7YWMB1Q3`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Prestandaoptimering (caching, lazy loading, etc.)

- ID: `01KXX7K2MDRSX13KZ2957G8K9T`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P3][todo] [axecollection] Konfigurera automatisk deployment till testmiljö

Utöka CI/CD (GitHub Actions) med automatisk deployment till en testmiljö.

- ID: `01KXX7K2K7G9T2N6HGRBEXTA51`
- Type: chore
- Actor: ai:claude-opus-4-8

---

## [P3][done] [axecollection] Loggning av ändringar (audit trail)

- ID: `01KXX7K2K2HTVBJWE5B4891HYP`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Kommentarer på enskilda bilder (AxeImage som kommentarsmål)

Delad ut ur TASK-138, som buntade ihop två arbeten. Detta är del 1: låt Comment peka på en enskild bild.

Följer mönstret från 11aa8ae (Utöka kommentarsystemet till stämplar, 92 rader/7 filer): nullbar axe_image-FK på Comment, clean() kräver exakt EN av axe/manufacturer/stamp/axe_image, target/target_url hanterar bild, ny submit-vy + url, _comment_section.html inkluderas i bildvyn.

ÖPPET BESLUT: var visas de? Bilderna ligger i en PhotoSwipe-lightbox (axe_detail.html:605-613) som har eget DOM - en kommentarssektion inuti den är illa lämpad, särskilt på mobil. Förslag: egen bildsida /yxor/<pk>/bild/<bildpk>/ med bilden stor + kommentarer under. Ger också en delbar URL, vilket @-mentions (del 2) behöver kunna peka på.

- ID: `01KZVHYWSHR1H7DZBAAEAV3S61`
- Type: feature
- Actor: human:rasmus

---

## [P4][done] [axecollection] Gör kommentarernas tidsstämpel human-readable (Y-m-d - H:i)

Kommentarens tidsstämpel renderas i dag som ISO 8601 via date:"c" (t.ex. 2026-07-23T23:46:07.004489+00:00). Byt till läsbart svenskt format, år-månad-dag - timmar:minuter, t.ex. 'date:"Y-m-d - H:i"'. Endast _comment_node.html rad 16.

- ID: `01KY8P227N2SW5JKQ0D1EW85RV`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Kom ihåg kommenterarens visningsnamn i localStorage

Rasmus 2026-07-23: låt en kommenterare slippa skriva sitt namn varje gång - spara author_name i localStorage och förifyll fältet nästa gång (surfar man runt och kommenterar på flera yxor/tillverkare).

Rent klient-sido i _comment_section.html-JS:en: vid lyckad submit, spara #comment-author-name till localStorage (t.ex. nyckel 'comment_author_name'); vid sidladdning, förifyll fältet från localStorage om det finns. Låg risk, progressiv förbättring, inget serverlagras (GDPR-ok, användarens eget val). Ev. en liten 'rensa namn'-länk. Fungerar utan JS ändå (fältet är bara tomt då).

- ID: `01KY7XSG4E2F11QRRDTS133J0Z`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Notifiera om väntande kommentarer via ntfy.sh-push

## Context
En ny publik kommentar hamnar i PENDING och väntar på moderering. I dag finns bara en passiv header-badge (pending_comments_count). En aktiv push-notis via ntfy.sh meddelar admin direkt i telefonen när något behöver granskas. ntfy valdes framför e-post: en enkel HTTP POST, ingen SMTP-creds-blockare, passar stacken.

## Acceptance criteria
- [ ] Settings-modellen har ett fält for ntfy topic-URL (t.ex. ntfy_topic_url, tom sträng = notiser av). Redigerbart i settings-vyn. INTE hårdkodat (instansspecifikt, jfr config/GDPR-regeln).
- [ ] När en publik kommentar sparas med status PENDING skickas en HTTP POST (requests) till topic-URL:en med kort, icke-teknisk svensk text + en Click-header som länkar till modereringsvyn (comment_moderation).
- [ ] Spam (honeypot ifyllt) triggar INTE notis.
- [ ] Auto-godkända kommentarer (inloggad admin, status APPROVED) triggar INTE notis.
- [ ] Om topic-URL är tom skickas ingen POST (funktionen är av).
- [ ] Ett fel i notis-anropet (nätverk/timeout/ntfy nere) sänker ALDRIG kommentar-submiten - kommentaren sparas ändå och felet loggas (logger.exception), sväljs inte tyst.
- [ ] Migration för det nya Settings-fältet finns med.

## Implementation hints
- Notis-logik i en egen liten hjälpare, t.ex. axes/utils/notifications.py (send_pending_comment_notification(comment, request)), anropad från _submit_comment i axes/views_comment.py efter comment.save() men bara i PENDING-grenen.
- requests.post(topic_url, data=body.encode("utf-8"), headers={"Title": "...", "Click": absolut-url, "Tags": "speech_balloon"}, timeout=5). Wrappa i try/except och logga.
- Bygg absolut URL till comment_moderation via request.build_absolute_uri(reverse("comment_moderation")).
- Nytt Settings-fält -> makemigrations.

## Verifiering
- ./venv/bin/python manage.py test axes.tests.test_comments  (grönt)
- Utöka test_comments med tester som mockar axes.utils.notifications.requests.post (unittest.mock.patch): (a) PENDING-submit -> post anropad 1 gång med rätt topic-URL och Click-header; (b) honeypot-submit -> post EJ anropad; (c) inloggad auto-approve -> post EJ anropad; (d) tom topic-URL -> post EJ anropad; (e) requests.post kastar Exception -> kommentaren sparas ändå (Comment finns i DB) och svaret är 200/success.
- ./venv/bin/python manage.py makemigrations --check --dry-run  ska rapportera att en migration SAKNAS innan den skapats; efter makemigrations ska den vara ren. En ny 0058-migration for Settings-fältet ska finnas.
- ./venv/bin/python -m black --check på ändrade .py-filer.

- ID: `01KY7XP0JSAJGVF6FMM7X8KZ5H`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Utöka kommentarsystemet till stämplar

Rasmus 2026-07-23: bygg kommentarer även på stämpel-funktionaliteten, som utökning av det publika kommentarsystemet (TASK-130, commit 9e28136).

Nuvarande Comment-modell har två nullbara FK (axe, manufacturer) + clean() som kräver exakt en satt. Utökning:
- Lägg nullbar FK 'stamp' (-> Stamp) på Comment, uppdatera clean() till exakt-en-av-tre, samt target/target_url-propertyerna.
- Ny submit-vy + url (stamplar/<pk>/kommentar/), inkludera _comment_section.html på stämpeldetaljsidan (axes/templates/axes/stamp_detail.html).
- Modereringssidan (/kommentarer/) hanterar redan target generiskt - verifiera att stämpel-target renderas/länkas rätt.
- Migration + tester (samma mönster som test_comments: pending osynlig, godkänn->synlig, honeypot, XSS-escaping).
- Överväg: ska det gälla enskilda stämplar (Stamp) eller även stämpelbilder/transkriptioner? Troligen Stamp räcker. Fråga om oklart.

Allt säkerhetsskydd (escaping, honeypot, rate-limit, moderering) återanvänds från befintlig kod.

- ID: `01KY7XBPS3HF7X8WSN2ZZG8B6F`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P4][todo] [axecollection] Live-verifiera eBay/Tradera-parsrarna mot riktiga annonser (pia-proxy)

Uppföljning av TASK-149 (kod/edge-case-fixarna är klara i commit af5ff9c). Kvar: verifiera att parsrarna extraherar titel/pris/slutdatum/säljare/bilder korrekt mot NUVARANDE riktiga sidlayouter.

Kräver nät: eBay 403:ar utan riktig session/headers - gå via pia-proxy-skillen (svensk/roterande exit-IP). Tradera kan funka direkt. Hämta 1-2 riktiga yx-annonser per sajt, kör parse_ebay_url/parse_tradera_url, jämför mot vad sidan faktiskt visar. Layouter ändras över tid så detta är en periodisk koll, inte en engangssak - därav egen task.

- ID: `01KY2J9V06GJ483X2HWN2YN7F7`
- Type: task
- Actor: ai:claude-opus-4-8

---

## [P4][doing] [axecollection] Regenerera webp för befintliga bilder (applicera EXIF-rotation retroaktivt)

TASK-136 roterar bilder enligt EXIF vid webp-generering, men bara för nya/omsparade bilder. Befintliga (redan genererade) webp:ar i prod/demo är oförändrade - telefonbilder som var felvända förblir felvända tills de sparas om. Lägg ett management-kommando som itererar AxeImage + ManufacturerImage och regenererar webp (Image.open -> exif_transpose -> spara webp). Kör sen gång i prod efter deploy av 5d2fabd.

- ID: `01KXXTPM02D3WKYJ29590V9HCZ`
- Type: chore
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Backup-uppladdning: 'Ladda upp'-knappen linjerar inte med filfältet

På inställningssidan (backup-upload) ligger 'Ladda upp backup'-knappen snett mot filinput-fältet. Orsak: knappkolumnen har 'd-flex align-items-end' och bottenlinjerar mot en högre grannkolumn (filinput + hjälptext + dold progress-bar), så knappen hamnar i fel höjd. Fix: linjera knappen mot själva input-raden, inte kolumnbotten.

- ID: `01KXX9Y3GN2GR5GFSFR5BHMEWX`
- Type: bug
- Actor: ai:claude-opus-4-8

---

## [P4][todo] [axecollection] @-mentions i kommentarer (länka till tillverkare, yxor eller stämplar)

Delad: bilddelen ligger nu i TASK-1184 (kommentarer på enskilda bilder). Detta är del 2 - mentions i kommentarstexten.

Bygger på Comment-modellen (axes/models.py:1014). Body renderas i dag med {{ comment.body|linebreaks }} i _comment_node.html:18, så mentions kräver ett eget filter/renderingssteg där.

ÖPPNA BESLUT (ta med Rasmus före bygge): syntax för en mention, vad som händer när målet raderas, om mentions ska vara sökbara, och hur de renderas i trådvyn.

- ID: `01KXX7K2N94Y53WJK9HSX36Z6D`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Zoom-funktionalitet i lightbox för att se bilder i full storlek

- ID: `01KXX7K2N3NM33F2NVCS9TYVKD`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Touch-gester för mobil navigering i lightbox (swipe)

- ID: `01KXX7K2N1C0710WFTWPY6HN21`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Tangentbordsnavigering i lightbox (piltangenter mellan bilder)

- ID: `01KXX7K2MZFMR1VRZ7MATVXMHA`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P4][todo] [axecollection] Förbättrad felhantering och validering i formulär

- ID: `01KXX7K2MVSS0593YYJ3XE21C6`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P4][done] [axecollection] Kommentarsystem för yxor och tillverkare

Framtida funktion.

- ID: `01KXX7K2MQAFSNYPXFCX62BM1X`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P5][todo] [axecollection] Snabbare AJAX-sökningar med caching

- ID: `01KXX7K2MX507BWX56H389K8VB`
- Type: improvement
- Actor: ai:claude-opus-4-8

---

## [P5][todo] [axecollection] QR-kod för att snabbt visa en yxa på mobilen

PAUSAD - kräver vidare diskussion och behovsanalys innan implementation.

- ID: `01KXX7K2MN245BFY6ZSTXCXB3X`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P5][todo] [axecollection] Implementera Django REST Framework och ViewSets

- ID: `01KXX7K2MMB13XV325X6C4PFSM`
- Type: feature
- Actor: ai:claude-opus-4-8

---

## [P5][todo] [axecollection] Batchuppladdning av yxor - ladda upp flera yxor samtidigt

PAUSAD - kräver vidare diskussion och behovsanalys innan implementation.

- ID: `01KXX7K2JZYVGC9VKRYKFKTP6J`
- Type: feature
- Actor: ai:claude-opus-4-8

---

