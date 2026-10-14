# Plan testow

Testy w tym projekcie nie sprawdzaja "czy kod sie wykonuje", ale **czy wynik symulacji
wolno interpretowac**. Blad w modelu fizycznym albo w planerze nie objawia sie wyjatkiem -
objawia sie liczba oszczednosci, ktora wyglada wiarygodnie i jest falszywa. Dlatego kazdy
poziom testow pilnuje innej wlasciwosci wyniku.

## Zestawienie

| Zakres | Plik | Liczba testow |
| --- | --- | --- |
| Taryfa: strefy, sezony, typy dni, oplaty | `backend/tests/test_tariff.py` | 21 |
| Modele fizyczne: zasobnik CWU, pompa ciepla, model RC | `backend/tests/test_thermal_models.py` | 19 |
| Maszyny stanow urzadzen | `backend/tests/test_devices.py` | 57 |
| Silnik, powtarzalnosc, uczciwosc porownania, warstwa serwisu | `backend/tests/test_simulation.py` | 22 |
| Endpointy REST i protokol WebSocket | `backend/tests/test_api.py` | 33 |
| Model MILP i strategia go uzywajaca | `backend/tests/test_milp.py` | 16 |
| Planer regulowy: terminy urzadzen zaleznych, okna ladowania | `backend/tests/test_rule_based.py` | 2 |
| **Backend razem** | | **170** |
| Formatowanie wartosci w interfejsie | `frontend/tests/format.test.ts` | 11 |
| Sklep stanu przebiegu na zywo | `frontend/tests/store.test.ts` | 5 |
| Kafelek urzadzenia | `frontend/tests/DeviceTile.test.tsx` | 6 |
| Sciezka uzytkownika end-to-end | `frontend/e2e/comparison.spec.ts` | 3 |

## Uruchomienie

```bash
cd backend
python -m pytest                      # caly zestaw
python -m pytest tests/test_milp.py   # jeden zakres
python -m pytest --cov=app            # z pomiarem pokrycia
python -m ruff check . && python -m mypy app scripts

cd ../frontend
npm test                              # Vitest
npm run test:e2e                      # Playwright (stubowane API)
npm run lint && npm run typecheck
```

Testy korzystaja z odizolowanego srodowiska: tymczasowej bazy SQLite i **wymuszonego trybu
offline** pogody. Zestaw nie wymaga sieci i nie modyfikuje danych roboczych.

## Poziom 1: taryfa

Taryfa jest zewnetrzna regula rozliczenia - blad w jej odwzorowaniu przenosi sie na kazdy
wynik. Sprawdzane sa granice stref (godzina wejscia i wyjscia), przejscia sezonow, poprawna
klasyfikacja dni roboczych i wolnych wraz ze swietami, spojnosc ceny calkowitej ze suma
skladnikow oraz proporcjonalne naliczanie oplat stalych do dlugosci okresu.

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
| Zasobnik CWU | grzanie po przekroczeniu histerezy, praca z pompa ciepla i z grzalka, zliczanie minut poboru i minut bez cieplej wody |
| Rolety, oswietlenie, obciazenie bytowe, PV, magazyn | modulacja zyskow slonecznych, reakcja na swiatlo dzienne, tryby magazynu |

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
bazowym, a energia niedostarczona do ladowania wynosi zero.

## Poziom 5: model MILP

Model jest sprawdzany na dwa sposoby. Najpierw samo rozwiazanie zadania na danych
zbudowanych w tescie - dzieki temu test opisuje **model optymalizacji**, a nie taryfe:

- wybor najtanszego terminu startu,
- rozdzielenie dwoch urzadzen, ktore sa najtansze w tym samym kwadransie, ale nie zmieszcza
  sie razem w mocy przylacza; sprawdzane jest, ktore z nich ustepuje - decyzja musi byc
  wspolna, a nie zalezna od kolejnosci zgloszen,
- start urzadzenia zaleznego po zakonczeniu urzadzenia nadrzednego,
- pokrycie zapotrzebowania ladowania najtanszymi kwadransami,
- ustapienie tanszego kwadransu odbiornikowi, ktory zyska na nim wiecej,
- odjecie od limitu mocy juz zajetej przez obciazenie nieprzesuwalne,
- zaplanowanie zadania takze wtedy, gdy limit mocy jest juz wyczerpany (ograniczenie miekkie),
- przyjecie niedoboru, gdy horyzont jest za krotki na pelne ladowanie.

Nastepnie cala strategia w przebiegu symulacji: przebieg jest tanszy od bazowego, komfort
zachowany, moc umowna dotrzymana, wynik powtarzalny, a wszystkie plany policzone przez
solver (`fallback_count == 0`). Osobny test **wymusza brak solvera** i sprawdza, ze przebieg
konczy sie bez naruszenia ograniczen twardych, korzystajac ze sciezki zapasowej.

## Poziom 6: API i telemetria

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

## Poziom 7: interfejs

Testy jednostkowe obejmuja formatowanie wartosci w konwencji polskiej (przecinek dziesietny,
separator tysiecy, jednostki), zachowanie sklepu stanu przebiegu na zywo (rozbior ramki
`hello`, akumulacja probek, ograniczenie bufora cyklicznego, obsluga ramki bledu) oraz
kafelek urzadzenia (ikona, stan, moc, pasek postepu, terminy, wybor pol szczegolowych).

Scenariusze end-to-end (Playwright) przechodza sciezke uzytkownika na **stubowanym API**:
konfigurator pokazuje dane scenariusza i krzywa cen, utworzenie porownania prowadzi do
strony wynikow, a historia zawiera zapisane porownanie z mozliwoscia otwarcia.

## Luki i dalsze prace

| Obszar | Stan |
| --- | --- |
| Testy end-to-end na prawdziwym backendzie | Obecnie API jest stubowane; docelowo warto uruchomic backend w trybie offline jako `webServer` Playwrighta. |
| Pomiar zuzycia pamieci przy przebiegach 30-dniowych | Nieautomatyzowany. |
| Przepustowosc kanalu telemetrii przy wielu klientach | Nieautomatyzowana. |
| Walidacja stawek taryfowych wzgledem cennika sprzedawcy | Wymaga podmiany danych i recznego porownania z dokumentem PDF. |
