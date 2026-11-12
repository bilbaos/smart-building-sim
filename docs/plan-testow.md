# Plan testow

Testy w tym projekcie nie sprawdzaja "czy kod sie wykonuje", ale **czy wynik symulacji
wolno interpretowac**. Blad w modelu fizycznym albo w planerze nie objawia sie wyjatkiem -
objawia sie liczba oszczednosci, ktora wyglada wiarygodnie i jest falszywa. Dlatego kazdy
poziom testow pilnuje innej wlasciwosci wyniku.

## Zestawienie

| Zakres | Plik | Liczba testow |
| --- | --- | --- |
| Taryfy: stawki z cennikow TAURON, PGE, Enea i Energa, strefy zimowe, letnie, weekendowe i miesieczne, sezony, typy dni, oplaty, wspolny format plikow i jego walidacja | `backend/tests/test_tariff.py` | 96 |
| Modele fizyczne: zasobnik CWU, pompa ciepla, model RC | `backend/tests/test_thermal_models.py` | 19 |
| Maszyny stanow urzadzen (w tym ogrzewanie miejskie) | `backend/tests/test_devices.py` | 65 |
| Pogoda: czas lokalny i DST, gorowanie Slonca, klient Open-Meteo, prognozy planera, klimat generatora | `backend/tests/test_weather.py` | 19 |
| Silnik, powtarzalnosc, uczciwosc porownania, dom z PV zima i latem, mieszkanie zima, warstwa serwisu, pasmo komfortu wybrane przed przebiegiem, optymalizacja w kazdej taryfie | `backend/tests/test_simulation.py` | 43 |
| Endpointy REST i protokol WebSocket | `backend/tests/test_api.py` | 39 |
| Planer regulowy: terminy urzadzen zaleznych, okna ladowania | `backend/tests/test_rule_based.py` | 2 |
| Plan magazynu energii: PV latem, arbitraz zima, straty, moc przylacza | `backend/tests/test_battery_plan.py` | 14 |
| Katalog i kreator: przeliczenia danych certyfikatow, opis kategorii, skladanie budynku, endpointy katalogu i budynkow | `backend/tests/test_catalog.py` | 47 |
| Konta i sesja: sila hasla, Argon2id, limit prob logowania, ciasteczko sesji, CSRF, sesja goscia bez zapisu do bazy | `backend/tests/test_auth.py` | 29 |
| Kontrola dostepu: izolacja danych uzytkownikow, zatwierdzanie urzadzen, wersje cennikow, usuwanie kont | `backend/tests/test_access.py` | 25 |
| Baza danych: migracje, klucze obce i ograniczenia, seed, import starej bazy, kodek szeregu czasowego, kopiowanie na inny serwer | `backend/tests/test_storage.py` | 17 |
| **Backend razem** | | **415** |
| Formatowanie wartosci w interfejsie | `frontend/tests/format.test.ts` | 10 |
| Formularz urzadzenia: wartosci poczatkowe, zakresy, przecinek dziesietny, zbudowanie zadania, edycja zapisanego | `frontend/tests/catalogForm.test.ts` | 10 |
| Menu i akcje wedlug roli, statusy urzadzen | `frontend/tests/access.test.ts` | 8 |
| Edytor cennika: wczytanie definicji, walidacja cen, lista zmian | `frontend/tests/tariffEditor.test.ts` | 4 |
| Sklep sesji: brak sesji, naglowek CSRF, porownania goscia, wygasniecie | `frontend/tests/authStore.test.ts` | 4 |
| Kreator budynku: urzadzenia wymagane i niedozwolone, zmiana typu, walidacja krokow | `frontend/tests/buildingWizard.test.ts` | 16 |
| Pasmo komfortu w konfiguratorze: walidacja granic, pola zadania | `frontend/tests/comfortBand.test.ts` | 6 |
| Nazwy stref w nomenklaturze taryfy | `frontend/tests/zones.test.ts` | 4 |
| Sklep stanu przebiegu na zywo | `frontend/tests/store.test.ts` | 5 |
| Kafelek urzadzenia | `frontend/tests/DeviceTile.test.tsx` | 6 |
| Sciezka uzytkownika end-to-end | `frontend/e2e/comparison.spec.ts` | 3 |
| Ekran logowania, sesja goscia, menu administratora end-to-end | `frontend/e2e/auth.spec.ts` | 3 |

## Uruchomienie

```bash
cd backend
python -m pytest                      # caly zestaw
python -m pytest tests/test_weather.py # jeden zakres
python -m pytest --cov=app            # z pomiarem pokrycia
python -m ruff check . && python -m mypy app scripts

cd ../frontend
npm test                              # Vitest
npm run test:e2e                      # Playwright (stubowane API)
npm run lint && npm run typecheck
```

Testy korzystaja z odizolowanego srodowiska: tymczasowej bazy SQLite tworzonej migracjami
Alembic i **wymuszonego trybu offline** pogody. Zestaw nie wymaga sieci i nie modyfikuje
danych roboczych. Klient testowy API jest zalogowanym uzytkownikiem z tokenem CSRF, a testy
dostepu tworza osobne konta uzytkownikow, sesje gosci i logowanie administratora ze
zmiennych srodowiskowych ustawionych na czas testow.

## Poziom 1: taryfa

Taryfa jest zewnetrzna regula rozliczenia - blad w jej odwzorowaniu przenosi sie na kazdy
wynik. Sprawdzane sa granice stref (godzina wejscia i wyjscia), przejscia sezonow, poprawna
klasyfikacja dni roboczych i wolnych wraz ze swietami, spojnosc ceny calkowitej ze suma
skladnikow oraz proporcjonalne naliczanie oplat stalych do dlugosci okresu. Stawki energii
i dystrybucji sa porownywane z cennikiem TAURON (08/2026) dla kazdej strefy w czterech
zestawach cenowych oraz z cennikami PGE, Enea i Energa. Harmonogram Enea G13active jest
sprawdzany godzina po godzinie w kazdym miesiacu wzgledem przedzialow z cennika, a w PGE
G12w - cala doba w strefie nocnej w soboty, niedziele i swieta. Test konwencji stref
pilnuje, by w kazdej taryfie strefa `day_peak` byla w dzien roboczy drozsza od pozostalych,
bo na tym opiera sie porownywalnosc udzialu tanich stref miedzy taryfami.

Wspolny format plikow taryf jest sprawdzany pod katem bledow, ktore najlatwiej popelnic przy
recznej zmianie cennika: luka albo nakladanie sie godzin stref, miesiac bez reguly albo z
dwiema regulami, odwolanie do nieistniejacego cennika, brak stawki strefy, niezgodnosc nazw
stref z harmonogramem i ujemna cena. Osobny test potwierdza, ze zmiana jednej stawki w
cenniku zmienia cene wylacznie w godzinach danej strefy, a definicja zwracana przez API
wczytuje sie z powrotem bez zmian - to podstawa przyszlej edycji cen z poziomu aplikacji.

## Poziom 1a: pogoda

Pogoda wyznacza zyski sloneczne, produkcje PV i zapotrzebowanie na cieplo, a jej
przesuniecie w czasie wzgledem stref taryfy falszuje wynik bez zadnego bledu wykonania.
Sprawdzane sa: przesuniecie czasu lokalnego zima i latem oraz przeskok przy zmianie czasu,
godzina gorowania Slonca we Wroclawiu, przeliczenie odpowiedzi Open-Meteo z UTC na czas
lokalny (na podstawionych odpowiedziach, bez sieci), wybor warstwy prognozy wedlug
wyprzedzenia, pamiec podreczna tylko dla okresow zamknietych, przejscie na generator
przy bledzie sieci i niekompletnych danych oraz zgodnosc generatora z klimatem Wroclawia
(srednia roczna temperatura i roczna suma promieniowania wzgledem PVGIS).

## Poziom 2: modele fizyczne

Zasobnik CWU jest tu przypadkiem najtrudniejszym, bo od jego zachowania zaleza metryki
komfortu:

- **przeplyw tlokowy** - pobor zabiera wode z warstwy najwyzszej i wypycha kolumne w gore,
- **penetracja wody zimnej** - dopiero wyczerpanie zapasu obniza temperature wyplywu,
- **bilans energii** - energia usunieta z zasobnika odpowiada energii wody pobranej,
- **niezaleznosc od dlugosci kroku** - ten sam pobor podzielony na wiele krotkich krokow daje
  ten sam wynik co jeden krok dlugi; bez tej wlasciwosci wynik zalezalby od parametru
  numerycznego, a nie od fizyki,
- **stabilnosc stratyfikacji** - po mieszaniu wypornym zadna warstwa nizsza nie jest
  cieplejsza od wyzszej.

Dla pompy ciepla sprawdzana jest monotonicznosc COP wzgledem temperatury zewnetrznej i
ograniczenia z obu stron, dla modelu RC - kierunek zmian temperatury, stala czasowa i
zachowanie przy skrajnych warunkach.

## Poziom 3: urzadzenia

Kazde urzadzenie jest sprawdzane w izolacji, na konfiguracji zdefiniowanej w tescie, a nie
na scenariuszu z pliku - inaczej zmiana parametrow budynku odniesienia zmienialaby wynik
testu jednostkowego. Weryfikowane sa te wlasciwosci, na ktorych opiera sie optymalizator:

| Urzadzenie | Sprawdzane wlasciwosci |
| --- | --- |
| AGD | nieprzerywalnosc cyklu, kolejka zgloszen, start w zaplanowanej minucie, zaleznosc od urzadzenia nadrzednego, zliczanie opoznien, energia cyklu, zyski bytowe |
| Ladowarka | oczekiwanie poza oknami, ladowanie awaryjne chroniace termin, zliczanie niedotrzymanych terminow, ograniczanie mocy z wycofaniem energii z SOC, kolejnosc ograniczania |
| Pompa ciepla | granica sezonu grzewczego, histereza zalaczenia, ograniczanie nastawy do pasma komfortu, moc cieplna i pobor mocy |
| Klimatyzacja | granica sezonu chlodniczego, praca w sezonie, respektowanie pasma adaptacyjnego |
| Ogrzewanie miejskie | utrzymanie nastawy bez poboru pradu, brak chlodzenia przy nadwyzce zyskow, granica sezonu grzewczego, ograniczenie mocy, wykluczenie pompy ciepla w tym samym budynku |
| Zasobnik CWU | grzanie po przekroczeniu histerezy, praca z pompa ciepla i z grzalka, zliczanie minut poboru i minut bez cieplej wody |
| Rolety, oswietlenie, obciazenie bytowe, PV, magazyn | modulacja zyskow slonecznych, reakcja na swiatlo dzienne, tryby magazynu, ladowanie z sieci do zadanego stanu, wstrzymanie rozladowania, przyjmowanie nadwyzki PV |

**Plan magazynu** (`test_battery_plan.py`) jest sprawdzany na recznie zbudowanych dobach z
cenami G13s. Latem z nadwyzka PV plan nie laduje magazynu z sieci i pokrywa noc, bo w
poludnie i tak sie naladuje. Zima laduje w nocy pod szczyt poranny. Przy roznicy cen
mniejszej niz straty przemiany nie robi arbitrazu. Wstrzymuje energie na drozsze godziny i
nie przekracza mocy przylacza. W zadnym przypadku nie jest drozszy od zwyklej autokonsumpcji.

## Poziom 4: silnik i uczciwosc porownania

Ten poziom pilnuje wlasciwosci, ktorych nie widac w zadnym module osobno.

**Powtarzalnosc.** Dwa uruchomienia z tym samym ziarnem daja identyczne liczniki i
identyczny szereg czasowy; rozne ziarno zmienia zachowanie domownikow; `reset()` runnera
kasuje caly stan poprzedniego przebiegu.

**Niezmienniki przebiegu.** Bilans energii zgadza sie z licznikiem, suma energii przypisanej
strefom rowna sie energii pobranej, koszt narastajacy nie maleje, cena srednia wazona miesci
sie miedzy najnizsza i najwyzsza cena wystepujaca w przebiegu, moc szczytowa nie przekracza
mocy umownej, temperatura wewnetrzna pozostaje fizyczna, kazde zgloszenie dotarlo do
urzadzenia.

**Uczciwosc porownania.** Oba przebiegi dostaja te sama liczbe zgloszen; optymalizacja
obniza koszt i cene srednia oraz zwieksza udzial energii pobranej w strefach tanich; oba
przebiegi zachowuja komfort; **oszczednosc nie pochodzi z niewykonanej pracy** - liczba
cykli zakonczonych i trwajacych na koniec horyzontu jest nie mniejsza niz w scenariuszu
bazowym, a energia niedostarczona do ladowania wynosi zero. Dla domu z PV i magazynem
osobny test sprawdza zime i lato: przebieg z optymalizacja jest tanszy, a procent
oszczednosci ma ten sam znak co kwota - takze wtedy, gdy rachunek bazowy jest ujemny.

**Pasmo komfortu wybrane przed przebiegiem.** Pasmo budynku nie zmienia budynku; dla
kazdego budynku i kilku pasm (waskie, szerokie, cieple, chlodne) nastawy grzania,
chlodzenia i temperatura poczatkowa trafiaja do nowego pasma z zachowaniem kolejnosci;
cieplejsze pasmo daje wyzsza srednia temperature wewnetrzna; porownanie stosuje pasmo w
obu przebiegach i zapisuje je w raportach; pasmo z jedna granica, za waskie albo spoza
zakresu 16-28 C jest odrzucane.

## Poziom 5: API i telemetria

Warstwa HTTP jest sprawdzana klientem testowym FastAPI: listy i szczegoly scenariuszy,
taryf i strategii, dobowa krzywa cen, uruchomienie przebiegu wsadowego wraz z pobraniem
raportu, szeregu czasowego i eksportu CSV, kolejnosc historii (od najnowszego), usuwanie
przebiegu, utworzenie porownania z zapisem obu przebiegow oraz obsluga bledow (404 dla
nieznanych identyfikatorow, 422 dla niepoprawnych parametrow).

Protokol WebSocket jest sprawdzany na dzialajacym przebiegu na zywo: ramka `hello` z
migawkami urzadzen, ramki `tick`, odpowiedz na `ping`, potwierdzenie polecenia recznego i
zmiany tempa, komunikat bledu dla nieznanego typu wiadomosci oraz zamkniecie kodem 4404 dla
nieistniejacego przebiegu. Sprawdzane jest rowniez, ze ten sam wniosek uruchomiony wsadowo i
na zywo opisuje identyczne okno czasu.

## Poziom 5a: katalog i kreator budynku

Budynek skladany z katalogu musi dawac te same wejscia silnika co dane, z ktorych
pochodzi - inaczej zmiana zrodla konfiguracji zmienilaby wynik porownania. Sprawdzane sa:

- **przeliczenia danych certyfikatow** - energia cyklu z etykiety (na 100 cykli), `eta`
  dopasowane do COP z karty T-CAP (0,436 +/- 0,003), straty zasobnika `S / 45 K`, stala moc
  lodowki, energia sesji ladowania z przebiegu i zuzycia (10,2 kWh), moc minimalna wallboxa
  (4,14 kW), czas ladowania robota proporcjonalny do czasu sprzatania,
- **opis kategorii** - kazde pole modelu ma etykiete, jednostke, zrodlo i zakres w opisie
  dla formularza, a opis zgadza sie z polami modelu,
- **odtworzenie budynkow referencyjnych** - standard sredni daje dokladnie UA, wentylacje,
  pojemnosc i okna poprzednich scenariuszy; standard stary ma wieksze straty niz sredni, a
  nowy mniejsze; liczba domownikow zmienia ciepla wode, obciazenie bytowe i liczbe cykli,
- **reguly skladania** - brak urzadzenia wymaganego, kategoria niedozwolona dla typu,
  zasobnik o niewlasciwym rodzaju grzania, magazyn bez PV, PV bez liczby modulow, wallbox
  bez samochodu, suszarka bez pralki i nieznane urzadzenie koncza sie bledem z opisem,
- **API** - dodanie i usuniecie urzadzenia, ochrona urzadzen wbudowanych (403) i uzywanych
  przez budynek (409), konflikt identyfikatora (409), niepoprawne wartosci (422), podglad
  budynku, budynek uzytkownika rowny wbudowanemu o tych samych danych oraz usuwanie budynku.

## Poziom 5b: konta, dostep i baza danych

Blad w autoryzacji nie psuje wyniku symulacji, ale ujawnia cudze dane - dlatego kazda
regula dostepu ma test na prawdziwym API, a nie tylko na funkcji polityki.

- **hasla i logowanie** - odrzucenie slabych hasel z opisem problemu, skrot Argon2id z sola
  (ten sam ciag daje rozne skroty), haslo nigdy nie jest zapisane jawnie, blokada po 5
  nieudanych probach z `429` i `Retry-After`, zerowanie licznika po udanym logowaniu,
  jednakowy `401` dla zlego loginu i zlego hasla,
- **sesja i CSRF** - ciasteczko `HttpOnly`, uniewaznienie po wylogowaniu, `401` bez sesji,
  `403` dla zmiany stanu bez tokenu i z tokenem innej sesji, ciasteczko goscia bez daty
  waznosci (ginie z przegladarka),
- **gosc** - pelna sciezka (urzadzenie, budynek, przebieg, porownanie, eksport CSV i JSON)
  nie zmienia liczby wierszy w zadnej tabeli; goscie nie widza nawzajem swoich danych; dane
  znikaja po wylogowaniu; historia i panel administratora sa niedostepne,
- **izolacja uzytkownikow** - cudze urzadzenie, budynek, przebieg (takze trwajacy na zywo),
  porownanie i kanal WebSocket daja ten sam `404` co nieistniejacy identyfikator; cudzego
  urzadzenia nie da sie uzyc w budynku; zasoby domyslne sa tylko do odczytu,
- **cykl zycia urzadzenia** - zgloszenie, odrzucenie z uwaga, ponowne zgloszenie,
  zatwierdzenie i wycofanie; edycja zgloszonego cofa je do prywatnych; niedozwolone przejscia
  i wycofanie urzadzenia uzywanego przez innych sa odrzucane,
- **wersje cennika** - nowa wersja zmienia ceny nowych przebiegow, a stare zachowuja wersje
  i wynik; definicja bez zmian albo z innym identyfikatorem jest odrzucana,
- **usuwanie kont** - kaskada na prywatne dane i przebiegi, zatwierdzone urzadzenia autora
  zostaja; administrator nie moze usunac siebie,
- **schemat** - migracje tworza dokladnie schemat modeli ORM i daja sie cofnac, klucze obce
  i ograniczenie "zatwierdzone urzadzenie nie ma wlasciciela" dzialaja w bazie, seed jest
  idempotentny, administrator powstaje tylko ze zmiennych srodowiskowych i nie dostaje
  resetu hasla, import starej bazy przypisuje dane wskazanemu kontu, a szereg czasowy
  zapisany gzip-JSON odtwarza sie bez strat,
- **przeniesienie bazy** - kopia zawiera kazdy wiersz (bez sesji logowania), przebieg z
  raportem i szeregiem czasowym daje sie odczytac w bazie docelowej, zajeta baza docelowa
  wymaga `--replace`, a adres PostgreSQL od dostawcy dostaje zainstalowany sterownik.

## Poziom 6: interfejs

Testy jednostkowe obejmuja formatowanie wartosci w konwencji polskiej (przecinek dziesietny,
separator tysiecy, jednostki), zachowanie sklepu stanu przebiegu na zywo (rozbior ramki
`hello`, akumulacja probek, ograniczenie bufora cyklicznego, obsluga ramki bledu),
kafelek urzadzenia (ikona, stan, moc, pasek postepu, terminy, wybor pol szczegolowych),
formularz urzadzenia budowany z opisu kategorii (zakresy, przecinek dziesietny, pola
calkowite i wyboru) oraz logike kreatora budynku (urzadzenia wymagane i niedozwolone dla
typu, zmiana typu budynku, walidacja krokow). Testy rol sprawdzaja menu i przyciski
widoczne dla goscia, uzytkownika i administratora, edytor cennika - zamiane definicji na
formularz i z powrotem bez strat oraz komunikaty bledow, a sklep sesji - przejscie do
ekranu logowania przy `401` i wysylanie tokenu CSRF. Interfejs tylko ukrywa niedostepne
akcje; o dostepie decyduje backend.

Scenariusze end-to-end (Playwright) przechodza sciezke uzytkownika na **stubowanym API**:
konfigurator pokazuje dane scenariusza i krzywa cen, utworzenie porownania prowadzi do
strony wynikow, a historia zawiera zapisane porownanie z mozliwoscia otwarcia. Scenariusze
sesji sprawdzaja ekran logowania i wejscie jako gosc (bez historii i panelu), przekierowanie
goscia z `/history` oraz menu administratora.

## Luki i dalsze prace

| Obszar | Stan |
| --- | --- |
| Testy end-to-end na prawdziwym backendzie | Obecnie API jest stubowane; docelowo warto uruchomic backend w trybie offline jako `webServer` Playwrighta. |
| Pomiar zuzycia pamieci przy przebiegach 30-dniowych | Nieautomatyzowany. |
| Przepustowosc kanalu telemetrii przy wielu klientach | Nieautomatyzowana. |