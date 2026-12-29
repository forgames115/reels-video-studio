## ReelStudio 2.10.54
Modelky > Goth > Rúž pre nové fotky: Čierny (jemný) alebo Červený (prirodzený). Natural lipstick texture, subtle edges, and persisted preference for new generations. Video prompts, other models, existing sent tasks remain unchanged.

## ReelStudio 2.10.53

Tmavý dizajn, archív označených úloh, poznámky pre každú modelku, diagnostický log a nové predvoľby fotiek (Seedream 5.5, 3, 4:5, 3K). Nové súbory rešpektujú nakonfigurované výstupné priečinky. Existujúce úlohy a médiá sa neodstraňujú.

# ReelStudio 2.10.51

Windows aplikácia ReelStudio – lokálne rozhranie a zdrojový kód verzie 2.10.51 zo schváleného vydania Media Studio v0.7.0. Nová vizuálna ikona je vložená do prehliadača aj do desktopového spúšťača vytváraného cez Nastavenia.

## Spustenie na Windows

1. Získaj Python 3.12 pre Windows a vytvor virtuálne prostredie (`py -3.12 -m venv .venv`).
2. Nainštaluj závislosti: `.venv\Scripts\python.exe -m pip install -r requirements.txt`.
3. Spusti `.venv\Scripts\python.exe server.py`; rozhranie sa otvorí iba na lokálnej adrese `http://127.0.0.1:8765/`. Ak už ReelStudio beží, najskôr ukonči pôvodný server.
4. Účty a prístupy nastav samostatne v aplikácii. V repozitári nie sú prihlasovacie údaje ani osobné médiá. V Nastaveniach možno vytvoriť osobný `ReelStudio.exe`, ak na ploche ešte neexistuje.

Balík všetkých súčastí a kompletný inštalátor zostávajú v hlavnom projekte [Media-Studio](https://github.com/forgames115/Media-Studio). Táto kópia obsahuje len ReelStudio. FFmpeg/iné externé nástroje podľa funkcie nastav podľa hlavného návodu.
