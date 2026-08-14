# Modele fizyczne i model optymalizacji

Dokument opisuje zalozenia przyjete w symulacji, wzory oraz miejsca, w ktorych model
celowo upraszcza rzeczywistosc. Uproszczenie jest dopuszczalne pod jednym warunkiem:
musi dzialac **identycznie w obu porownywanych scenariuszach**, wiec nie przenosi sie na
roznice kosztu przypisywana optymalizacji.

## Budynek: model RC

Jedna pojemnosc cieplna i jeden opor (`simulation/thermal/rc_model.py`):

```
C * dT_wewn/dt = Q_hvac + Q_sol + Q_byt - UA * (T_wewn - T_zewn)
```

| Oznaczenie | Znaczenie | Jednostka |
| --- | --- | --- |
| `C` | zastepcza pojemnosc cieplna budynku | kWh/K |
| `UA` | suma strat przez przegrody i wentylacje | kW/K |
| `Q_hvac` | moc cieplna ogrzewania (dodatnia) lub chlodzenia (ujemna) | kW |
| `Q_sol` | zyski sloneczne po uwzglednieniu rolet | kW |
| `Q_byt` | zyski bytowe: metabolizm, AGD, oswietlenie, elektronika | kW |

Calkowanie metoda Eulera z krokiem jednominutowym; wynik jest ograniczany do przedzialu
od -20 do 45 stopni, co chroni przed rozbieganiem sie modelu przy skrajnych nastawach.

Stala czasowa `C/UA` wynosi dla scenariusza domu kilkadziesiat godzin i jest **fizyczna
podstawa przegrzewania**: energie mozna kupic w tanich godzinach i przechowac w masie
budynku. Model jednopojemnosciowy nie odwzorowuje osobno bezwladnosci przegrod i powietrza,
wiec reakcja na zmiane nastawy jest szybsza niz w rzeczywistym budynku - dlatego planer nie
opiera decyzji na krotkich, kilkunastominutowych oknach.

## Pompa ciepla

COP jako ulamek sprawnosci obiegu Carnota (`simulation/thermal/heat_pump.py`):

```
COP = eta * T_zas / max(T_zas - T_zewn, 5 K)          [temperatury w kelwinach]
COP ograniczony do przedzialu [COP_min, COP_max]
```

Dla `eta` rzedu 0,40-0,50 model odwzorowuje nowoczesna pompe powietrze-woda. Zaleznosc od
temperatury zewnetrznej ma bezposrednie znaczenie dla optymalizacji: przegrzewanie w mrozna
noc jest mniej efektywne niz w cieplejsze popoludnie, wiec tania energia nie zawsze oznacza
tani cieplo. Ograniczenie od dolu odpowiada pracy grzalki wspomagajacej, od gory - punktowi,
w ktorym urzadzenie modeluje sie jako nasycone.

Urzadzenie pracuje z histereza wokol nastawy i ma **granice sezonu grzewczego** wyrazona
srednia biezaca temperatura zewnetrzna, a nie temperatura chwilowa. Bez tego chlodna letnia
noc uruchamialaby ogrzewanie.

## Zasobnik cieplej wody

Zasobnik jest w tym systemie magazynem energii, wiec model musi oddawac stratyfikacje
(`simulation/thermal/dhw_tank.py`). Kolumna wody jest dzielona na 4 warstwy o rownej
objetosci, numerowane od gory. Kolejnosc operacji w kroku:

1. **rozbior** - woda wyplywa z warstwy najwyzszej, cala kolumna przesuwa sie w gore, od
   spodu doplywa woda zimna (przeplyw tlokowy),
2. **grzanie** - wymiennik pompy ciepla albo grzalka pracuje w warstwie najnizszej,
3. **przenikanie** miedzy sasiednimi warstwami,
4. **straty postojowe** do pomieszczenia,
5. **mieszanie wyporne** - usuniecie niestabilnej stratyfikacji.

Dwie decyzje numeryczne przesadzaja o poprawnosci wyniku:

- **Rozbior jest dzielony na porcje** po 10% objetosci warstwy. Bez tego wynik zalezalby od
  dlugosci kroku calkowania: 60 litrow pobranych w jednym kroku mieszaloby sie inaczej niz
  te same 60 litrow w szesciu krokach.
- **Mieszanie wyporne uzywa algorytmu PAVA** (pool adjacent violators): kolejne warstwy
  naruszajace monotonicznosc sa grupowane i zastepowane srednia wazona objetoscia. Jedno
  przejscie daje wynik dokladny i zachowuje energie; iteracyjne usrednianie parami
  pozostawialo resztkowe inwersje.

Model jednowezlowy (idealne mieszanie) byl tu wprost bledny: pobor 56 litrow na kapiel
obniza temperature calego zasobnika 250 l o ponad 9 K, wiec juz pierwsza kapiel konczyla sie
pozornym naruszeniem komfortu, mimo ze rzeczywisty zasobnik utrzymuje temperature wyplywu
niemal do wyczerpania zapasu.

## Instalacja PV i magazyn energii

Promieniowanie liczy model sloneczny (`simulation/environment/solar.py`) z pozycji slonca i
efektywnego zachmurzenia; ta sama sciezka obsluguje dane z sieci i generator syntetyczny,
wiec zamiana zrodla pogody nie zmienia fizyki. Generacja PV uwzglednia moc znamionowa,
wspolczynnik wydajnosci, kat nachylenia i azymut.

Magazyn energii krokuje **po** pozostalych urzadzeniach, bo jego decyzja zalezy od bilansu
mocy calego budynku. Ma dwa tryby: maksymalizacje autokonsumpcji oraz arbitraz cenowy
(ladowanie w oknach tanich, rozladowanie w drogich).

## Otoczenie

| Element | Model |
| --- | --- |
| Pogoda | Open-Meteo (archiwum lub prognoza) z pamiecia podreczna na dysku; przy braku sieci generator syntetyczny o przebiegu dobowym i sezonowym |
| Obecnosc | dobowy plan losowany deterministycznie z ziarna i numeru dnia: pobudka, wyjscie i powrot w dni robocze, sen |
| Ciepla woda | zdarzenia rozbioru (kapiele i pobory krotkie) rozlozone wokol pobudki i wieczora |
| Zgloszenia uzytkownika | reguly scenariusza: liczba cykli na tydzien, przedzial godziny zgloszenia, czas na wykonanie |
| Kalendarz | dni wolne wedlug kalendarza polskich swiat (`holidays`), bo taryfa rozroznia dzien roboczy od wolnego |

Wszystkie losowania korzystaja z jednego generatora o zadanym ziarnie. Dane wejsciowe
powstaja **raz** i sa wstrzykiwane do obu przebiegow - to warunek uczciwosci porownania.

## Taryfa

`TariffDefinition` opisuje cztery zestawy 24 stawek godzinowych (zima/lato x dzien
roboczy/wolny), harmonogram stref dystrybucyjnych (`night`, `day_offpeak`, `day_peak`),
stawki dystrybucyjne dla kazdej strefy i zestawu, oplaty stale oraz cene odsprzedazy energii
i wspolczynnik emisyjnosci.

Koszt kroku symulacji:

```
koszt = E_pobrana * (cena_energii + stawka_dystrybucyjna) - E_oddana * cena_odsprzedazy
```

Oplaty stale sa doliczane proporcjonalnie do dlugosci okna symulacji, dzieki czemu koszt
tygodnia mozna ekstrapolowac na miesiac i rok. Metryka rozliczeniowa raportu to **cena
srednia wazona** poborem: suma kosztu energii i dystrybucji podzielona przez pobrana energie.

## Model optymalizacji MILP

Modul `control/milp.py` planuje **wspolnie** dwie grupy odbiornikow, ktore konkuruja o moc
przylacza: nieprzerywalne cykle AGD i ladowanie. Planer regulowy decyduje o nich po kolei,
wiec urzadzenie planowane pierwsze moze zajac najtansza godzine, choc drugie zyskaloby na
niej wiecej.

### Zmienne

| Zmienna | Typ | Znaczenie |
| --- | --- | --- |
| `x[a, t]` | binarna | cykl AGD `a` startuje w minucie `t` horyzontu |
| `y[c, s]` | binarna | ladowarka `c` pracuje w kwadransie `s` |
| `d[c]` | ciagla >= 0 | niedobor czasu ladowania (ograniczenie miekkie) |
| `o[s]` | ciagla >= 0 | przekroczenie mocy przylacza w kwadransie `s` (ograniczenie miekkie) |

Kandydaci `t` sa probkowani co 5 minut w przedziale wyznaczonym przez najwczesniejszy
mozliwy start i termin; siatka mocy ma rozdzielczosc kwadransu.

### Ograniczenia

```
(1)  suma_t x[a, t] = 1                                    dla kazdego cyklu a
(2)  suma_t t * x[a, t] >= suma_t (t + czas_p) * x[p, t]    gdy a zalezy od urzadzenia p
(3)  suma_s minuty[c, s] * y[c, s] + d[c] >= potrzebne_minuty[c]
(4)  suma_a szczyt[a, t, s] * x[a, t] + suma_c moc[c] * y[c, s]
         <= moc_umowna - zajete[s] + o[s]                  dla kazdego kwadransu s
```

Ograniczenie (1) jest rownoscia, bo zgloszonego cyklu nie wolno pominac. Ograniczenie (2)
zapisuje zaleznosc urzadzen (suszarka nie ruszy przed koncem prania) jako warunek liniowy -
w planerze regulowym ta sama zaleznosc wymaga planowania w ustalonej kolejnosci. Wartosc
`zajete[s]` to prognoza obciazenia nieprzesuwalnego (ogrzewanie, CWU, oswietlenie,
obciazenie bytowe) powiekszona o decyzje podjete wczesniej i niecofane.

### Funkcja celu

```
min  suma_a suma_t koszt[a, t] * x[a, t]
   + suma_c suma_s koszt[c, s] * y[c, s]
   + 5 PLN/min * suma_c d[c]
   + 50 PLN/kW  * suma_s o[s]
```

`koszt[a, t]` jest liczony na siatce **minutowej**, wiec cykl rozciagniety na kilka godzin
cenowych jest wyceniony dokladnie; dla urzadzen, ktore lepiej uruchamiac pod nieobecnosc
domownikow, dochodzi kara za start w godzinach obecnosci. Do kazdego kosztu dodawany jest
mikroskopijny czynnik proporcjonalny do numeru kwadransu - przy rownym koszcie wybrany
zostaje termin wczesniejszy, wiec rozwiazanie jest jednoznaczne i przebieg powtarzalny.

Obie kary sa **miekkie** i celowo wysokie. Twarde ograniczenie mocy uczynilo by model
niewykonalnym w chwilach, gdy sama prognoza obciazenia nieprzesuwalnego wyczerpuje moc
umowna; w rzeczywistej instalacji zadziala wtedy uklad zarzadzania moca, a niewykonany cykl
AGD bylby naruszeniem komfortu.

### Sprzezenie z symulacja

Model jest przeliczany w schemacie rolling horizon, w tych samych chwilach co plan
regulowy: gdy pojawia sie nowe zgloszenie AGD albo zmieni sie termin ladowania. Solverem
jest CBC dolaczony do PuLP, z limitem czasu 5 sekund - plan musi byc gotowy w obrebie
jednego kroku symulacji, takze w trybie na zywo.

Sterowanie buforami termicznymi, roletami i magazynem energii pozostaje regulowe. Dotyczy
procesow ciaglych opisanych modelami nieliniowymi (COP zalezny od temperatury,
stratyfikacja zasobnika), ktorych nie da sie wiernie zapisac w tym samym modelu liniowym, a
linearyzacja wprowadzilaby blad wiekszy niz zysk z optymalizacji.

Gdy solver jest niedostepny, przekroczy limit czasu albo zwroci rozwiazanie
niedopuszczalne, strategia **wraca do planera regulowego**. Liczniki `solved_count` i
`fallback_count` pozwalaja sprawdzic w tescie, ze przebieg faktycznie korzystal z modelu.

## Metryki komfortu

Komfort jest ograniczeniem waznosci porownania, a nie jednym ze skladnikow oceny.
Zestawienie kosztow ma sens tylko wtedy, gdy oba przebiegi dostarczyly te sama usluge.

| Metryka | Rola |
| --- | --- |
| Minuty ponizej i powyzej pasma temperatury, maksymalne odchylenie | ocena miekka, raportowana |
| Minuty poboru cieplej wody ponizej progu komfortu | ocena miekka z tolerancja udzialowa |
| Niedotrzymane terminy AGD i ladowania | **ograniczenie twarde**, tolerancja zero |
| Cykle niezakonczone na koniec horyzontu, energia oczekujaca na doladowanie | efekt brzegowy okna symulacji, raportowany w uwagach |

Gorna granica pasma temperatury jest **adaptacyjna** (model zblizony do EN 16798-1):
interpoluje od wartosci zimowej do letniej wraz ze wzrostem sredniej biezacej temperatury
zewnetrznej o stalej czasowej doby. Bez tego kazda godzina pracy klimatyzacji z rozsadna
nastawa byla liczona jako dyskomfort - w obu scenariuszach naraz, wiec metryka tracila
zdolnosc rozrozniania.

Dla cieplej wody dopuszczalny jest udzial do 2% czasu poboru ponizej progu. W rozdzielczosci
minutowej krotki spadek na koncu dlugiego poboru jest wlasciwoscia zasobnika, a nie skutkiem
decyzji sterowania, i nie moze uniewazniac calego przebiegu. Terminy pozostaja bez tolerancji.
