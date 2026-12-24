<p align="center">
  <img src="ikonok/sajat/movies2.png" alt="Filmek Adatbázis ikon: filmcsapó" width="96">
</p>

<h1 align="center">Filmek Adatbázis</h1>

<p align="center">
  Film- és sorozatkatalógus Linuxra: mi van meg, melyik tárolón, milyen minőségben.
</p>

![A Filmek Adatbázis kártyanézete borítóképekkel](docs/kepek/adatbazis.png)

A Filmek Adatbázis egy magyar nyelvű asztali program a saját filmek és sorozatok
nyilvántartására. Az adatok a gépeden maradnak, internet nélkül is működik. Ha több gépet
használsz, egy saját, privát GitHub-tárolón keresztül szinkronizálhatod őket.

> **Megjegyzés az AI-közreműködésről:** A kód nagy része AI (Claude) segítségével
> készült, emberi tervezés, irányítás és folyamatos ellenőrzés mellett. A
> funkcionalitásért és a projekt irányáért a szerző felel.

## Mit tud?

| Terület | Mit kínál |
|---|---|
| **Katalógus** | Filmek és sorozatok, több rész és évad, kártya- és listanézet borítóképekkel |
| **Felvétel** | Lépésenkénti varázsló, utólagos szerkesztés, több rész vagy évad együtt is |
| **Adatlap** | Műfaj, időtartam, felbontás, hang, felirat, szereplők, szinkronhangok, értékelés |
| **Keresés és szűrés** | Cím, műfaj, tárolási hely, minőség, típus, ünnepi filmek |
| **Tárolók** | Hol van meg a film, mekkora, lejátszható-e onnan a TV-n |
| **Kezdőoldal** | Legutóbb hozzáadott címek, decemberben karácsonyi és szilveszteri ajánló |
| **Szinkron** | Két gép adatainak összefésülése privát GitHub-tárolón át, ütközésnél rákérdez |
| **Mentés** | Az adatbázis exportálása és importálása |
| **Megjelenés** | Modern és klasszikus sötét téma |

<details markdown="1">
<summary><b>Így néz ki a kezdőoldal</b></summary>

![A kezdőoldal a legutóbb hozzáadott címekkel és az ünnepi ajánlóval](docs/kepek/kezdooldal.png)

</details>

A képeken látható filmek, sorozatok és borítók kitaláltak.

## Telepítés

```bash
git clone https://github.com/szaboger86/Filmek-Adatbazis.git
cd Filmek-Adatbazis
```

### Debian csomagból

```bash
bash packaging/deb/build_deb.sh
sudo apt install ./dist/filmek-adatbazis-*.deb
```

A csomag a rendszer PySide6-ját használja, ezért olyan kiadás kell hozzá, amelynek a
tárolójában megvannak a `python3-pyside6` csomagok (például Debian 13).

> **Ha nem a `main` ágról építesz**, add meg az ág nevét is. Így a csomag külön néven és külön
> adatbázissal, a stabil változat mellé települ, különben felülírja azt:
> `BUILD_BRANCH=dev bash packaging/deb/build_deb.sh`

### Futtatás forrásból

Python 3.11 vagy újabb és a `python3-venv` csomag kell hozzá.

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
./run.sh
```

## Hol vannak az adatok?

A helyet a program dönti el aszerint, hogy honnan fut. A **Súgó → Adatbázisok helye…** menüpont
megmutatja, éppen melyiket használja.

| Változat | Adatbázis |
|---|---|
| Telepített | `~/.local/share/FilmekAdatbazis/movies.db` |
| Telepített előzetes vagy fejlesztői (`BUILD_BRANCH` megadásával) | `~/.local/share/FilmekAdatbazis-Preview/movies.db` |
| Forrásból futtatott | `_appdata/dev/movies.db` a projekt mappájában |

## Szinkronizálás két gép között

1. Hozz létre a GitHubon egy üres, **privát** tárolót az adataidnak.
2. A programban nyisd meg az **Adatok → Szinkronizálás (GitHub)…** ablakot, és add meg a címét.
3. Ismételd meg ugyanezt a másik gépen is.

A program ezután indításkor, módosítás után, 5 percenként és kilépéskor magától szinkronizál.
A borítók is átkerülnek. Mielőtt a másik gép adatai bekerülnek, mindig biztonsági mentés készül.

## Licenc

Copyright (c) 2026 Szabó Gergely

Ez a projekt a **CC BY-NC-SA 4.0** licenc alatt áll, magyarázó záradékkal kiegészítve.
**Nem értékesíthető.** Részletek: [license.md](license.md)

## Fejlesztőknek

<details markdown="1">
<summary><b>A projekt szerkezete</b></summary>

```text
Filmek-Adatbazis/
├── app/
│   ├── main.py           indítás, egypéldányos védelem, hibanaplózás
│   ├── main_window.py    főablak: menü, navigáció, szűrők, nézetek
│   ├── config.py         verzió, csatorna, útvonalak, naplózás
│   ├── changelog.html    a programban látható változásnapló
│   ├── db/               SQLite-adatbázis
│   ├── datasync/         szinkronizálás a GitHubon keresztül
│   ├── dialogs/          részletek, szerkesztő, beállítások, súgó, napló
│   ├── views/            kezdőoldal, kártya- és listanézet, tárolók
│   ├── wizard/           új tétel, új tároló, import és export varázsló
│   ├── themes/           témák és ikonok
│   ├── tools/            karbantartó szkriptek
│   └── utils/            közös segédfüggvények
├── cover/                borítóképek
├── ikonok/               program- és szolgáltatóikonok
├── packaging/deb/        a .deb csomag készítése
└── tests/                automatikus tesztek
```

</details>

<details markdown="1">
<summary><b>Ágak és verziószámok</b></summary>

| Ág | Mire való |
|---|---|
| `main` | stabil változat |
| `preview` | előzetes változat |
| `dev` | fejlesztés |

Az ág csatornáját az `app/config.py` `APP_BUILD_CHANNEL` értéke adja meg, a verziószámot az
`APP_VERSION`. A számozás szabályai: [version_rules.md](version_rules.md)

</details>

<details markdown="1">
<summary><b>Csomagkészítés: amire figyelni kell</b></summary>

- A telepített állapotot az `app/config.py` `IS_INSTALLED` sora ismeri fel a
  `/usr/share/filmek-adatbazis` útvonalból. Ha a telepítési hely változik, ezt is át kell írni,
  különben a program rossz helyen keresi az adatbázist.
- A csomagkészítő a `cover/` mappa tartalmát is a csomagba teszi.

</details>

<details markdown="1">
<summary><b>Kódellenőrzés, tesztek, naplózás</b></summary>

A Ruff beállításai a `pyproject.toml` fájlban vannak (a Ruffot külön kell telepíteni):

```bash
ruff check .
```

A szinkronizálás tesztjei:

```bash
venv/bin/python -m unittest tests/test_datasync.py
```

A naplózás környezeti változókkal is állítható:

```bash
FILMEK_LOG_LEVEL=INFO FILMEK_LOG_CONSOLE=1 FILMEK_LOG_FILE=1 ./run.sh
```

</details>

<details markdown="1">
<summary><b>Windows</b></summary>

Jelenleg nincs karbantartott Windows-változat. A korábbi munka jegyzetei:

- [Windows build](docs/windows_build.md)
- [First Run Wizard](docs/windows-first-run-wizard.md)

</details>
