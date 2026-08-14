# API

Wszystkie endpointy REST maja prefiks `/api`. Interaktywna dokumentacja OpenAPI jest
dostepna pod `/docs`, a schemat pod `/openapi.json`. Sprawdzenie stanu aplikacji:
`GET /health`.

## Katalog: scenariusze, taryfy, strategie

| Metoda i sciezka | Odpowiedz |
| --- | --- |
| `GET /api/scenarios` | Lista `ScenarioSummary`: powierzchnia, liczba domownikow, moc umowna, pasmo komfortu, liczba urzadzen, obecnosc pompy ciepla, PV i magazynu. |
| `GET /api/scenarios/{scenario_id}` | Pelna konfiguracja scenariusza (`ScenarioConfig`) z parametrami budynku i wszystkich urzadzen. |
| `GET /api/tariffs` | Lista `TariffSummary`: nazwa, waluta, emisyjnosc, cena odsprzedazy, suma oplat stalych. |
| `GET /api/tariffs/{tariff_id}` | Pelna definicja taryfy: cztery zestawy 24 stawek godzinowych, harmonogram stref, stawki dystrybucyjne, oplaty stale. |
| `GET /api/tariffs/{tariff_id}/curve?day=RRRR-MM-DD` | Dobowa krzywa cen z podzialem na strefy plus wartosc minimalna, maksymalna i srednia. Domyslnie dzien biezacy. |
| `GET /api/strategies` | Lista `StrategyView` z flaga `available` - strategia MILP jest niedostepna, gdy w instalacji brakuje solvera. |

## Przebiegi

### `POST /api/simulations`

Uruchamia pojedynczy przebieg. Zadanie (`SimulationRequest`):

| Pole | Domyslnie | Znaczenie |
| --- | --- | --- |
| `scenario_id` | `"default"` | identyfikator scenariusza |
| `tariff_id` | `"tauron_g13s"` | identyfikator taryfy |
| `strategy` | `"optimized"` | `baseline`, `optimized` albo `optimized_milp` |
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

Odpowiedz `201` (`SimulationResponse`) zawiera `run_id`, tryb i status. W trybie wsadowym
dolaczony jest pelny `report`; w trybie na zywo - `websocket_url` kanalu telemetrii.

### Pozostale endpointy przebiegow

| Metoda i sciezka | Opis |
| --- | --- |
| `GET /api/simulations?limit=` | Historia przebiegow (`RunSummary`), od najnowszego; `limit` od 1 do 500 (domyslnie 50). |
| `GET /api/simulations/live` | Przebiegi trwajace w tej chwili. |
| `GET /api/simulations/{run_id}` | Pelny raport przebiegu (`RunReport`). |
| `GET /api/simulations/{run_id}/status` | Stan przebiegu na zywo: postep, biezaca chwila, ostatnia probka. |
| `GET /api/simulations/{run_id}/timeseries` | Szereg czasowy jako lista `TickSample`. |
| `GET /api/simulations/{run_id}/export` | Ten sam szereg w formacie CSV. |
| `POST /api/simulations/{run_id}/stop` | Zatrzymuje przebieg na zywo po biezacym kroku. |
| `POST /api/simulations/{run_id}/speed` | Zmienia tempo (`minutes_per_second`, do 3600). |
| `POST /api/simulations/{run_id}/commands` | Reczne polecenie do urzadzenia: `device_id`, `action`, `payload`. |
| `DELETE /api/simulations/{run_id}` | Usuwa przebieg z historii. |

## Porownania

| Metoda i sciezka | Opis |
| --- | --- |
| `POST /api/comparisons` | Przelicza pare przebiegow na wspolnych danych wejsciowych i zwraca `ComparisonReport`. Pola zadania jak w `SimulationRequest`, z `baseline_strategy` i `optimized_strategy` w miejsce `strategy`. |
| `GET /api/comparisons?limit=` | Lista zapisanych porownan (`ComparisonSummary`) z oszczednoscia i flaga `comparable`; `limit` od 1 do 500 (domyslnie 50). |
| `GET /api/comparisons/{comparison_id}` | Pelne porownanie: oba raporty, oszczednosci, uwagi interpretacyjne. |
| `GET /api/comparisons/{comparison_id}/export` | Zestawienie wskaznikow w formacie CSV. |

Odpowiedz `ComparisonReport` zawiera `baseline`, `optimized`, `savings` (oszczednosc w PLN
i procentach, obnizenie ceny sredniej, roznica mocy szczytowej i emisji, ekstrapolacja
miesieczna i roczna), flage `comparable` oraz `notes` - uwagi, bez ktorych liczba
oszczednosci moze byc zinterpretowana blednie (np. rozna liczba cykli zakonczonych w
horyzoncie).

## Telemetria WebSocket

`ws://host/ws/simulations/{run_id}` - kanal przebiegu na zywo. Nieznany przebieg konczy sie
zamknieciem z kodem **4404**.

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
| `set_battery_mode` | magazyn energii | `{"mode": ..., "charge_windows": [...], "discharge_windows": [...]}` |

## Konfiguracja srodowiska

Zmienne z prefiksem `SBS_` (plik `.env` w katalogu `backend/` jest wczytywany automatycznie):

| Zmienna | Domyslnie | Znaczenie |
| --- | --- | --- |
| `SBS_DATABASE_URL` | `sqlite:///backend/data/simulations.db` | polaczenie z baza historii |
| `SBS_ALLOW_NETWORK` | `true` | `false` blokuje zapytania do Open-Meteo |
| `SBS_LATITUDE`, `SBS_LONGITUDE` | Krakow | lokalizacja budynku dla modelu slonecznego i pogody |
| `SBS_TIMEZONE`, `SBS_UTC_OFFSET_HOURS` | `Europe/Warsaw`, `1.0` | strefa czasowa |
| `SBS_TIMESERIES_RESOLUTION_MINUTES` | `15` | domyslna rozdzielczosc zapisu probek |
| `SBS_LIVE_BROADCAST_EVERY_TICKS` | `5` | co ile krokow wysylana jest ramka telemetrii |
| `SBS_CORS_ORIGINS` | porty 5173 i 4173 | dozwolone zrodla zapytan przegladarki |
