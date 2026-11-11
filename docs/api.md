# API

Wszystkie endpointy REST maja prefiks `/api`. Interaktywna dokumentacja OpenAPI jest
dostepna pod `/docs`, a schemat pod `/openapi.json`. Sprawdzenie stanu aplikacji:
`GET /health`.

## Sesja i uprawnienia

Wszystkie endpointy poza `/api/auth/*` wymagaja sesji - konta albo goscia (bez sesji
`401`). Sesja to ciasteczko `sbs_session` (`HttpOnly`, `SameSite=Lax`) ustawiane przez
logowanie, rejestracje albo `POST /api/auth/guest`. Kazde zadanie `POST`, `PUT` i `DELETE`
musi miec naglowek `X-CSRF-Token` z wartoscia `csrf_token` z odpowiedzi `/api/auth/me`
(inaczej `403`). Zadania zakladajace sesje wymagaja samej obecnosci naglowka.

Kody bledow dostepu sa spojne w calym API:

| Kod | Znaczenie |
| --- | --- |
| `401` | brak lub wygasla sesja, bledny login lub haslo |
| `403` | zasob tylko do odczytu (urzadzenie globalne, konfiguracja domyslna), funkcja innej roli (historia dla goscia, `/api/admin` dla nie-administratora), brak tokenu CSRF |
| `404` | zasob nie istnieje **albo nalezy do kogos innego** - ten sam komunikat, wiec zgadywanie identyfikatorow niczego nie zdradza |
| `429` | przekroczony limit prob logowania lub zakladania kont (naglowek `Retry-After`) |

## Konta

| Metoda i sciezka | Opis |
| --- | --- |
| `POST /api/auth/register` | `{"login", "password"}` - zaklada konto uzytkownika i loguje (`201`, `MeResponse`). Niespelnione zasady loginu lub hasla - `422` z lista problemow; zajety login - `409`. |
| `POST /api/auth/login` | Logowanie (`MeResponse`); bledne dane - `401`, zbyt wiele prob - `429`. |
| `POST /api/auth/guest` | Anonimowa sesja goscia (`201`); dane goscia zyja tylko w pamieci serwera. |
| `POST /api/auth/logout` | Uniewaznia sesje (`204`); dane goscia przepadaja. |
| `GET /api/auth/me` | Biezaca sesja: `role` (`guest`, `user`, `admin`), `login`, `user_id`, `csrf_token`. |

Login: 3-32 znaki (male litery, cyfry, `.`, `_`, `-`). Haslo: co najmniej 10 znakow z 3
grup (male i wielkie litery, cyfry, znaki specjalne), co najmniej 5 roznych znakow, bez
loginu, spoza listy najczestszych hasel.

## Katalog: scenariusze, taryfy, strategie

| Metoda i sciezka | Odpowiedz |
| --- | --- |
| `GET /api/scenarios` | Lista `ScenarioSummary`: powierzchnia, liczba domownikow, moc umowna, pasmo komfortu, liczba urzadzen, obecnosc pompy ciepla, PV i magazynu oraz flaga `custom` (budynek utworzony w kreatorze). Obejmuje 3 konfiguracje domyslne i wlasne budynki wywolujacego. |
| `GET /api/scenarios/{scenario_id}` | Pelna konfiguracja scenariusza (`ScenarioConfig`) z parametrami budynku i wszystkich urzadzen. |
| `GET /api/tariffs` | Lista `TariffSummary` - `enea_g13active`, `energa_g12r`, `pge_g12w`, `tauron_g13s` (domyslna): nazwa, waluta, emisyjnosc, cena odsprzedazy, suma oplat stalych oraz `zone_labels` - strefy wystepujace w taryfie z nazwami sprzedawcy. |
| `GET /api/tariffs/{tariff_id}` | Pelna definicja taryfy (`TariffDefinition`) w formacie pliku `data/tariffs/*.json`: oplaty stale (`fixed_fees`), strefy z nazwami (`zones`), cenniki ze stawka energii i dystrybucji kazdej strefy (`price_sets`) oraz harmonogram regul miesiecy, dni i godzin stref (`schedule`). |
| `GET /api/tariffs/{tariff_id}/versions` | Historia cennika (`TariffVersionSummary`: `version`, `valid_from`, `note`, `created_at`, `created_by`), od najnowszej. |
| `GET /api/tariffs/{tariff_id}/versions/{version}` | Definicja taryfy w podanej wersji - ceny, z ktorymi liczono starsze przebiegi. |
| `GET /api/tariffs/{tariff_id}/curve?day=RRRR-MM-DD` | Dobowa krzywa cen z podzialem na strefy (`zone`, `zone_label` w nazewnictwie taryfy) plus wartosc minimalna, maksymalna i srednia. Domyslnie dzien biezacy. |
| `GET /api/strategies` | Lista `StrategyView`: `baseline` (bez optymalizacji) i `optimized` (planer regulowy). |

## Katalog urzadzen

| Metoda i sciezka | Opis |
| --- | --- |
| `GET /api/catalog/categories` | Opis kategorii (`CategoryDescription`): nazwa, dokument zrodlowy i pola formularza - klucz, etykieta, jednostka, zrodlo, rodzaj (`number`, `integer`, `choice`), wymagalnosc, wartosc domyslna, zakres (z informacja, czy granica jest otwarta) i opcje wyboru. |
| `GET /api/catalog/devices` | Urzadzenia globalne i wlasne (`CatalogDeviceView`) w kolejnosci kategorii: `id`, `category`, `name`, `eprel`, `source`, `built_in` (globalne), `values` (pola certyfikatu), `status` (`private`, `pending`, `approved`, `rejected`), `editable`, `review_note`, `updated_at`; administratorowi takze `owner_login` i `author_login`. |
| `POST /api/catalog/devices` | Dodaje urzadzenie (`CatalogDeviceCreate`: `category`, `name`, opcjonalnie `id` - tylko administrator, `eprel`, `source`, `values`). Urzadzenie uzytkownika jest prywatne, administratora - od razu globalne, goscia - tylko w sesji. Odpowiedz `201`; `422` dla wartosci spoza zakresow kategorii, `409` dla zajetego identyfikatora. |
| `PUT /api/catalog/devices/{device_id}` | Zmienia parametry wlasnego urzadzenia (`name`, `eprel`, `source`, `values`); zgloszone urzadzenie wraca do `private`. Globalne zmienia tylko administrator (`403`). |
| `POST /api/catalog/devices/{device_id}/submit` | Zglasza wlasne urzadzenie do zatwierdzenia (`private`/`rejected` -> `pending`); gosc - `403`. |
| `POST /api/catalog/devices/{device_id}/withdraw` | Wycofuje zgloszenie (`pending` -> `private`). |
| `DELETE /api/catalog/devices/{device_id}` | Usuwa wlasne urzadzenie (`204`). Globalnego nie mozna usunac (`403`), a uzywanego w budynku - dopoki budynek istnieje (`409`). |

## Budynki

Budynek (`BuildingSpec`) to `id`, `name`, `description`, `kind` (`house` albo `apartment`),
`floor_area_m2`, `insulation` (`old`, `medium`, `new`), `residents`, `grid_limit_kw`
(`null` - domyslna dla typu), `devices` (kategoria -> id urzadzenia z katalogu) oraz
`settings`: liczba cykli pralki, zmywarki i robota w tygodniu, liczba zrodel swiatla, liczba
modulow PV z nachyleniem i azymutem oraz dzienny przebieg samochodu. Pola `settings` bez
wartosci przyjmuja wartosc domyslna dla typu budynku i liczby domownikow.

| Metoda i sciezka | Opis |
| --- | --- |
| `GET /api/buildings` | Lista `BuildingView` (`spec`, `custom`) - 3 konfiguracje domyslne i wlasne budynki. |
| `POST /api/buildings/preview` | Sklada budynek bez zapisu i zwraca `BuildingPreview`: `summary` (`ScenarioSummary`) i `parameters` - wyliczone parametry modelu (grupa, nazwa, wartosc, jednostka). |
| `POST /api/buildings` | Zapisuje budynek (`id` opcjonalne - powstaje z nazwy) i zwraca `ScenarioSummary` z `custom = true`; budynek jest od razu dostepny w `/api/scenarios`, przebiegach i porownaniach. Odpowiedz `201`. |
| `PUT /api/buildings/{building_id}` | Zmienia wlasny budynek (tresc jak w `POST`); konfiguracji domyslnej nie mozna zmienic (`403`). Zapisane przebiegi maja migawke konfiguracji, wiec edycja nie zmienia historii. |
| `DELETE /api/buildings/{building_id}` | Usuwa wlasny budynek (`204`); domyslnego nie mozna usunac (`403`). |

Budynek, ktorego nie da sie zlozyc - brak pompy ciepla w domu, kategoria niedozwolona dla
mieszkania, magazyn bez PV, wallbox bez samochodu, suszarka bez pralki, nieznane urzadzenie
albo urzadzenie z innej kategorii - konczy sie odpowiedzia `400` z opisem przyczyny.
Zajety identyfikator to `409`, a niepoprawne pola - `422`.

## Przebiegi

### `POST /api/simulations`

Uruchamia pojedynczy przebieg. Zadanie (`SimulationRequest`):

| Pole | Domyslnie | Znaczenie |
| --- | --- | --- |
| `scenario_id` | `"default"` | identyfikator scenariusza |
| `tariff_id` | `"tauron_g13s"` | taryfa rozliczenia; nieznana taryfa - `404` |
| `strategy` | `"optimized"` | `baseline` albo `optimized` |
| `start` | ostatnie zamkniete okno | poczatek okresu (`null` - wyliczany) |
| `days` | `7.0` | dlugosc okresu (0 < dni <= 366) |
| `seed` | `0` | ziarno generatora losowego |
| `mode` | `"batch"` | `batch` albo `live` |
| `step_minutes` | `1` | krok symulacji |
| `speed_minutes_per_second` | `60.0` | tempo przebiegu na zywo |
| `horizon_hours` | `36` | horyzont planowania przekazywany strategii |
| `timeseries_resolution_minutes` | `15` | co ile minut zapisywana jest probka |
| `label` | `""` | opis widoczny w historii |
| `allow_network` | `null` | `false` wymusza generator pogody syntetycznej |
| `comfort_min_c`, `comfort_max_c` | `null` | pasmo komfortu przebiegu w C zamiast pasma budynku; obie granice razem, zakres 16-28 C, szerokosc co najmniej 2 K (inaczej `422`) |

Odpowiedz `201` (`SimulationResponse`) zawiera `run_id`, tryb i status. W trybie wsadowym
dolaczony jest pelny `report`; w trybie na zywo - `websocket_url` kanalu telemetrii.
Raport (`RunReport`) i stan przebiegu na zywo podaja pasmo komfortu, w ktorym liczono
przebieg (`comfort_min_c`, `comfort_max_c`).

### Pozostale endpointy przebiegow

| Metoda i sciezka | Opis |
| --- | --- |
| `GET /api/simulations?limit=` | Historia wlasnych przebiegow (`RunSummary` z `tariff_version` i `duration_ms`), od najnowszego; `limit` od 1 do 500 (domyslnie 50). Gosc - `403`. |
| `GET /api/simulations/live` | Wlasne przebiegi trwajace w tej chwili (administrator - wszystkie). |
| `GET /api/simulations/{run_id}` | Pelny raport przebiegu (`RunReport`). |
| `GET /api/simulations/{run_id}/inputs` | Dane wejsciowe zapisanego przebiegu: migawka konfiguracji, parametry, taryfa, numer i pelna definicja wersji cennika. |
| `GET /api/simulations/{run_id}/status` | Stan przebiegu na zywo: postep, biezaca chwila, ostatnia probka. |
| `GET /api/simulations/{run_id}/timeseries` | Szereg czasowy jako lista `TickSample`. |
| `GET /api/simulations/{run_id}/export?format=csv\|json` | Ten sam szereg jako plik CSV (domyslnie) albo JSON - dziala takze dla goscia (z pamieci sesji). |
| `POST /api/simulations/{run_id}/stop` | Zatrzymuje przebieg na zywo po biezacym kroku. |
| `POST /api/simulations/{run_id}/speed` | Zmienia tempo (`minutes_per_second`, do 3600). |
| `POST /api/simulations/{run_id}/commands` | Reczne polecenie do urzadzenia: `device_id`, `action`, `payload`. |
| `DELETE /api/simulations/{run_id}` | Usuwa przebieg z historii. |

## Porownania

| Metoda i sciezka | Opis |
| --- | --- |
| `POST /api/comparisons` | Przelicza pare przebiegow na wspolnych danych wejsciowych i zwraca `ComparisonReport`. Pola zadania jak w `SimulationRequest` (w tym `tariff_id` i pasmo komfortu, wspolne dla obu przebiegow), z `baseline_strategy` i `optimized_strategy` w miejsce `strategy`. |
| `GET /api/comparisons?limit=` | Lista wlasnych porownan (`ComparisonSummary`) z oszczednoscia, flaga `comparable` i wersja cennika; `limit` od 1 do 500 (domyslnie 50). Gosc - `403`. |
| `GET /api/comparisons/{comparison_id}` | Pelne porownanie: oba raporty, oszczednosci, uwagi interpretacyjne. |
| `GET /api/comparisons/{comparison_id}/export?format=csv\|json` | Zestawienie wskaznikow jako CSV (domyslnie) albo pelny raport JSON - takze dla goscia. |

## Administracja

Wszystkie endpointy `/api/admin` wymagaja roli administratora (pozostali - `403`).

| Metoda i sciezka | Opis |
| --- | --- |
| `GET /api/admin/devices?status=` | Wszystkie urzadzenia, takze prywatne, z wlascicielem i autorem; `status=pending` - lista do zatwierdzenia. |
| `POST /api/admin/devices/{device_id}/approve` | `pending` -> `approved`: urzadzenie staje sie globalne. |
| `POST /api/admin/devices/{device_id}/reject` | `pending` -> `rejected`; tresc `{"note": "..."}` - uzasadnienie dla autora. |
| `POST /api/admin/devices/{device_id}/revoke` | `approved` -> `private` u autora; `409`, gdy urzadzenie jest w budynkach innych uzytkownikow, `403` dla urzadzenia bez autora. |
| `POST /api/admin/tariffs/{tariff_id}/versions` | Nowa wersja cennika: `{"definition": TariffDefinition, "note": "..."}` (`201`). Definicja bez zmian albo z innym `id` - `422`. |
| `GET /api/admin/users` | Konta z liczba urzadzen, konfiguracji, przebiegow i porownan. |
| `DELETE /api/admin/users/{user_id}` | Usuwa konto razem z prywatnymi zasobami i przebiegami; urzadzenia globalne autora zostaja. Odpowiedz `UserDeletionSummary`. Wlasne konto - `403`. |
| `GET /api/admin/runs?limit=` | Przebiegi wszystkich uzytkownikow z `owner_login` (systemowe - `null`). |
| `GET /api/admin/comparisons?limit=` | Porownania wszystkich uzytkownikow. |

Odpowiedz `ComparisonReport` zawiera `baseline`, `optimized`, `savings` (oszczednosc w PLN
i procentach, obnizenie ceny sredniej, roznica mocy szczytowej i emisji, ekstrapolacja
miesieczna i roczna), flage `comparable` oraz `notes` - uwagi, bez ktorych liczba
oszczednosci moze byc zinterpretowana blednie (np. rozna liczba cykli zakonczonych w
horyzoncie).

## Telemetria WebSocket

`ws://host/ws/simulations/{run_id}` - kanal przebiegu na zywo. Polaczenie uzywa ciasteczka
sesji: brak sesji zamyka je kodem **4401**, nieznany albo cudzy przebieg - **4404**, a
zrodlo spoza `SBS_WS_ALLOWED_ORIGINS` (gdy lista jest ustawiona) - **4403**.

### Ramki od serwera

| Typ | Zawartosc |
| --- | --- |
| `hello` | wysylana raz po podlaczeniu: status, postep, okno czasu, scenariusz, taryfa, strategia i migawki wszystkich urzadzen |
| `tick` | probka kroku (moc, ceny, strefa, koszt narastajaco, temperatury, obecnosc) wraz ze stanem urzadzen; wysylana co `broadcast_every_ticks` krokow |
| `ack` | potwierdzenie polecenia klienta wraz z nazwa akcji |
| `pong` | odpowiedz na `ping` |
| `error` | komunikat bledu, np. nieznany typ wiadomosci |

### Ramki od klienta

| Ramka | Dzialanie |
| --- | --- |
| `{"type": "ping"}` | utrzymanie polaczenia |
| `{"type": "command", "device_id": ..., "action": ..., "payload": {...}}` | reczne polecenie do urzadzenia |
| `{"type": "speed", "minutes_per_second": 360}` | zmiana tempa |
| `{"type": "stop"}` | zatrzymanie przebiegu |

Interfejs korzysta z telemetrii jako zrodla podstawowego, a odpytywanie `GET .../status`
sluzy jako sciezka zapasowa, gdy WebSocket jest niedostepny.

## Akcje urzadzen

Wartosci pola `action` w poleceniach recznych i w komendach wydawanych przez strategie:

| Akcja | Urzadzenia | Payload |
| --- | --- | --- |
| `start` | AGD, ladowarki | brak - uruchomienie natychmiastowe |
| `cancel` | AGD, ladowarki | brak - wycofanie planu |
| `schedule` | AGD | `{"start": data-godzina}` |
| `set_charge_windows` | ladowarki | `{"windows": [[poczatek, koniec], ...]}` |
| `set_setpoint` | pompa ciepla, zasobnik CWU, klimatyzacja | `{"setpoint_c": ...}` albo `{"cooling_setpoint_c": ...}` |
| `set_position` | rolety | `{"position": 0.0-1.0}` |
| `set_battery_mode` | magazyn energii | `{"mode": ..., "charge_windows": [...], "discharge_windows": [...], "target_soc_kwh": 5.0, "target_until": "..."}` (cel opcjonalny) |

## Konfiguracja srodowiska

Zmienne z prefiksem `SBS_` (plik `.env` w katalogu `backend/` jest wczytywany automatycznie):

| Zmienna | Domyslnie | Znaczenie |
| --- | --- | --- |
| `SBS_DATABASE_URL` | `sqlite:///backend/data/smart_building.db` | polaczenie z baza danych; serwer PostgreSQL: `postgresql://uzytkownik:haslo@host/baza?sslmode=require` |
| `SBS_AUTO_MIGRATE` | `true` | przy starcie migracje Alembic do najnowszej rewizji i zasianie danych domyslnych |
| `SBS_ADMIN_LOGIN`, `SBS_ADMIN_PASSWORD` | brak | pierwsze konto administratora tworzone przez seed (haslo musi spelniac zasady sily) |
| `SBS_COOKIE_SECURE` | `false` | flaga `Secure` ciasteczka sesji - wlaczyc za HTTPS |
| `SBS_SESSION_TTL_HOURS` | `168` | waznosc sesji konta |
| `SBS_GUEST_IDLE_MINUTES` | `120` | po tylu minutach bezczynnosci sesja goscia wygasa |
| `SBS_LOGIN_MAX_FAILURES`, `SBS_LOGIN_WINDOW_SECONDS` | `5`, `900` | limit nieudanych logowan na login (na adres IP - 4 razy wiekszy) |
| `SBS_SIGNUP_MAX_PER_WINDOW`, `SBS_SIGNUP_WINDOW_SECONDS` | `20`, `3600` | limit nowych kont i sesji goscia z jednego adresu IP |
| `SBS_WS_ALLOWED_ORIGINS` | pusta | opcjonalna lista dozwolonych zrodel polaczen WebSocket |
| `SBS_LEGACY_DATABASE_PATH` | `backend/data/simulations.db` | stara baza do jednorazowego importu (`scripts/migrate_legacy.py`) |
| `SBS_ALLOW_NETWORK` | `true` | `false` blokuje zapytania do Open-Meteo |
| `SBS_TIMEZONE`, `SBS_UTC_OFFSET_HOURS` | `Europe/Warsaw`, `1.0` | strefa czasowa |
| `SBS_TIMESERIES_RESOLUTION_MINUTES` | `15` | domyslna rozdzielczosc zapisu probek |
| `SBS_LIVE_BROADCAST_EVERY_TICKS` | `5` | co ile krokow wysylana jest ramka telemetrii |
| `SBS_CORS_ORIGINS` | porty 5173 i 4173 | dozwolone zrodla zapytan przegladarki |
