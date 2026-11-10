# Symulator energooszczednego inteligentnego budynku

Aplikacja przelicza dobe po dobie prace inteligentnego budynku rozliczanego w taryfie
**TAURON Tanie Godziny (G13s)** i odpowiada na jedno pytanie: **ile realnie oszczedza
sterowanie swiadome cen energii, jesli nie wolno pogorszyc komfortu domownikow.**

Kazde badanie to dwa przebiegi na **identycznych danych wejsciowych** - tej samej
pogodzie, tym samym rozkladzie obecnosci domownikow i tych samych zgloszeniach
uzytkownika (pralka zaladowana o 19:30, samochod podlaczony na noc). Rozni je wylacznie
strategia sterowania. Dzieki temu roznica kosztu jest przypisana optymalizacji, a nie
przypadkowi.

```
scenariusz + taryfa + ziarno losowe
              |
    +---------+---------+
    |                   |
 bez optymalizacji   z optymalizacja      <- ta sama pogoda, obecnosc, zgloszenia
    |                   |
 koszt, komfort      koszt, komfort
    +---------+---------+
              |
      raport porownawczy (oszczednosc, cena srednia, moc szczytowa, CO2)
```

## Co jest modelowane

| Obszar | Model |
| --- | --- |
| Budynek | obwod RC (pojemnosc cieplna, wspolczynnik strat, wentylacja), zyski sloneczne i bytowe |
| Ogrzewanie i chlodzenie | pompa ciepla o COP zaleznym od temperatury (ulamek sprawnosci Carnota), klimatyzacja o stalym EER |
| Ciepla woda | zasobnik warstwowy (4 wezly), przeplyw tlokowy przy rozbiorze, straty postojowe |
| AGD | cykle nieprzerywalne o energii i czasie programu z etykiety energetycznej, zaleznosci miedzy urzadzeniami (suszarka po pralce) |
| Urzadzenia | katalog modeli rynkowych opisanych danymi z etykiet UE, EPREL, Keymark i kart katalogowych; wlasne urzadzenia dodawane formularzem |
| Samochod i gniazdka | odbiorniki przerywalne z gwarancja dotrzymania terminu |
| Generacja | instalacja PV (model sloneczny z azymutem i elewacja), magazyn energii |
| Otoczenie | pogoda z Open-Meteo lub generator syntetyczny, model obecnosci i rozbioru cieplej wody |
| Taryfa | cenniki ze stawka energii i dystrybucji kazdej strefy, harmonogram stref w miesiacach i rodzajach dni, oplaty stale |

## Strategie sterowania

| Identyfikator | Opis |
| --- | --- |
| `baseline` | Bez optymalizacji: kazde zadanie rusza natychmiast, nastawy stale. Punkt odniesienia. |
| `optimized` | Planer regulowy: przesuniecie cykli AGD i ladowania w najtansze godziny, praca na bezwladnosci cieplnej budynku i zasobnika CWU, plan magazynu energii z prognozy PV i obciazenia (programowanie dynamiczne). |

Komfort jest **ograniczeniem, nie jednym ze skladnikow oceny**. Przebieg, w ktorym
zadanie nie zostalo wykonane przed terminem, jest oznaczany jako nieporownywalny -
oszczednosc uzyskana przez niewykonanie pracy nie jest oszczednoscia.

## Szybki start

Wymagania: Python 3.12, Node.js 20.

### Backend

Linux, macOS, GitHub Codespaces:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Windows (PowerShell):

```powershell
cd backend
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Gdy `python3 -m venv` konczy sie bledem `ensurepip is not available` (Debian/Ubuntu bez
pakietu `python3.12-venv`) albo w systemie jest inna wersja Pythona niz 3.12, srodowisko
mozna utworzyc narzedziem `uv`:

```bash
deactivate 2>/dev/null; rm -rf .venv
pip install uv
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r requirements-dev.txt
```

API: <http://localhost:8000/api>, dokumentacja OpenAPI: <http://localhost:8000/docs>.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Interfejs: <http://localhost:5173> (zapytania `/api` i `/ws` sa proxowane na port 8000).

### Docker

```bash
docker compose up --build
```

### Bez serwera

Porownanie mozna przeliczyc z linii komend - przydaje sie do generowania danych do
pracy dyplomowej:

```bash
cd backend
python scripts/run_comparison.py --days 7 --offline
python scripts/run_comparison.py --scenario house_pv --start 2026-01-12 --days 14 --out exports/
python scripts/run_comparison.py --seeds 0 1 2 3 4
python scripts/run_comparison.py --scenario apartment --comfort 21 25   # wlasne pasmo komfortu
```

Flaga `--offline` wymusza generator pogody syntetycznej, wiec przebieg nie wymaga sieci
i jest w pelni powtarzalny.

## Dane wejsciowe

Budynki wbudowane (`backend/data/buildings/`):

| Plik | Opis |
| --- | --- |
| `default.yaml` | Dom jednorodzinny 140 m2, 3 osoby, pompa ciepla, zasobnik CWU 250 l, wallbox i samochod |
| `apartment.yaml` | Mieszkanie 62 m2, 2 osoby, ogrzewanie miejskie, elektryczny podgrzewacz CWU |
| `house_pv.yaml` | Dom 140 m2 jak wyzej, z instalacja PV 6 kWp i magazynem energii |

Budynek jest opisany typem, metrazem, standardem izolacji, liczba domownikow i
urzadzeniami z katalogu (`backend/data/catalog/devices.yaml`). Wlasne budynki i urzadzenia
tworzy sie w interfejsie (strony "Moje budynki" i "Katalog urzadzen") - trafiaja do bazy i sa
od razu dostepne w konfiguratorze. Sposob skladania budynku opisuje
[docs/modele.md](docs/modele.md#kreator-budynku).

Wszystkie budynki leza we Wroclawiu (51,108 N, 17,039 E, strefa `Europe/Warsaw`). Taryfe
wybiera sie dla przebiegu albo porownania (`backend/data/tariffs/`):

| Plik | Taryfa |
| --- | --- |
| `tauron_g13s.json` | TAURON G13s "Tanie Godziny" - domyslna, punkt odniesienia |
| `pge_g12w.json` | PGE G12w - dwie strefy, dni wolne w calosci w strefie nocnej |
| `enea_g13active.json` | Enea EneoPewnosc G13active - trzy strefy o godzinach zmiennych co miesiac |
| `energa_g12r.json` | Energa G12r "Ekonomiczna Dolina" - dwie strefy, ten sam podzial doby przez caly rok |

Ceny energii, stawki dystrybucyjne i oplaty stale (brutto) pochodza z cennikow sprzedawcow i
operatorow na 2026 r.; zestawienie i zrodla w [docs/modele.md](docs/modele.md#taryfa).
Stawka jakosciowa, oplata OZE, kogeneracyjna i mocowa sa pominiete - sa takie same w kazdej
taryfie. Cena odsprzedazy energii z PV (0,35 zl/kWh) jest stalym przyblizeniem net-billingu.

Wszystkie pliki taryf maja wspolny format: oplaty stale (`fixed_fees`), cenniki z cena
energii i dystrybucji kazdej strefy (`price_sets`) oraz harmonogram godzin stref w
miesiacach i rodzajach dni (`schedule`). Zmiana ceny to zmiana jednej liczby w pliku i
ponowne uruchomienie backendu; opis pol w [docs/modele.md](docs/modele.md#format-definicji-taryfy).

Te same dane wejsciowe w kazdej taryfie - zestawienie taryf z linii komend:

```bash
python scripts/run_comparison.py --tariff all --start 2026-01-12 --days 14 --offline
```

## Testy i kontrola jakosci

```bash
cd backend
python -m pytest              # 344 testy
python -m ruff check .
python -m mypy app scripts

cd ../frontend
npm run lint
npm run typecheck
npm test                      # testy jednostkowe (Vitest)
npm run test:e2e              # scenariusze end-to-end (Playwright)
```

## Dokumentacja

| Dokument | Zawartosc |
| --- | --- |
| [docs/wymagania.md](docs/wymagania.md) | Wymagania funkcjonalne i niefunkcjonalne, kryteria akceptacji |
| [docs/architektura.md](docs/architektura.md) | Warstwy systemu, kolejnosc kroku symulacji, przeplyw danych |
| [docs/modele.md](docs/modele.md) | Modele fizyczne i ich zalozenia, wzory, zrodla parametrow |
| [docs/api.md](docs/api.md) | Endpointy REST, protokol WebSocket, format eksportu |
| [docs/plan-testow.md](docs/plan-testow.md) | Zakres testow, wlasciwosci weryfikowane na kazdym poziomie |

## Struktura repozytorium

```
backend/
  app/
    api/          endpointy REST i schematy odpowiedzi
    catalog/      katalog urzadzen z danych certyfikatow i skladanie budynku w scenariusz
    control/      strategie sterowania (baseline, regulowa) i narzedzia planowania
    core/         konfiguracja czytana ze zmiennych srodowiskowych SBS_*
    metrics/      raport przebiegu, porownanie, metryki komfortu, eksport CSV
    services/     warstwa orkiestracji przebiegow wsadowych i na zywo
    simulation/   silnik, urzadzenia, modele termiczne, otoczenie (pogoda, obecnosc)
    storage/      historia przebiegow, urzadzenia i budynki uzytkownika w SQLite
    tariff/       definicje taryf, kalendarz swiat, krzywe cen
    ws/           kanal telemetrii WebSocket
  data/           katalog urzadzen, budynki, taryfy, baza SQLite, cache pogody
  scripts/        narzedzia wiersza polecen
  tests/          testy jednostkowe, integracyjne i API
frontend/
  src/
    api/          klient HTTP i typy odpowiadajace modelom backendu
    components/   kafelki urzadzen, rzut mieszkania, panel sterowania, wykresy
    lib/          logika formularza urzadzenia i kreatora budynku
    pages/        konfigurator, pulpit na zywo, porownanie, historia, budynki, katalog
    store/        stan przebiegu na zywo (Zustand)
  tests/          testy jednostkowe (Vitest)
  e2e/            scenariusze Playwright
```
