# Architektura

## Zasada porzadkujaca

Silnik symulacji nie wie nic o optymalizacji, a strategia sterowania nie wie nic o
rozliczaniu kosztu. Jedynym punktem styku jest kontrakt `ControlStrategy`: strategia
dostaje obraz swiata z krzywa cen na horyzoncie planowania i zwraca liste komend do
urzadzen. Z tego podzialu wynika kluczowa wlasciwosc projektu - dwa porownywane
przebiegi moga wspoldzielic identyczne dane wejsciowe i roznic sie wylacznie strategia.

```
                    +--------------------------------------+
   HTTP / WS  --->   |  api/ (FastAPI)  ws/ (telemetria)    |
                    +------------------+-------------------+
                                       |
                    +------------------v-------------------+      +----------------------+
                    |  services/SimulationService          |<-----| catalog/ +           |
                    |  build_shared_inputs, build_runner   |      | CatalogService:      |
                    |  run_batch, compare, start_live      |      | urzadzenia z kart,   |
                    +------------------+-------------------+      | kreator budynku      |
                                                                  +----------------------+
                                       |
        +------------------------------+------------------------------+
        |                              |                              |
+-------v--------+          +----------v---------+        +-----------v----------+
| simulation/    |          | control/           |        | metrics/             |
| runner, world, |<-------->| baseline, regulowa,|        | raport, porownanie,  |
| devices,       |  komendy | planning, rolety   |        | komfort, eksport CSV |
| thermal,       |          +--------------------+        +-----------+----------+
| environment    |                                                    |
+-------+--------+                                        +-----------v----------+
        |                                                 | storage/ (SQLite)    |
+-------v--------+                                        | historia przebiegow  |
| tariff/        |                                        +----------------------+
| krzywe cen,    |
| kalendarz swiat|
+----------------+
```

## Warstwy

### `simulation/` - silnik

`SimulationRunner` wykonuje krok symulacji (domyslnie jedna minuta) w **stalej
kolejnosci**:

1. **probkowanie otoczenia** - pogoda i obecnosc domownikow na biezaca chwile,
2. **doreczenie zgloszen** uzytkownika zaplanowanych na te minute,
3. **odpytanie strategii** i wykonanie zwroconych komend,
4. **krokowanie urzadzen** w dwoch fazach: najpierw odbiorniki i generacja, potem
   magazyn energii, ktory musi znac bilans mocy pozostalych urzadzen,
5. **calkowanie modelu termicznego** budynku strumieniami zebranymi na magistrali cieplnej,
6. **rozliczenie energii i kosztu** wedlug taryfy.

Miedzy krokiem 4 a 5 dziala **ochrona przylacza**: jesli suma mocy przekracza moc umowna,
odbiorniki przerywalne sa ograniczane (najpierw te, ktore nie laduja awaryjnie). Mechanizm
odpowiada ukladowi dynamicznego zarzadzania moca w rzeczywistej instalacji, wiec dziala w
**obu** porownywanych scenariuszach.

Ustalona kolejnosc i jeden generator losowy o zadanym ziarnie daja pelna powtarzalnosc:
ten sam scenariusz z tym samym ziarnem zwraca identyczny szereg czasowy.

Urzadzenia dziedzicza z klasy `Device` i komunikuja sie ze swiatem wylacznie przez:

- zwracana moc (dodatnia - pobor, ujemna - generacja),
- magistrale cieplna `ThermalBus` (moc HVAC, zyski sloneczne, zyski bytowe),
- wlasne liczniki komfortu (niedotrzymane terminy, minuty bez cieplej wody).

### `control/` - sterowanie

| Modul | Rola |
| --- | --- |
| `naive.py` | Scenariusz odniesienia: zadanie rusza natychmiast, nastawy stale. |
| `rule_based.py` | Planer regulowy w schemacie rolling horizon (przeliczenie co godzine). |
| `planning.py` | Narzedzia wspolne: siatka minutowa cen, profile mocy, tabela rezerwacji mocy przylacza, prognoza obciazenia nieprzesuwalnego. |
| `blinds.py` | Sterowanie roletami - wspolne dla obu scenariuszy, wiec nie zaklamuje porownania. |

Planer regulowy dziala na czterech mechanizmach: przesuniecie nieprzerywalnych cykli AGD,
rozbicie ladowania na najtansze godziny, wykorzystanie bezwladnosci cieplnej budynku i
zasobnika CWU jako magazynu energii oraz arbitraz magazynu energii. Wszystkie decyzje
przechodza przez wspolna **tabele rezerwacji mocy**, ktora pilnuje mocy umownej - bez niej
wszystkie odbiorniki zbieglyby sie w te sama najtansza godzine. Szczegoly regul:
[modele.md](modele.md#planer-regulowy).

### `metrics/` - ocena

`RunReport` zbiera koszt w rozbiciu na energie, dystrybucje i oplaty stale, bilans
energii, udzial stref tanich, moc szczytowa, slad weglowy, metryki komfortu oraz zuzycie
w podziale na urzadzenia i strefy. `ComparisonReport` zestawia dwa raporty i liczy
oszczednosc wraz z ekstrapolacja miesieczna i roczna.

Porownanie jest oznaczane jako **nieporownywalne**, gdy ktorykolwiek przebieg naruszyl
ograniczenia twarde. Dodatkowo raport generuje uwagi tekstowe (np. o roznicy zuzycia
energii wynikajacej z cyklu niezakonczonego na koncu horyzontu), zeby liczba oszczednosci
nie byla interpretowana w oderwaniu od kontekstu.

### `catalog/` - katalog urzadzen i kreator budynku

Silnik pracuje na `ScenarioConfig`, ale scenariusz nie jest juz pisany recznie: powstaje z
opisu budynku i urzadzen z katalogu. Warstwa ma trzy czesci:

| Modul | Rola |
| --- | --- |
| `models.py` | Kategorie urzadzen jako modele Pydantic z polami certyfikatu (etykieta, jednostka, zrodlo, zakres) oraz opis pol dla formularza. |
| `converters.py` | Przeliczenie danych z dokumentow na konfiguracje urzadzen silnika i stale modelu, ktorych dokumenty nie podaja. |
| `composer.py` | `BuildingSpec` i `compose_scenario()`: parametry cieplne z metrazu i standardu izolacji, ogrzewanie wedlug typu budynku, domownicy, reguly zgloszen; sprawdzenie, czy dobor urzadzen ma sens. |

Wbudowane urzadzenia i budynki sa plikami YAML (`data/catalog/devices.yaml`,
`data/buildings/*.yaml`), a dodane przez uzytkownika - rekordami w bazie.
`CatalogService` laczy oba zrodla i sklada scenariusze; budynek zapisany w kreatorze jest
od razu dostepny dla `SimulationService`. Rekord bazy, ktorego nie da sie wczytac (np. po
zmianie katalogu), jest pomijany z ostrzezeniem w logu zamiast blokowac start aplikacji.

### `services/` - orkiestracja

`SimulationService` buduje **wspolne dane wejsciowe** (`build_shared_inputs`) i wstrzykuje
je do obu przebiegow, prowadzi przebiegi wsadowe (`run_batch`, `compare`) oraz na zywo
(`start_live`, `stop_live`, `set_speed`, `send_command`). Przebiegi na zywo to zadania
asynchroniczne, ktorych stan zyje w instancji serwisu - dlatego serwis jest pojedynczy na
caly czas dzialania aplikacji. Scenariusze pobiera z `CatalogService`.

### `storage/` - historia

Baza przechowuje historie przebiegow i porownan oraz urzadzenia i budynki uzytkownika
(tabele `catalog_devices` i `buildings`; dane jako dokument JSON). Kolumny skalarne (koszt, cena srednia, moc szczytowa, ocena komfortu) sluza do listowania
i sortowania w interfejsie, a pelne raporty i szeregi czasowe sa zapisywane jako dokumenty
JSON. Uklad pozwala rozwijac strukture raportu bez migracji bazy - w projekcie badawczym
zestaw wskaznikow jeszcze ewoluuje. Schemat tworzy sie leniwie przy pierwszym uzyciu
sesji, wiec skrypty offline nie wymagaja osobnej inicjalizacji.

### `frontend/` - interfejs

| Strona | Rola |
| --- | --- |
| Konfigurator | wybor scenariusza, taryfy, daty, dlugosci, ziarna i trybu; podglad krzywej cen wybranej doby |
| Pulpit | przebieg na zywo lub raport zakonczonego przebiegu: rzut mieszkania z kafelkami urzadzen, wykresy mocy i temperatur, panel sterowania recznego |
| Porownanie | panel oszczednosci, wykresy zestawiajace oba przebiegi, raporty obok siebie, eksport CSV |
| Historia | zapisane porownania i przebiegi z filtrowaniem i sortowaniem |
| Moje budynki | lista budynkow i kreator w trzech krokach: dane budynku, urzadzenia z katalogu, podglad wyliczonych parametrow i zapis |
| Katalog urzadzen | urzadzenia wedlug kategorii ze zrodlem danych i formularz dodania urzadzenia budowany z opisu pol kategorii |

Stan przebiegu na zywo trzyma sklep Zustand z buforem cyklicznym ostatnich 720 probek -
dluga sesja nie moze zajac dowolnej ilosci pamieci przegladarki.

## Przeplyw danych w porownaniu

1. Klient wysyla `POST /api/comparisons` ze scenariuszem, taryfa, data, dlugoscia i ziarnem.
2. Serwis buduje **jeden** zestaw danych wejsciowych: szereg pogodowy, przebieg obecnosci
   domownikow, plan zgloszen uzytkownika.
3. Powstaja dwa niezalezne swiaty urzadzen, kazdy ze swoja strategia; runnery przeliczaja
   ten sam przedzial czasu.
4. Z wynikow powstaja dwa raporty i jedno porownanie; wszystko trafia do bazy.
5. Klient otrzymuje `ComparisonReport` i moze pobrac szeregi czasowe albo eksport CSV.

## Kluczowe decyzje projektowe

| Decyzja | Powod |
| --- | --- |
| Krok jednominutowy | Cykle AGD i rozbior cieplej wody zmieniaja sie w minutach; siatka godzinowa ukrylaby naruszenia komfortu. |
| Zapis szeregu co 15 minut | Metryki komfortu licza sie w kazdym kroku, ale przesylanie i zapisywanie kazdej minuty byloby marnotrawstwem. |
| Rolling horizon zamiast planu na caly okres | Odpowiada wiedzy rzeczywistego systemu: prognoza jest znana na 36 godzin, nie na tydzien. |
| Zasada zobowiazania (raz podjeta decyzja nie jest cofana) | Stabilne zachowanie i mozliwosc przesledzenia decyzji w raporcie. |
| Ochrona przylacza w obu scenariuszach | Zabezpieczenie glowne jest wlasciwoscia instalacji, nie systemu optymalizacji. |
| Komfort jako ograniczenie twarde | Bez tego najtanszym rozwiazaniem byloby nie wykonywac zadan. |
