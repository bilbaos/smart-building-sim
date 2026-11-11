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
        |                                                 | storage/ (SQLAlchemy |
+-------v--------+                                        | + Alembic) albo      |
| tariff/        |                                        | pamiec sesji goscia  |
| krzywe cen,    |                                        +----------------------+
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

### `storage/` - baza danych

Trwale dane (konta, sesje kont, urzadzenia, konfiguracje, taryfy z wersjami cennikow,
przebiegi, szeregi czasowe, porownania) leza w bazie relacyjnej obslugiwanej przez
SQLAlchemy 2. Schemat tworza **wylacznie migracje Alembic** (`backend/migrations/`);
serwer przy starcie podnosi baze do najnowszej rewizji i zasiewa dane domyslne
(`SBS_AUTO_MIGRATE`), a test `test_migrations_create_exactly_the_model_schema` pilnuje, ze modele ORM i
migracje opisuja ten sam schemat. Szczegoly w sekcji
[Konta, uprawnienia i baza danych](#konta-uprawnienia-i-baza-danych).

### `auth/` - uwierzytelnianie i polityka dostepu

| Modul | Rola |
| --- | --- |
| `passwords.py` | Argon2id (`argon2-cffi`), zasady loginu i sily hasla, porownanie w stalym czasie takze dla nieistniejacego konta. |
| `principal.py` | `Principal` - kto wywoluje: rola (`guest`, `user`, `admin`), konto albo sesja goscia, token CSRF. |
| `policy.py` | **Jedyne miejsce decyzji o dostepie**: zakres wlasciciela zapytan, prawo edycji, przejscia statusow urzadzen, zakaz usuniecia wlasnego konta. |
| `rate_limit.py` | Limit prob w oknie przesuwnym (logowanie, zakladanie kont i sesji goscia). |

`services/workspace.py` udostepnia jednolity interfejs przestrzeni roboczej: dla konta to
repozytoria bazy filtrowane po `owner_id`, dla goscia - jego magazyn w pamieci
(`services/guest_store.py`). Serwisy symulacji i katalogu nie wiedza, z ktorym wariantem
pracuja, wiec logika symulacji i optymalizacji pozostala bez zmian.

### `frontend/` - interfejs

| Strona | Rola |
| --- | --- |
| Konfigurator | wybor scenariusza, taryfy, daty, dlugosci, ziarna i trybu; podglad krzywej cen wybranej doby |
| Pulpit | przebieg na zywo lub raport zakonczonego przebiegu: rzut mieszkania z kafelkami urzadzen, wykresy mocy i temperatur, panel sterowania recznego |
| Logowanie | logowanie, rejestracja i "Kontynuuj jako gosc"; pokazywane, gdy nie ma sesji |
| Porownanie | panel oszczednosci, wykresy zestawiajace oba przebiegi, raporty obok siebie, eksport CSV i JSON |
| Historia | (konto) zapisane porownania i przebiegi z filtrowaniem, sortowaniem, wersja cennika i eksportem |
| Moje budynki | lista budynkow (3 domyslne + wlasne) i kreator w trzech krokach; edycja i usuwanie wlasnych |
| Katalog urzadzen | urzadzenia globalne i wlasne ze statusem, formularz dodania i edycji, zgloszenie do zatwierdzenia |
| Panel administratora | (administrator) urzadzenia do zatwierdzenia, edycja cennikow z historia wersji, konta z usuwaniem, wszystkie przebiegi |

Stan przebiegu na zywo trzyma sklep Zustand z buforem cyklicznym ostatnich 720 probek -
dluga sesja nie moze zajac dowolnej ilosci pamieci przegladarki. Drugi sklep
(`useAuthStore`) trzyma biezaca sesje z `/api/auth/me` i token CSRF; po odpowiedzi 401
interfejs wraca do ekranu logowania. Menu i trasy sa dopasowane do roli (`lib/access.ts`),
ale to tylko wygoda - uprawnienia egzekwuje backend.

## Przeplyw danych w porownaniu

1. Klient wysyla `POST /api/comparisons` ze scenariuszem, taryfa, data, dlugoscia i ziarnem.
2. Serwis buduje **jeden** zestaw danych wejsciowych: szereg pogodowy, przebieg obecnosci
   domownikow, plan zgloszen uzytkownika.
3. Powstaja dwa niezalezne swiaty urzadzen, kazdy ze swoja strategia; runnery przeliczaja
   ten sam przedzial czasu.
4. Z wynikow powstaja dwa raporty i jedno porownanie; u konta trafiaja do bazy (z
   wlascicielem, migawka konfiguracji i wersja cennika), u goscia - do pamieci sesji.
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
| Nieprzezroczysta sesja w ciasteczku httpOnly zamiast JWT | Sesje mozna natychmiast uniewaznic (wylogowanie, usuniecie konta); token jest niedostepny dla skryptow strony. |
| Jedna polityka dostepu (`auth/policy.py`) | Uprawnienia nie sa rozsiane po endpointach; kazde zapytanie do bazy dostaje zakres wlasciciela z polityki. |
| Wersje cennikow zamiast nadpisywania cen | Stary przebieg zawsze wskazuje ceny, z ktorymi go policzono. |
| Gosc w pamieci serwera | Pelna funkcjonalnosc bez zapisu w bazie; dane znikaja razem z sesja. |

## Konta, uprawnienia i baza danych

### Role

| Rola | Widzi | Zmienia |
| --- | --- | --- |
| Gosc | urzadzenia globalne + wlasne z sesji, 3 konfiguracje domyslne + wlasne z sesji, przebiegi i porownania z sesji | wlasne zasoby sesji; brak historii i panelu administratora (`403`) |
| Uzytkownik | urzadzenia globalne + wlasne, 3 konfiguracje domyslne + wlasne, pelna historia wlasnych przebiegow | tylko wlasne urzadzenia, konfiguracje i przebiegi |
| Administrator | wszystkie urzadzenia (takze prywatne), wszystkie przebiegi i porownania, konta | zatwierdza i odrzuca urzadzenia, publikuje wersje cennikow, usuwa konta (poza wlasnym) |

"Kontynuuj jako gosc" (`POST /api/auth/guest`) zaklada anonimowa sesje bez konta. Jej
urzadzenia, budynki, przebiegi (z szeregami czasowymi) i porownania zyja w magazynie
`GuestStore` w pamieci procesu i znikaja po wylogowaniu, 120 minutach bezczynnosci albo
restarcie serwera. Do bazy nie trafia zaden rekord goscia - pilnuje tego test
`test_full_guest_workflow_writes_nothing_to_the_database`. Eksport CSV/JSON dziala z pamieci
sesji, wiec gosc moze zachowac wyniki tylko na swoim komputerze.

### Uwierzytelnianie

- **Hasla**: Argon2id (parametry domyslne `argon2-cffi`, zgodne z RFC 9106) - odporny na
  ataki GPU dzieki kosztowi pamieciowemu. Przy logowaniu skrot jest przeliczany, gdy
  zmienia sie parametry (`needs_rehash`). Nieistniejacy login wykonuje te sama prace na
  skrocie zastepczym, wiec czas odpowiedzi nie zdradza, czy konto istnieje.
- **Sila hasla**: co najmniej 10 znakow z 3 grup (male i wielkie litery, cyfry, znaki
  specjalne), co najmniej 5 roznych znakow, bez loginu i spoza listy najczestszych hasel.
- **Sesja**: losowy token (256 bitow) w ciasteczku `sbs_session` z `HttpOnly`,
  `SameSite=Lax`, `Secure` po wlaczeniu `SBS_COOKIE_SECURE`. Serwer trzyma tylko skrot
  SHA-256 tokenu (tabela `user_sessions` z data wygasniecia, domyslnie 7 dni). Wybor
  zamiast JWT: frontend i API sa pod jednym adresem (proxy Vite / serwer statyczny), wiec
  ciasteczko dziala bez dodatkowej konfiguracji, a sesje da sie natychmiast uniewaznic -
  usuniecie konta kasuje kaskadowo jego sesje. JWT wymagalby listy uniewaznionych tokenow.
- **CSRF**: poza `SameSite=Lax` kazda sesja ma wlasny token (synchronizer token).
  Interfejs dostaje go z `/api/auth/me` i odsyla w naglowku `X-CSRF-Token` przy kazdym
  `POST`/`PUT`/`DELETE`; tokeny porownywane sa w stalym czasie. Zadania zakladajace sesje
  (logowanie, rejestracja, gosc) wymagaja obecnosci naglowka - obca strona nie ustawi go
  bez zgody CORS, wiec nie podmieni sesji ofiary.
- **Limity prob**: 5 nieudanych logowan na login i 20 na adres IP w 15 minut (odpowiedz
  `429` z `Retry-After`); 20 nowych kont lub sesji goscia na adres IP na godzine.
- **WebSocket**: telemetria wymaga sesji z ciasteczka (`4401`), cudzy przebieg zamyka
  polaczenie jak nieistniejacy (`4404`); opcjonalna lista dozwolonych `Origin` (`4403`).

### Autoryzacja

Wszystkie routery poza `/api/auth` sa dolaczane z zaleznoscia `get_principal`
(`app/api/__init__.py`), wiec nowy endpoint nie moze pominac uwierzytelnienia; router
`/api/admin` ma dodatkowo `require_admin`. O dostepie do zasobu decyduje wylacznie
`auth/policy.py`, a repozytoria dostaja z niej zakres wlasciciela i dokladaja go do
kazdego zapytania (`WHERE owner_id = ...`).

Spojna zasada kodow odpowiedzi:

- **404** - zasob niewidoczny dla wywolujacego: cudzy albo nieistniejacy, z tym samym
  komunikatem. Zgadniety identyfikator cudzego przebiegu, porownania, urzadzenia czy
  budynku niczego nie zdradza (`tests/test_access.py`).
- **403** - zasob widoczny, ale tylko do odczytu (urzadzenie globalne, konfiguracja
  domyslna) albo funkcja wymagajaca innej roli (historia dla goscia, panel administratora).
- **401** - brak sesji; **429** - przekroczony limit prob.

### Cykl zycia urzadzenia

| Przejscie | Kto | Skutek |
| --- | --- | --- |
| (nowe) -> `private` | uzytkownik | widzi je tylko autor |
| (nowe) -> `approved` | administrator | od razu globalne |
| `private`, `rejected` -> `pending` | autor (zglos) | trafia na liste do zatwierdzenia |
| `pending` -> `private` | autor (wycofaj) | zgloszenie anulowane |
| `pending` -> `approved` | administrator (approve) | globalne, bez wlasciciela |
| `pending` -> `rejected` | administrator (reject) | z uzasadnieniem dla autora |
| `approved` -> `private` | administrator (revoke) | wraca do prywatnych autora |

- Urzadzenie uzytkownika powstaje jako `private` (widzi je tylko autor). Autor moze je
  zglosic (`pending`) i wycofac zgloszenie. Edycja zgloszonego urzadzenia cofa je do
  `private` - administrator zatwierdza zawsze te parametry, ktore ogladal.
- `approve`: `pending -> approved`, urzadzenie traci wlasciciela (`owner_id = NULL`) i jest
  globalne; autor zostaje zapisany w `author_id`. Urzadzenie administratora jest
  `approved` od razu.
- `reject`: `pending -> rejected` z uzasadnieniem widocznym dla autora, ktory moze
  poprawic urzadzenie i zglosic je ponownie.
- `revoke`: `approved -> private` u autora. Odrzucane (`409`), gdy urzadzenie jest uzywane
  w konfiguracjach innych uzytkownikow (ich budynki przestalyby sie skladac) albo nie ma
  autora (urzadzenie systemowe z seeda).
- Ograniczenie `CHECK` w bazie wiaze status z wlascicielem: `approved` wtedy i tylko
  wtedy, gdy `owner_id IS NULL`.

### Wersjonowanie cennikow

Taryfa (`tariffs`) ma ciag niezmiennych wersji (`tariff_versions`: numer, data
obowiazywania, pelna definicja w formacie pliku `data/tariffs/*.json`, autor, opis
zmiany). Administrator publikuje nowa wersje (`POST /api/admin/tariffs/{id}/versions`);
starszych nie da sie zmienic ani usunac. Nowe symulacje licza wedlug najnowszej wersji,
a kazdy przebieg i porownanie zapisuje klucz obcy `tariff_version_id` - stary wynik
zawsze wskazuje ceny, z ktorymi go policzono, a `GET /api/simulations/{id}/inputs` zwraca
te definicje razem z migawka konfiguracji, wiec przebieg mozna odtworzyc. Seed zasiewa
wersje 1 z plikow i nie nadpisuje pozniejszych zmian.

### Usuwanie konta

Administrator usuwa konto (`DELETE /api/admin/users/{id}`); wlasnego usunac nie moze
(`403`). Skutki wynikaja z kluczy obcych:

| Dane | Zachowanie |
| --- | --- |
| sesje, prywatne / oczekujace / odrzucone urzadzenia, konfiguracje z powiazaniami, przebiegi z szeregami czasowymi, porownania | `ON DELETE CASCADE` - usuwane |
| urzadzenia zatwierdzone jako globalne | zostaja (nie maja wlasciciela); `author_id` -> `NULL` (`SET NULL`) |
| wersje cennikow opublikowane przez administratora, decyzje o urzadzeniach | zostaja; `created_by_id`, `reviewed_by_id` -> `NULL` |

Trwajace przebiegi na zywo usuwanego konta sa zatrzymywane, a odpowiedz podaje, ile
rekordow usunieto i ile urzadzen globalnych zostalo.

### Silnik i schemat bazy

**SQLite** z wlaczonymi kluczami obcymi (`PRAGMA foreign_keys=ON`, `busy_timeout`). Aplikacja
jest jednym procesem serwera z umiarkowanym ruchem zapisow (przebieg zapisuje sie raz,
po zakonczeniu), wiec SQLite nie wymaga osobnej uslugi, dziala w Codespaces i offline, a
baza to jeden plik latwy do archiwizacji razem z wynikami pracy. Modele SQLAlchemy nie
uzywaja niczego specyficznego dla SQLite (JSON, `LargeBinary`, `CHECK`, nazwane
ograniczenia), wiec przejscie na serwer PostgreSQL to zmiana `SBS_DATABASE_URL` na adres
serwera (`postgresql://...` od dostawcy dostaje automatycznie sterownik psycopg 3). Dane z
istniejacego pliku przenosi `scripts/copy_database.py`: tworzy schemat migracjami, kopiuje
tabele w kolejnosci kluczy obcych w jednej transakcji, sprawdza liczbe wierszy i ustawia
liczniki identyfikatorow. Sesje logowania nie sa przenoszone.

| Tabela | Zawartosc | Klucze, indeksy, ograniczenia |
| --- | --- | --- |
| `users` | login, skrot hasla, rola (`user`/`admin`), data utworzenia | `UNIQUE(login)`, `CHECK(role)` |
| `user_sessions` | skrot tokenu, token CSRF, daty utworzenia, aktywnosci i wygasniecia | FK `user_id` CASCADE, indeksy `user_id`, `expires_at` |
| `devices` | kategoria, nazwa, parametry symulatora (JSON z polami certyfikatu), wlasciciel, autor, status, uwaga i autor decyzji, znaczniki czasu | `UNIQUE(slug)`, FK `owner_id` CASCADE, `author_id`/`reviewed_by_id` SET NULL, indeksy `owner_id`, `author_id`, `status`, `category`, `CHECK` statusu i wlasciciela |
| `configurations` | 3 domyslne (`is_default`, bez wlasciciela) i konfiguracje uzytkownikow, opis budynku (JSON) | `UNIQUE(slug)`, FK `owner_id` CASCADE, indeks `owner_id`, `CHECK(NOT is_default OR owner_id IS NULL)` |
| `configuration_devices` | relacja konfiguracja <-> urzadzenie (jedno urzadzenie na kategorie) | PK (`configuration_id`, `category`), FK konfiguracji CASCADE, FK urzadzenia bez kaskady - nie mozna usunac uzywanego urzadzenia |
| `tariffs`, `tariff_versions` | taryfa i niezmienne wersje cennika | `UNIQUE(tariff_id, version)`, indeks `tariff_id` |
| `runs` | wlasciciel, konfiguracja i jej migawka, taryfa i wersja cennika, parametry wejsciowe, wskazniki do sortowania, pelny raport (JSON), czas obliczen, data uruchomienia | FK `owner_id` CASCADE, `configuration_id` SET NULL, `tariff_version_id`; indeksy `owner_id`, `created_at`, `scenario_id`, `tariff_id`, `strategy` |
| `run_timeseries` | szereg czasowy przebiegu: kodowanie, liczba probek, dane binarne | PK = FK `run_id` CASCADE |
| `comparisons` | wlasciciel, oba przebiegi, wersja cennika, oszczednosci, pelny raport | FK przebiegow i wlasciciela CASCADE, indeksy `owner_id`, `created_at` |

**Migawka konfiguracji**: przebieg zapisuje pelny opis budynku z chwili uruchomienia
(`configuration_snapshot`) - pozniejsza edycja albo usuniecie budynku nie zmienia
historii; `configuration_id` sluzy tylko do nawigacji i po usunieciu budynku staje sie
`NULL`.

**Szeregi czasowe**: jeden wiersz `run_timeseries` na przebieg z cala lista probek jako
JSON skompresowany gzipem (`LargeBinary`). Szereg jest zawsze czytany i zapisywany w
calosci (wykres, eksport), nigdy filtrowany po wartosciach w SQL. Osobna tabela probek
oznaczalaby ok. 670 wierszy na tydzien przebiegu (krok zapisu 15 min) i ponad 35 tys. na
rok, z narzutem indeksu na kazdy wiersz; kolumna JSON w wierszu `runs` spowalnialaby
listowanie historii. Skompresowany blob w osobnej tabeli zajmuje kilkanascie razy mniej
miejsca, nie obciaza zapytan o historie i jest kasowany kaskadowo z przebiegiem.

### Dane poczatkowe i migracja

- `python scripts/seed.py` (oraz start serwera przy `SBS_AUTO_MIGRATE=true`) podnosi
  schemat migracjami i idempotentnie zasiewa: taryfy (wersja 1 z `data/tariffs/*.json`),
  urzadzenia globalne z `data/catalog/devices.yaml`, 3 konfiguracje domyslne z
  `data/buildings/*.yaml` oraz pierwsze konto administratora ze zmiennych
  `SBS_ADMIN_LOGIN` i `SBS_ADMIN_PASSWORD` (haslo musi spelniac zasady sily; brak
  zmiennych - konto nie powstaje). Dane logowania nie sa zapisane w kodzie.
- `python scripts/migrate_legacy.py --owner <login>` jednorazowo importuje dane ze starej
  bazy `data/simulations.db` (sprzed kont): urzadzenia i budynki uzytkownika, przebiegi z
  szeregami czasowymi i porownania trafiaja do wskazanego konta. Import jest idempotentny -
  rekordy o istniejacych identyfikatorach sa pomijane.
