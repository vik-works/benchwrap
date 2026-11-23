<!--
SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)

SPDX-License-Identifier: Apache-2.0
-->

# DRAFT: vik.works/datenschutz, section 7 "#benchwrap"

Status: draft for review, not published. Same structure as section 6 (`#rek`): a `<section id="benchwrap"
className="scroll-mt-24">` in `DatenschutzView.tsx`, texts as `privacy.section7.*`. Marks: **[verify]** = a fact this
repository cannot see; **[decide]** = the operator's choice. Remove the marks before publishing.

Also change, outside section 7:

- `privacy.section1.general.text`, last sentence: "Section 6 applies only to invited users of our collaboration
  workspace rek.vik.works; section 7 only to visitors of our public demo sandbox.vik.works/benchwrap."
  (DE: "Abschnitt 6 gilt nur für eingeladene Nutzer unserer Kollaborationsplattform rek.vik.works, Abschnitt 7 nur für
  Besucher unserer öffentlichen Demo sandbox.vik.works/benchwrap.")
- `privacy.section3.cookies.text`, last sentence: "For the workspace rek.vik.works, see Section 6; for the demo
  sandbox.vik.works/benchwrap, Section 7." (DE: "Zur Arbeitsumgebung rek.vik.works siehe Abschnitt 6, zur Demo
  sandbox.vik.works/benchwrap Abschnitt 7.")

---

## English (`en.json`)

### 7. Public demo sandbox.vik.works/benchwrap (BenchWrap)  — `section7.title`

`section7.intro` — At sandbox.vik.works/benchwrap we offer a public demonstration of BenchWrap, our software that makes
engineering modelling tools (Eclipse Capella, Eclipse Papyrus) usable in the web browser, by several people at once.
There is no registration. Visitors work together on shared copies of sample models. The controller is the party named
in Section 2. This section applies only to the demo. Please do not enter any personal or confidential data in the demo:
everything you enter is visible to other visitors.

#### Hosting and connection path — `section7.hosting`

`text` — The demo runs on a server operated by us on our own premises in Germany. Your browser connects to a server of
IONOS SE (see Section 3), which decrypts the connection and forwards your requests through an encrypted tunnel to our
server. IONOS therefore processes the content of your requests on our behalf as a processor; a data processing
agreement pursuant to Art. 28 GDPR has been concluded with IONOS SE. **[verify: whether the IONOS server writes its own
access log for sandbox.vik.works, which fields, and how long it is kept; if it does, state it here and in "Server
logs".]**

#### Sign-in with Google — `section7.signin`  **[decide: keep this paragraph only while sign-in is switched on for the demo]**

`google` — If access to the demo requires a sign-in, you sign in with your Google account. Google Ireland Limited,
Gordon House, Barrow Street, Dublin 4, Ireland, confirms your identity to us; we receive your email address **[verify:
and which further fields the sign-in gateway requests, e.g. name]**. We receive no password. Google learns that you
signed in to sandbox.vik.works. Data may be transferred to Google LLC in the USA; Google LLC is certified under the
EU-U.S. Data Privacy Framework (adequacy decision of the European Commission, Art. 45 GDPR).

`use` — While you are signed in, the demo uses your email address as your name: it is shown to the other visitors of
the same model and recorded as the author of your changes (see "Your name and your edits"), and it is written to the
server logs together with each request (see "Server logs"). **[decide: whether to show only a shortened form, e.g. the
part before the @, to other visitors; see the gap list.]**

`legalBasis` — Legal basis: Art. 6(1)(f) GDPR (our legitimate interest in limiting access to the demo and protecting
it against abuse). **[decide: legal basis wording; alternatively Art. 6(1)(b) GDPR if the terms of use are treated as
a usage agreement.]**

#### Your name and your edits — `section7.content`

`text1` — Before you open a model, you choose a display name (a nickname is fine). It is kept in your browser's local
storage so that you need not enter it again, and it is sent with your requests to the demo. The other visitors of the
same model see it next to your mouse pointer, your selection and your changes. Each change is recorded in the model
copy's change history (a git repository) with your display name as author, the time and the elements changed.

`text2` — Each model in the demo is a temporary copy. **[changed 2026-11-23: kept for a resume, change log archived]**
An instance stops 30 minutes after it was last used; the copy, its change history and everything entered into it are
then kept for 6 hours, so that a visitor who comes back within that time continues where they left off, and are
deleted after that (or earlier, when a visitor starts from a fresh copy), and in any case 24 hours after the copy was
made. A summary of the change history (who changed which files when, with the display names) is kept in the demo's
logs for 14 days. The next visitor after that starts from the original sample model. We do not keep backups of the
copies.

`text3` — To count the visitors of a model and to show your live pointer, your browser tab also sends a random
identifier, which is generated per tab and kept in the tab's session storage only.

`legalBasis` — Legal basis: Art. 6(1)(f) GDPR (our legitimate interest in providing a collaborative demonstration you
chose to use; joint editing requires showing who changed what). **[decide: or Art. 6(1)(b) GDPR, use under the terms
of use.]**

#### Modelling assistant — `section7.assistant`

`text1` — While the computer that runs it is available, the demo offers a modelling assistant, an AI system based on a
language model. If you use it, your messages, the previous messages of the conversation (at most the last 20) and the
parts of the model the assistant reads to answer are sent from the demo server to a language model that runs on
another computer operated by us on our own premises in Germany **[verify: location of the GPU machine]**. No external
AI provider is involved, and the data is not used to train models. That computer records only that a request was
processed (time, duration), not its content **[verify]**. The conversation is kept only in your browser tab; it is not
stored on the server (except for the short excerpt in the request log, see "Server logs" **[changed 2026-11-23]**) and
ends when you close or reload the tab. Changes the assistant proposes are made only after
you approve them; they then become part of the model copy like your own changes ("Your name and your edits").

`text2` — The assistant's answers are generated automatically and can be wrong. Please do not enter personal data in
your messages.

`legalBasis` — Legal basis: Art. 6(1)(f) GDPR (providing the assistant you chose to use). **[decide]**

#### Server logs — `section7.logs`

`text1` — For each request to the demo, our server logs the time, your IP address, the requested address, the HTTP
status **[verify: the exact fields of eddie's Caddy log for sandbox requests. Caddy's JSON access log records the
request headers by default (only Cookie and Authorization are redacted), which would include the user agent, the
referrer and the display name the demo sends with each request (X-User); either list them here or filter them out of
the log, see the gap list]** and, if you signed in, your email address. We use these logs to operate the demo, to
detect and defend against attacks and abuse, and to fix errors. They are deleted after 90 days. **[decide: 90 days is
longer than rek's 14; shorten, or justify, e.g. by abuse investigations of a public, anonymous service.]**

`text2` — In addition, the demo's own service log records each time a model is opened, with your IP address and, if
you signed in, your email address. This log is deleted after 14 days **[verify: eddie's journald retention
(MaxRetentionSec=14day) applies to the benchwrap user's journal too]**. The programs that serve the individual models
log requests without your IP address **[verify: they see the tunnel address only; and bound their log files, see the
gap list]**. **[changed 2026-11-23: request log of the model servers]** For changes and for the modelling assistant
they record the time, the address requested, the result, a random identifier of your browser tab and your display
name; for the assistant also the first 300 characters of what you asked it and the kinds of change it proposed. These
logs are deleted after 14 days.

`text3` — To protect the demo against overload, it limits the number of requests per IP address. For this, IP
addresses are kept in the server's working memory only, for a few minutes at most, and are not written anywhere.

`legalBasis` — Legal basis: Art. 6(1)(f) GDPR (secure and error-free operation).

#### Cookies and local storage — `section7.cookies`

`text1` — The demo itself sets no cookies. It stores in your browser's local storage your display name and interface
preferences (for example panel widths, filters and view options), and in the session storage of each tab a random tab
identifier (see above). The display name is sent to us with your requests as described above; the preferences do not
leave your device.

`text2` — If sign-in is switched on, the sign-in service sets a cookie that keeps you signed in **[verify: name,
lifetime, and whether further cookies are set during the Google sign-in]**.

`consent` — Because this storage is strictly necessary to provide the service you requested, no consent is required
(Section 25(2) No. 2 TDDDG). The demo uses no analytics, tracking or advertising technologies.

#### Recipients — `section7.recipients`

`text` — Your display name, your edits and your live pointer are visible to the other visitors of the same model.
Apart from that, data from the demo goes only to the processors named in this section (IONOS for the connection,
Google for sign-in if it is switched on) and is accessible to our administrators. We do not sell data or pass it on
for advertising.

#### Your rights — `section7.rights`

`text` — Your rights (access, rectification, erasure, restriction of processing, data portability, objection and
complaint to a supervisory authority) are described in Section 2. Contact: info@vik.works. Because the demo has no
accounts, we can find log entries about you only if you tell us the approximate time of your visit and your IP address
(or, with sign-in, your email address).

---

## Deutsch (`de.json`)

### 7. Öffentliche Demo sandbox.vik.works/benchwrap (BenchWrap) — `section7.title`

`section7.intro` — Unter sandbox.vik.works/benchwrap bieten wir eine öffentliche Demonstration von BenchWrap an, unserer
Software, die Engineering-Modellierungswerkzeuge (Eclipse Capella, Eclipse Papyrus) im Webbrowser und für mehrere
Personen gleichzeitig nutzbar macht. Eine Registrierung gibt es nicht. Besucher arbeiten gemeinsam an geteilten Kopien
von Beispielmodellen. Verantwortlich ist die in Abschnitt 2 genannte Stelle. Dieser Abschnitt gilt nur für die Demo.
Bitte geben Sie in der Demo keine personenbezogenen oder vertraulichen Daten ein: Alles, was Sie eingeben, ist für
andere Besucher sichtbar.

#### Hosting und Verbindungsweg — `section7.hosting`

`text` — Die Demo läuft auf einem von uns betriebenen Server in unseren eigenen Räumlichkeiten in Deutschland. Ihr
Browser verbindet sich mit einem Server der IONOS SE (siehe Abschnitt 3), der die Verbindung entschlüsselt und Ihre
Anfragen über einen verschlüsselten Tunnel an unseren Server weiterleitet. IONOS verarbeitet dabei den Inhalt Ihrer
Anfragen in unserem Auftrag; mit der IONOS SE wurde ein Vertrag zur Auftragsverarbeitung gemäß Art. 28 DSGVO
geschlossen. **[verify: wie oben]**

#### Anmeldung mit Google — `section7.signin` **[decide: nur solange die Anmeldung für die Demo eingeschaltet ist]**

`google` — Ist für den Zugang zur Demo eine Anmeldung erforderlich, melden Sie sich mit Ihrem Google-Konto an. Die
Google Ireland Limited, Gordon House, Barrow Street, Dublin 4, Irland, bestätigt uns Ihre Identität; wir erhalten Ihre
E-Mail-Adresse **[verify: weitere Felder]**. Wir erhalten kein Passwort. Google erfährt, dass Sie sich bei
sandbox.vik.works angemeldet haben. Dabei kann eine Übermittlung an die Google LLC in den USA erfolgen; die Google LLC
ist nach dem EU-US Data Privacy Framework zertifiziert (Angemessenheitsbeschluss der EU-Kommission, Art. 45 DSGVO).

`use` — Solange Sie angemeldet sind, verwendet die Demo Ihre E-Mail-Adresse als Ihren Namen: Sie wird den anderen
Besuchern desselben Modells angezeigt, als Urheber Ihrer Änderungen festgehalten (siehe „Ihr Name und Ihre
Änderungen“) und mit jeder Anfrage in die Server-Logfiles geschrieben (siehe „Server-Logfiles“). **[decide]**

`legalBasis` — Rechtsgrundlage: Art. 6 Abs. 1 lit. f DSGVO (unser berechtigtes Interesse, den Zugang zur Demo zu
beschränken und sie vor Missbrauch zu schützen). **[decide]**

#### Ihr Name und Ihre Änderungen — `section7.content`

`text1` — Bevor Sie ein Modell öffnen, wählen Sie einen Anzeigenamen (ein Pseudonym genügt). Er wird im lokalen
Speicher Ihres Browsers abgelegt, damit Sie ihn nicht erneut eingeben müssen, und mit Ihren Anfragen an die Demo
übermittelt. Die anderen Besucher desselben Modells sehen ihn neben Ihrem Mauszeiger, Ihrer Auswahl und Ihren
Änderungen. Jede Änderung wird in der Änderungshistorie der Modellkopie (einem Git-Repository) mit Ihrem Anzeigenamen
als Urheber, dem Zeitpunkt und den geänderten Elementen festgehalten.

`text2` — Jedes Modell der Demo ist eine vorübergehende Kopie. **[geändert 2026-11-23]** Eine Instanz endet 30 Minuten
nach ihrer letzten Nutzung; die Kopie, ihre Änderungshistorie und alles, was darin eingegeben wurde, werden dann noch
6 Stunden aufbewahrt, damit ein Besucher, der in dieser Zeit zurückkommt, dort weitermachen kann, wo er aufgehört hat,
und danach gelöscht (oder früher, wenn ein Besucher mit einer frischen Kopie beginnt), in jedem Fall 24 Stunden,
nachdem die Kopie angelegt wurde. Eine Zusammenfassung der Änderungshistorie (wer wann welche Dateien geändert hat,
mit den Anzeigenamen) bleibt 14 Tage in den Protokollen der Demo. Der nächste Besucher danach beginnt wieder mit dem
ursprünglichen Beispielmodell. Sicherungskopien der Kopien legen wir nicht an.

`text3` — Um die Besucher eines Modells zu zählen und Ihren Mauszeiger live anzuzeigen, sendet Ihr Browser-Tab
außerdem eine zufällige Kennung, die je Tab erzeugt und nur im Sitzungsspeicher des Tabs abgelegt wird.

`legalBasis` — Rechtsgrundlage: Art. 6 Abs. 1 lit. f DSGVO (unser berechtigtes Interesse, eine gemeinsame
Demonstration bereitzustellen, die Sie nutzen möchten; gemeinsames Bearbeiten setzt voraus, dass erkennbar ist, wer
was geändert hat). **[decide: oder Art. 6 Abs. 1 lit. b DSGVO]**

#### Modellierungsassistent — `section7.assistant`

`text1` — Solange der Rechner, auf dem er läuft, verfügbar ist, bietet die Demo einen Modellierungsassistenten an, ein
KI-System auf Grundlage eines Sprachmodells. Nutzen Sie ihn, werden Ihre Nachrichten, die vorherigen Nachrichten des
Gesprächs (höchstens die letzten 20) und die Teile des Modells, die der Assistent für seine Antwort liest, vom
Demo-Server an ein Sprachmodell übermittelt, das auf einem weiteren von uns betriebenen Rechner in unseren eigenen
Räumlichkeiten in Deutschland läuft **[verify]**. Externe KI-Anbieter sind nicht beteiligt, und die Daten werden nicht
zum Training von Modellen verwendet. Dieser Rechner protokolliert nur, dass eine Anfrage verarbeitet wurde (Zeitpunkt,
Dauer), nicht deren Inhalt **[verify]**. Das Gespräch wird nur in Ihrem Browser-Tab gehalten; es wird nicht auf dem
Server gespeichert (bis auf den kurzen Auszug im Anfrageprotokoll, siehe „Server-Logfiles“ **[geändert 2026-11-23]**)
und endet, wenn Sie den Tab schließen oder neu laden. Vom Assistenten vorgeschlagene Änderungen
werden erst ausgeführt, wenn Sie sie bestätigen; sie werden dann wie Ihre eigenen Änderungen Teil der Modellkopie.

`text2` — Die Antworten des Assistenten werden automatisch erzeugt und können fehlerhaft sein. Bitte geben Sie in
Ihren Nachrichten keine personenbezogenen Daten ein.

`legalBasis` — Rechtsgrundlage: Art. 6 Abs. 1 lit. f DSGVO (Bereitstellung des Assistenten, den Sie nutzen möchten).
**[decide]**

#### Server-Logfiles — `section7.logs`

`text1` — Bei jeder Anfrage an die Demo protokolliert unser Server Zeitpunkt, Ihre IP-Adresse, die aufgerufene
Adresse, den HTTP-Status **[verify: Felder, siehe oben]** und, falls Sie angemeldet sind, Ihre E-Mail-Adresse. Wir
nutzen diese Protokolle für den Betrieb der Demo, zur Erkennung und Abwehr von Angriffen und Missbrauch und zur
Fehlerbehebung. Sie werden nach 90 Tagen gelöscht. **[decide]**

`text2` — Zusätzlich hält das Dienstprotokoll der Demo fest, wann ein Modell geöffnet wird, mit Ihrer IP-Adresse und,
falls Sie angemeldet sind, Ihrer E-Mail-Adresse. Dieses Protokoll wird nach 14 Tagen gelöscht **[verify]**. Die
Programme, die die einzelnen Modelle bereitstellen, protokollieren Anfragen ohne Ihre IP-Adresse **[verify]**.
**[geändert 2026-11-23]** Für Änderungen und für den Modellierungsassistenten halten sie die Zeit, die angefragte
Adresse, das Ergebnis, eine zufällige Kennung Ihres Browser-Tabs und Ihren Anzeigenamen fest; beim Assistenten auch die
ersten 300 Zeichen Ihrer Anfrage und die Arten der vorgeschlagenen Änderungen. Diese Protokolle werden nach 14 Tagen
gelöscht.

`text3` — Zum Schutz vor Überlastung begrenzt die Demo die Zahl der Anfragen je IP-Adresse. Dafür werden
IP-Adressen nur im Arbeitsspeicher des Servers gehalten, höchstens einige Minuten lang, und nirgends gespeichert.

`legalBasis` — Rechtsgrundlage: Art. 6 Abs. 1 lit. f DSGVO (sicherer und fehlerfreier Betrieb).

#### Cookies und lokaler Speicher — `section7.cookies`

`text1` — Die Demo selbst setzt keine Cookies. Sie speichert im lokalen Speicher Ihres Browsers Ihren Anzeigenamen und
Oberflächeneinstellungen (zum Beispiel Spaltenbreiten, Filter und Ansichtsoptionen) und im Sitzungsspeicher jedes Tabs
eine zufällige Tab-Kennung (siehe oben). Der Anzeigename wird wie oben beschrieben mit Ihren Anfragen an uns
übermittelt; die Einstellungen verlassen Ihr Gerät nicht.

`text2` — Ist die Anmeldung eingeschaltet, setzt der Anmeldedienst ein Cookie, das Sie angemeldet hält **[verify]**.

`consent` — Da diese Speicherung für die Bereitstellung des von Ihnen gewünschten Dienstes unbedingt erforderlich ist,
ist keine Einwilligung erforderlich (§ 25 Abs. 2 Nr. 2 TDDDG). Die Demo verwendet keine Analyse-, Tracking- oder
Werbetechnologien.

#### Empfänger — `section7.recipients`

`text` — Ihr Anzeigename, Ihre Änderungen und Ihr Mauszeiger sind für die anderen Besucher desselben Modells sichtbar.
Darüber hinaus gelangen Daten aus der Demo nur an die in diesem Abschnitt genannten Dienstleister (IONOS für die
Verbindung, Google für die Anmeldung, sofern eingeschaltet) und sind unseren Administratoren zugänglich. Wir verkaufen
keine Daten und geben sie nicht zu Werbezwecken weiter.

#### Ihre Rechte — `section7.rights`

`text` — Ihre Rechte (Auskunft, Berichtigung, Löschung, Einschränkung der Verarbeitung, Datenübertragbarkeit,
Widerspruch und Beschwerde bei einer Aufsichtsbehörde) sind in Abschnitt 2 beschrieben. Kontakt: info@vik.works. Da
die Demo keine Konten kennt, können wir Protokolleinträge zu Ihnen nur finden, wenn Sie uns den ungefähren Zeitpunkt
Ihres Besuchs und Ihre IP-Adresse (bei Anmeldung: Ihre E-Mail-Adresse) nennen.
