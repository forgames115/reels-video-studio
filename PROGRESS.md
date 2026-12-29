## ReelStudio 2.10.55 / Media Studio 0.9.1

V zložke ReelStudio/Výstupy vznikajú iba priečinky aktuálnych modeliek (goth, milf, korčuliarka) s podpriečinkami Fotky a Videá. Výstupy odstránených modeliek sa ukladajú mimo tejto zložky, do Archívu modeliek. Hovoriace videá sú takisto v priečinku Videá, s názvom Hlas-SK/ENG/GER/ITA-ID.mp4. Jazyk sa zobrazuje v ReelStudio a MediaHub; bežné video nemá automatický jazyk. Cieľové iBridge priečinky ostávajú rozdelené podľa jazykov.
 
Existujúce lokálne staré priečinky je potrebné zlúčiť bezpečne, so zachovaním odkazov; inštalátor ich automaticky nepresúva. Overené lokálnym testom exportných ciest a rozpoznania všetkých 4 jazykov, bez generovania alebo publikovania.

## ReelStudio 2.10.54
Modelky > Goth > Rúž pre nové fotky: Čierny (jemný) alebo Červený (prirodzený). Natural lipstick texture, subtle edges, and persisted preference for new generations. Video prompts, other models, existing sent tasks remain unchanged.

## ReelStudio 2.10.53

Tmavý dizajn, archív označených úloh, poznámky pre každú modelku, diagnostický log a nové predvoľby fotiek (Seedream 5.5, 3, 4:5, 3K). Nové súbory rešpektujú nakonfigurované výstupné priečinky. Existujúce úlohy a médiá sa neodstraňujú.

# Aktuálny stav – ReelStudio 2.10.51, 29. 12. 2026

- Samostatný súkromný repozitár teraz obsahuje overenú zdrojovú verziu 2.10.51 z manifestu hlavného vydania Media Studio v0.7.0. Pred touto aktualizáciou mal main iba počiatočné dokumenty; žiadna novšia zdrojová vetva nebola prepísaná.
- Nové ikony: `favicon.ico`, `favicon.png`, `favicon.svg`; rozhranie ich načíta cez bezpečne obmedzené lokálne GET cesty. Spúšťač vytváraný v Nastaveniach obsahuje vlastnú ikonu.
- Prenesených 29 presne overených súborov manifestu; používateľské dáta, prihlasovacie údaje, médiá a cache neboli kopírované. Zdrojová verzia a generovacie postupy sa nemenili.
- Ďalší krok: pri inštalácii na ďalšom počítači nastaviť vlastných poskytovateľov. Reálne vzdialené generovanie nie je súčasťou overenia ikony.

---

## Historický záznam pôvodného projektu (19. 12. 2026)

# Stav projektu

- Zámer: nová Windows aplikácia podľa zošita „Reels AI Studio – Seedance a Wan.xlsx“.
- Fáza: analýza zadania a zdrojového zošita. Zdrojový zošit zostal nezmenený.

## 1. Štruktúra a hotová práca

- Zatiaľ neexistuje zdrojový kód aplikácie. V priečinku sú `outputs/`, `work/`, `AGENTS.md` a `PROGRESS.md`.
- Preskúmaný je hárok Reels, prehľad jednotlivých verzií a návod.
- Zistený postup: import videa, voľba lip-syncu a tanca, počet verzií, jedna schvaľovaná úvodná snímka, výber zdroja oblečenia, stav a samostatné výsledky každého videa.
- Požiadavka aplikácie: Seedance 2.5. Obsah pre Wan sa do novej aplikácie prenášať nebude.
- V aplikácii ešte nie je implementovaná žiadna funkcia ani napojenie na generovacie služby.

## 2. Dnešná práca a zmenené súbory

- Dátum: 19. 12. 2026.
- Preskúmaný zošit z `C:/Users/miso/Downloads/Reels AI Studio – Seedance a Wan.xlsx` vrátane hlavných polí fronty, nastavení a postupu.
- Overené, že v aktuálnom Git repozitári nie je nakonfigurovaný vzdialený repozitár. Pokus vytvoriť súkromný repozitár cez pripojenie GitHubu skončil chybou `403 Resource not accessible by integration`.
- Pridaný `AGENTS.md` s používateľom dodanými pravidlami pre ďalšie chaty a ukladanie práce.
- Prvý lokálny commit `f3d38c4` obsahuje počiatočný `PROGRESS.md`.
- Zmenené súbory v tejto aktualizácii: `AGENTS.md`, `PROGRESS.md`.
- Zdrojový Excel nebol upravený. Zatiaľ nebol vytvorený ani commitnutý kód aplikácie.

## 3. Zostáva a presne ďalší krok

- Ďalej vytvoriť minimálny základ Windows aplikácie a jej priebežný Git commit.
- Potom doplniť frontu lokálnych videí, ručný výber a kontrolu úvodného frame-u, výber až desiatich referenčných fotografií, režimy oblečenia a samostatné stavy verzií.
- Následne overiť dostupné API pre generovanie obrázkov a Seedance/Higgsfield. Bez overeného API bude aplikácia generovanie označovať ako nepripojené, nie ako úspešne dokončené.
- Pridať spracovanie chýb, ukladanie výsledkov do priečinkov, používateľský návod a Windows zostavenie.
- Ďalší konkrétny krok: vytvoriť kostru desktopovej aplikácie s oknom pre import videí a panelom schvaľovania úvodnej snímky.
- Projekt má samostatný lokálny Git repozitár v jeho koreňovom priečinku. Prvý lokálny commit bol vytvorený. GitHub remote ešte nie je nastavený.
- Požiadavka na prácu viacerých agentov bola prijatá. V tomto prostredí je dostupný zoznam modelov, ale nástroj na spustenie subagentov sa neponúka, takže paralelní agenti neboli spustení.
- Pokus skontrolovať prihlásený prehliadač na vytvorenie GitHub repozitára zlyhal na čítaní stavu okna. Push preto potrebuje funkčný GitHub remote.
- Ďalší konkrétny krok: vytvoriť kostru desktopovej aplikácie s oknom pre import videí a panelom schvaľovania úvodnej snímky, potom nastaviť GitHub remote.
