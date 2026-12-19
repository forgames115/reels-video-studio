# Stav projektu

- Zámer: nová Windows aplikácia podľa zošita „Reels AI Studio – Seedance a Wan.xlsx“.
- Fáza: analýza zadania a zdrojového zošita. Zdrojový zošit zostal nezmenený.

## 1. Štruktúra a hotová práca

- Zatiaľ neexistuje zdrojový kód aplikácie. V priečinku sú iba `outputs/`, `work/` a tento súbor.
- Preskúmaný je hárok Reels, prehľad jednotlivých verzií a návod.
- Zistený postup: import videa, voľba lip-syncu a tanca, počet verzií, jedna schvaľovaná úvodná snímka, výber zdroja oblečenia, stav a samostatné výsledky každého videa.
- Požiadavka aplikácie: Seedance 2.5. Obsah pre Wan sa do novej aplikácie prenášať nebude.
- V aplikácii ešte nie je implementovaná žiadna funkcia ani napojenie na generovacie služby.

## 2. Dnešná práca a zmenené súbory

- Dátum: 19. 12. 2026.
- Preskúmaný zošit z `C:/Users/miso/Downloads/Reels AI Studio – Seedance a Wan.xlsx` vrátane hlavných polí fronty, nastavení a postupu.
- Overené, že v aktuálnom Git repozitári nie je nakonfigurovaný vzdialený repozitár. Pokus vytvoriť súkromný repozitár cez pripojenie GitHubu skončil chybou `403 Resource not accessible by integration`.
- Zmenený súbor: `PROGRESS.md`.
- Zdrojový Excel nebol upravený. Zatiaľ nebol vytvorený ani commitnutý kód aplikácie.

## 3. Zostáva a presne ďalší krok

- Ďalej vytvoriť minimálny základ Windows aplikácie a jej priebežný Git commit.
- Potom doplniť frontu lokálnych videí, ručný výber a kontrolu úvodného frame-u, výber až desiatich referenčných fotografií, režimy oblečenia a samostatné stavy verzií.
- Následne overiť dostupné API pre generovanie obrázkov a Seedance/Higgsfield. Bez overeného API bude aplikácia generovanie označovať ako nepripojené, nie ako úspešne dokončené.
- Pridať spracovanie chýb, ukladanie výsledkov do priečinkov, používateľský návod a Windows zostavenie.
- Ďalší konkrétny krok: vytvoriť kostru desktopovej aplikácie s oknom pre import videí a panelom schvaľovania úvodnej snímky.
- Na GitHub zatiaľ nemožno odosielať, kým nebude vytvorený prázdny vzdialený repozitár a nastavený jeho remote.
