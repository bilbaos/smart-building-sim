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

**Ogrzewanie miejskie** (scenariusz mieszkania, `DistrictHeatingDevice`). Cieplo z wezla
cieplnego nie przechodzi przez licznik energii elektrycznej, wiec zima prad nie wplywa na
temperature w mieszkaniu. Model nie odwzorowuje grzejnikow: gdy srednia biezaca
temperatura zewnetrzna jest ponizej granicy grzania (15 C), w kazdym kroku dostarcza
`Q = max(0, (T_nastawy - T_swobodna) * C / dt)`, gdzie `T_swobodna` to temperatura po kroku
bez ogrzewania, ze wszystkimi zyskami z tego kroku. Temperatura jest wiec stala (21,5 C),
a grzejnik nie chlodzi - nadwyzka zyskow slonecznych podnosi temperature. Metryki komfortu
cieplnego maja dla mieszkania znaczenie praktycznie tylko latem.

## Pompa ciepla

COP jako ulamek sprawnosci obiegu Carnota (`simulation/thermal/heat_pump.py`):

```
COP = eta * T_zas / max(T_zas - T_zewn, 5 K)          [temperatury w kelwinach]
COP ograniczony do przedzialu [COP_min, COP_max]
```

Dla `eta` rzedu 0,40-0,50 model odwzorowuje nowoczesna pompe powietrze-woda. Zaleznosc od
temperatury zewnetrznej ma bezposrednie znaczenie dla optymalizacji: przegrzewanie w mrozna
noc jest mniej efektywne niz w cieplejsze popoludnie, wiec tania energia nie zawsze oznacza
tani cieplo. Granice `COP_min` i `COP_max` chronia model przed wartosciami spoza zakresu
pracy urzadzenia (bardzo maly lub bardzo duzy przyrost temperatury).

`eta` nie jest podawane recznie: kreator budynku dopasowuje je metoda najmniejszych kwadratow
do punktow COP z karty pompy (EN 14511, zasilanie W35), ktore sa polami urzadzenia w
katalogu (`catalog/converters.py`, `fit_carnot_efficiency`):

```
eta = sum(COP_i * COP_C,i) / sum(COP_C,i^2),   COP_C,i = T_zas / max(T_zas - T_zewn,i, 5 K)
```

Dla pompy Panasonic T-CAP z punktow A7/A2/A-7 wychodzi 0,435, a z dodatkowym punktem A-15
0,434 (blad modelu wzgledem karty 3-7%). Ten sam wspolczynnik sluzy ladowaniu zasobnika CWU.
Granice COP sa stalymi modelu `[szac.]` - 1,0 i 8,0 - i obejmuja z zapasem punkty kart
wszystkich pomp powietrze-woda.

Moc sprezarki jest ograniczona **krzywa mocy** `capacity_curve` (maksymalna moc grzewcza
w funkcji temperatury zewnetrznej, interpolowana liniowo, poza zakresem punktow wartosc
skrajna). Ponizej punktu biwalentnego niedobor pokrywa **grzalka wspomagajaca** o COP = 1:
uzupelnia tylko straty budynku, ktorych sprezarka nie pokrywa, a do szybkiego dogrzania
wlacza sie dopiero po spadku temperatury ponizej pasma komfortu - tak jak w sterownikach
pomp, ktore blokuja grzalke przy przegrzewaniu "na zapas".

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

Promieniowanie na plaszczyzne modulow liczy model izotropowy nieba
(`simulation/environment/solar.py`) z pozycji slonca oraz skladowych GHI, DNI i DHI. Przy
danych z sieci skladowe pochodza wprost z Open-Meteo, a w generatorze syntetycznym - z modelu
nieba bezchmurnego i zachmurzenia. Generacja PV uwzglednia moc znamionowa, wspolczynnik
wydajnosci, kat nachylenia i azymut.

Magazyn energii krokuje **po** pozostalych urzadzeniach, bo jego decyzja zalezy od bilansu
mocy calego budynku. Ma dwa tryby: maksymalizacje autokonsumpcji oraz prace wg planu
strategii (ladowanie z sieci i rozladowanie tylko w wyznaczonych oknach, opcjonalnie do
zadanego stanu naladowania; nadwyzka z PV jest przyjmowana zawsze). Ladowanie z sieci
korzysta tylko z mocy, ktora zostaje do mocy umownej po pozostalych odbiornikach - falownik
hybrydowy mierzy pobor na przylaczu i nie przekracza go.

## Urzadzenia: odpowiedniki rynkowe

Urzadzenia budynkow pochodza z katalogu (`backend/data/catalog/devices.yaml` oraz urzadzenia
dodane przez uzytkownika). Kazde urzadzenie jest opisane **wylacznie danymi z dokumentow**:
etykiety energetycznej UE i karty produktu z bazy EPREL
(`https://eprel.ec.europa.eu/qr/<numer rejestracji>`), certyfikatu Keymark albo karty
katalogowej producenta. Wielkosci, ktorych dokumenty nie podaja, sa stalymi modelu dla danej
kategorii (tabela ponizej, oznaczenie `[szac.]`). Wbudowany katalog zawiera modele z tabeli:

| Urzadzenie | Model | Parametry ze zrodla | Zrodlo |
| --- | --- | --- | --- |
| Pralka | Bosch Serie 6 WGH24409PL, 9 kg, A | Eco 40-60 przy pelnym wsadzie: 0,718 kWh, 3:48 h, maks. 35 C; moc 2300 W; czuwanie z Wi-Fi 2 W | EPREL 1958367; instrukcja 9001934666, rozdz. 21-22 |
| Suszarka | Bosch Serie 6 WRB247CXPL, pompa ciepla R290, 9 kg, A | 0,79 kWh/cykl (wazone), 265 min (pelny wsad), czuwanie sieciowe 2 W, opozniony start 4 W | EPREL 2274445 |
| Zmywarka | Bosch Serie 6 SMS6ECI12E, 14 kompletow, A | Eco 50: 0,543 kWh, 4:30 h; moc przylaczeniowa 2400 W; czuwanie sieciowe 2 W, opozniony start 4 W | EPREL 1940713; karta produktu BSH |
| Odkurzacz | iRobot Roomba Combo j7+ | akumulator Li-ion 4460 mAh / 14,4 V (64,2 Wh), do 75 min pracy, ladowanie 2-4 h | iRobot Knowledge 163 i 21019 |
| Pompa ciepla | Panasonic Aquarea T-CAP WH-MXC09J3E5 | 9,0 kW stale od -20 do +25 C (W35); COP W35: 5,08 (A7) ... 2,28 (A-20); grzalka 3 kW; czuwanie 9 W; SCOP 4,96 | karta Panasonic (COP A7-A-7, grzalka); Heat Pump Keymark 011-1W0464 (SCOP, czuwanie); Service Manual PAPAMY2101001CE, p. 20.2.1 (krzywa mocy, COP A-15 i A-20) |
| Zasobnik CWU | Galmet SGW(S) Maxi 250, A | straty postojowe 46 W przy 45 K (1,02 W/K), 243 l | EPREL 2715977 |
| Klimatyzator | Daikin Perfera FTXM35R / RXM35R5V1B9, A+++ | Pdesignc 3,4 kW, SEER 8,7 | EPREL 1179263 |
| Lodowka | Samsung RB38C7AGWS9, 387 l, A | 87 kWh/rok (srednio 9,9 W) | EPREL 2101763 |
| Wallbox i samochod | Zaptec Go 2 (do 22 kW, 3 fazy) + Volkswagen ID.3 (58 kWh netto, AC 11 kW, 15,9 kWh/100 km) | prad minimalny 6 A (IEC 61851-1) = 4,14 kW przy trzech fazach; czuwanie 2,5 W | karta Zaptec; IEC 61851-1; EV Database |
| Instalacja PV | 14 x Jinko Tiger Neo JKM430N-54HL4R-V (6,02 kWp), Fronius Symo GEN24 6.0 Plus | 1090,0 kWh/kWp/rok dla Wroclawia, 35 st., poludnie (PR ~0,80) | PVGIS-SARAH3 2005-2023 |
| Magazyn energii | BYD Battery-Box Premium HVS 10.2 | 10,24 kWh; moc 6 kW (limit falownika); sam akumulator >= 0,96 sprawnosci cyklu; system AC-AC ~0,90 (szacunek z iloczynu sprawnosci) | karta BYD; HTW Berlin, Stromspeicher-Inspektion 2025 |

Podgrzewacz elektryczny CWU 150 l i inteligentne gniazdka nie maja dobranego modelu
rynkowego - ich parametry sa typowe i w katalogu oznaczone `[szac.]`. Szacunkami w polach
katalogu pozostaja tez: moc ladowania zasobnika Galmet z pompy (3 kW), pobor stacji
dokujacej odkurzacza (3 W), PSB klimatyzatora (10 W) oraz moc i czuwanie zarowek Philips Hue
(8,8 W i 0,4 W) - opis zrodla kazdego urzadzenia mowi, ktore wartosci wymagaja potwierdzenia.

### Pola certyfikatu wedlug kategorii

Kazda kategoria to osobny model Pydantic (`backend/app/catalog/models.py`). Pole ma etykiete,
jednostke, zrodlo i zakres; `GET /api/catalog/categories` udostepnia ten sam opis, z ktorego
frontend buduje formularz, wiec walidacja i formularz korzystaja z jednych zakresow.

| Kategoria (dokument) | Pola | Przeliczenie na model silnika |
| --- | --- | --- |
| Pralka, suszarka, zmywarka (etykieta UE 2019/2014, 2023/2534, 2019/2017) | energia na 100 cykli programu eco [kWh], czas programu [min], czuwanie i opozniony start [W] | jedna faza o stalej mocy `E_cyklu / t_programu` |
| Lodowka (etykieta UE 2019/2016) | roczne zuzycie [kWh/rok] | stala moc srednia `E_rok / 8760 h` |
| Oswietlenie (etykieta UE 2019/2015) | moc zrodla [W], czuwanie sieciowe [W] | moc i czuwanie x liczba zrodel z kreatora |
| Pompa ciepla (karta 811/2013, Keymark) | moc i COP w A7/W35, A2/W35, A-7/W35, opcjonalnie A-15/W35; SCOP; minimalna moc; Psup; PSB | krzywa mocy z punktow (brak mocy w punkcie = moc z cieplejszego punktu), `eta` z najmniejszych kwadratow |
| Zasobnik / podgrzewacz CWU (karta 812/2013) | pojemnosc [l], straty postojowe S [W], moc grzalki lub ladowania [kW], rodzaj grzania | straty `S / 45 K` [W/K]; nastawy zalezne od rodzaju grzania |
| Klimatyzator (etykieta UE 626/2011) | Pdesignc [kW], SEER, PSB [W] | SEER jako sprawnosc chlodzenia (EPREL nie podaje EER w punkcie znamionowym) |
| Wallbox (karta katalogowa) | moc maksymalna [kW], liczba faz, prad minimalny [A], czuwanie [W] | moc minimalna `fazy x 230 V x I_min`; czuwanie dolicza sie do tla budynku |
| Samochod elektryczny (dane WLTP) | akumulator netto [kWh], zuzycie [kWh/100 km], moc ladowania AC [kW] | moc ladowania `min(wallbox, auto)`; energia sesji z przebiegu (nizej) |
| Modul PV (karta katalogowa) | moc modulu [Wp] | moc instalacji = liczba modulow x moc |
| Magazyn energii (karta katalogowa) | pojemnosc uzytkowa, moc ladowania i rozladowania, sprawnosc cyklu [%], minimalny SoC [%] | wprost |
| Robot sprzatajacy (karta katalogowa) | energia akumulatora [Wh], czas sprzatania i ladowania [min], czuwanie stacji [W] | sprzatanie z akumulatora (pobor stacji), potem ladowanie `E_aku / 0,85`; krotsze sprzatanie skraca ladowanie proporcjonalnie |
| Ladowarka akumulatorowa / gniazdka (karta katalogowa) | energia akumulatora [Wh], moc ladowarki [W] | odbiornik przerywalny |

SCOP pompy ciepla jest przechowywany i pokazywany, ale model nie korzysta z niego wprost -
odtwarza charakterystyke z punktow EN 14511.

### Stale modelu

| Stala | Wartosc | Uwagi |
| --- | --- | --- |
| Udzial ciepla oddawanego do pomieszczenia | pralka 0,7, suszarka 0,85, zmywarka 0,75, robot 0,9, gniazdka 0,1, wallbox 0 | `[szac.]`; razem z pokojem i ikona przypisane do kategorii |
| Temperatura zasilania ogrzewania | 35 C | punkty EN 14511 sa podawane przy W35 (ogrzewanie podlogowe) |
| Granice COP | 1,0 - 8,0 | `[szac.]` |
| Granica sezonu grzewczego i chlodniczego | 17 C i 15 C | srednia biezaca temperatura zewnetrzna |
| Nastawy CWU przy pompie ciepla | 55 C, maks. 62, podbicie 60, obnizenie 50, zasilanie 60 C | `[szac.]`; przy 50 C wieczorny szczyt rozbioru obnizal wyplyw ponizej 42 C |
| Nastawy CWU przy grzalce | 60 C, maks. 70, podbicie 65, obnizenie 55 | `[szac.]` |
| PR instalacji PV | 0,80 | PVGIS-SARAH3 dla Wroclawia (35 st., poludnie, straty 14%) |
| Sprawnosc ladowania EV | 0,92 | `[szac.]`; ADAC zmierzyl 93,5% dla ID.3 przy 11 kW i straty 8-13% przy 4,1 kW |
| Sprawnosc ladowarki robota i gniazdek | 0,85 i 0,88 | `[szac.]` |
| Poczatkowy SoC: auto, gniazdka, magazyn | 0,45, 0,3, 0,30 | `[szac.]` |

## Kreator budynku

Budynek opisuje `BuildingSpec` (`backend/app/catalog/composer.py`): typ (dom albo
mieszkanie), metraz, standard izolacji, liczba domownikow, moc przylacza i urzadzenia z
katalogu - najwyzej jedno w kazdej kategorii. `compose_scenario()` sklada z niego
`ScenarioConfig`, na ktorym pracuje niezmieniony silnik. Wbudowane budynki
(`backend/data/buildings/*.yaml`) sa zbudowane tym samym mechanizmem co budynki uzytkownika.

**Wielkosci cieplne** rosna liniowo z metrazem. Wspolczynniki standardu sredniego wyliczono
z budynkow referencyjnych, wiec kreator odtwarza je dokladnie:

| Typ | UA | Wentylacja | Pojemnosc | Okna | Referencja |
| --- | --- | --- | --- | --- | --- |
| Dom | 1,571 W/(m2 K) | 0,357 W/(m2 K) | 0,0857 kWh/(m2 K) | 0,157 m2/m2 | 140 m2: 0,22 / 0,05 kW/K, 12 kWh/K, 22 m2 |
| Mieszkanie | 1,452 W/(m2 K) | 0,484 W/(m2 K) | 0,105 kWh/(m2 K) | 0,145 m2/m2 | 62 m2: 0,09 / 0,03 kW/K, 6,5 kWh/K, 9 m2 |

Standard stary mnozy UA przez 1,35, a wentylacje przez 1,25; nowy odpowiednio przez 0,72 i
0,85 `[szac.]`. Pojemnosc cieplna nie zalezy od standardu. Nastawy, pasmo komfortu, okna
(azymut, g) i rytm dnia domownikow sa stalymi typu budynku, przeniesionymi z poprzednich
scenariuszy.

**Ogrzewanie.** Dom wymaga pompy ciepla i zasobnika CWU grzanego pompa. Mieszkanie ma
ogrzewanie miejskie i elektryczny podgrzewacz; moc grzejnikow to obciazenie projektowe
`(UA + wentylacja) x (21,5 - (-18)) C` z zapasem 1,7 `[szac.]` (8,1 kW dla 62 m2). PV i
magazyn sa dostepne tylko w domu, magazyn wymaga PV, a wallbox i samochod wybiera sie razem.
Niespelnienie ktoregokolwiek warunku konczy sie bledem z opisem, a nie cichym pominieciem.

**Domownicy** (`n` - liczba osob, wszystkie wzory `[szac.]`, dobrane tak, zeby odtworzyc dom
3-osobowy i mieszkanie 2-osobowe):

| Wielkosc | Wzor |
| --- | --- |
| Ciepla woda | 53 l/os./dobe |
| Tlo (router, RTV w czuwaniu) | 0,0525 + 0,015 n kW, plus czuwanie wallboxa |
| Aktywnosc domownikow | 0,10 + 0,04 n kW |
| Gotowanie | 1,0 + 0,2 n kW |
| Cykle w tygodniu (domyslnie) | pralka 1 + n, zmywarka 2 + n, robot 3 (dom) lub 2 (mieszkanie) |
| Czas sprzatania | 0,73 min/m2, najwyzej czas pracy akumulatora |

**Samochod.** Dzienne zapotrzebowanie wynika z przebiegu (domyslnie 37 km/dobe wg GUS,
"Zuzycie energii w gospodarstwach domowych w 2018", 13 426 km/rok; cytowane wtornie - do
pracy warto dotrzec do oryginalu) i zuzycia z katalogu. Dla ID.3 (15,9 kWh/100 km, EV
Database - zuzycie rzeczywiste po stronie akumulatora) to 41,2 kWh/tydzien rozlozone na
srednio 5 x 0,85 = 4,25 sesji w dni robocze, czyli 9,7 kWh. Generator zgloszen mnozy energie
przez U(0,75; 1,15), wiec wartosc nominalna to 9,7 / 0,95 = 10,2 kWh. Gniazdka doladowuja co
wieczor polowe pojemnosci akumulatorow `[szac.]`.

Pompa 9 kW jest dobrana do budynku tak jak w praktyce: obciazenie projektowe przy -20 C
wynosi `UA * (21 - (-20)) = 0,27 * 41 = 11,1 kW`, wiec w najzimniejsze dni brakujace ~2 kW
pokrywa grzalka. Temperatura projektowa Wroclawia (II strefa klimatyczna) to -18 C, a przy
temperaturach typowych dla tamtejszej zimy sprezarka wystarcza sama.

Trzy mechanizmy modelu wynikaja wprost z tych danych:

- **Pobor poza cyklem AGD** - `standby_kw` (czuwanie z aktywna siecia) i `delay_start_kw`
  (oczekiwanie na zaplanowany start). Strategia, ktora przesuwa start o kilka godzin, placi
  za to realnym poborem 4 W - tak jak urzadzenie z funkcja opoznionego startu.
- **Minimalny prad ladowania** - samochod nie laduje sie ponizej 6 A, wiec uklad
  zarzadzania moca, ktory musialby zejsc ponizej `min_power_kw`, wstrzymuje ladowanie.
- **Moc pozostala na przylaczu** - wallbox 11 kW na przylaczu 3 x 16 A nie dostanie pelnej
  mocy, gdy pracuje cokolwiek innego. Planer regulowy liczy zapotrzebowanie na
  ladowanie moca, ktora zostaje po prognozowanym obciazeniu, a nie moca znamionowa.

## Otoczenie

| Element | Model |
| --- | --- |
| Pogoda | Open-Meteo z pamiecia podreczna na dysku: pogoda rzeczywista z archiwum ERA5, prognoza planera z archiwalnych przebiegow modeli (Previous Runs API); przy braku sieci generator syntetyczny dopasowany do klimatu Wroclawia - szczegoly ponizej |
| Obecnosc | dobowy plan losowany deterministycznie z ziarna i numeru dnia: pobudka, wyjscie i powrot w dni robocze, sen |
| Ciepla woda | zdarzenia rozbioru (kapiele i pobory krotkie) rozlozone wokol pobudki i wieczora |
| Zgloszenia uzytkownika | reguly scenariusza: liczba cykli na tydzien, przedzial godziny zgloszenia, czas na wykonanie |
| Kalendarz | dni wolne wedlug kalendarza polskich swiat (`holidays`), bo taryfa rozroznia dzien roboczy od wolnego |

Wszystkie losowania korzystaja z jednego generatora o zadanym ziarnie. Dane wejsciowe
powstaja **raz** i sa wstrzykiwane do obu przebiegow - to warunek uczciwosci porownania.

### Pogoda i prognoza

Budynki leza we Wroclawiu (51,1079 N, 17,0385 E). Czas symulacji to czas lokalny
`Europe/Warsaw` - ten sam, w ktorym zdefiniowane sa strefy taryfy.

- **Pogoda rzeczywista** - temperatura, zachmurzenie oraz promieniowanie calkowite (GHI),
  bezposrednie normalne (DNI) i rozproszone (DHI) z archiwum Open-Meteo (reanaliza ERA5);
  ostatnie dni, ktorych archiwum jeszcze nie ma, pochodza z
  API prognoz. Dane sa pobierane w UTC i przeliczane na czas lokalny z uwzglednieniem
  zmiany czasu. Open-Meteo zapytane w strefie lokalnej stosuje jedno przesuniecie dla
  calego zapytania (biezace, a nie z danego dnia), co przesuwaloby pogode o godzine.
- **Promieniowanie** - wartosci z Open-Meteo sa srednimi z godziny poprzedzajacej
  znacznik czasu. Pelna godzina dostaje srednia dwoch sasiednich przedzialow, wartosci
  minutowe sa interpolowane liniowo, a gdy Slonce jest pod horyzontem - zerowane.
  Promieniowanie na moduly PV i okna (GTI) liczy sie z tych skladowych dla kazdej
  plaszczyzny osobno.
- **Prognoza planera** - planer nie widzi pogody rzeczywistej. Dostaje prognoze w postaci
  dostepnej w chwili planowania: godziny odlegle o mniej niz dobe z prognozy biezacej,
  kolejne z prognozy wydanej dobe wczesniej itd. (Open-Meteo Previous Runs API). Raport
  zapisuje zrodlo w polu `forecast_source`: `open-meteo` albo `perfect`, gdy prognoz nie
  bylo i planer dostal pogode rzeczywista.

Weryfikacja ze stacja IMGW Wroclaw-Strachowice (dane godzinowe 2024):

| Szereg | Temperatura MAE | Temperatura RMSE | Zachmurzenie MAE |
| --- | --- | --- | --- |
| Archiwum ERA5 (pogoda symulacji) | 0,97 K (blad sredni -0,25 K, r = 0,989) | 1,32 K | 18,6 pkt % |
| Prognoza na biezaca dobe | 0,75 K | - | - |
| Prognoza na nastepna dobe | 1,11 K | 1,44 K | 20,4 pkt % |
| Prognoza na druga dobe | 1,27 K | - | - |

Srednie miesieczne ERA5 roznia sie od stacji o mniej niz 0,5 K. Szereg w symulacji
odtwarza wartosci godzinowe Open-Meteo bez bledu (sprawdzone dla tygodni w styczniu, lipcu
i podczas zmiany czasu), a Slonce goruje o 12:00 zima i o 12:54 latem, zgodnie z dlugoscia
geograficzna Wroclawia.

**Generator syntetyczny** (tryb offline i testy) odtwarza klimat Wroclawia:

- przebieg roczny temperatury dopasowany do srednich dobowych ERA5 1991-2020
  (`9,75 - 10,3 cos(2 pi (doy - 18) / 365)`),
- amplituda dobowa od ok. 2,5 K zima do 4,9 K latem,
- wolnozmienne odchylki synoptyczne AR(1) o odchyleniu 3,8 K i autokorelacji dobowej 0,83,
- zachmurzenie efektywne dopasowane do miesiecznych sum GHI z ERA5 2005-2023: generator
  daje ok. 1125 kWh/m2/rok wobec 1148 kWh/m2/rok w ERA5 i 1147 kWh/m2/rok w PVGIS-SARAH3.

## Taryfa

Symulator rozlicza cztery oferty wielostrefowe (`backend/data/tariffs/`). Taryfa
domyslna i punkt odniesienia to TAURON G13s "Tanie Godziny"; obok niej sa PGE G12w,
Enea EneoPewnosc G13active i Energa G12r. Taryfe wybiera sie dla przebiegu albo
porownania (`tariff_id`), a obie strategie porownania sa rozliczane ta sama taryfa.
Zestawienie taryf to kilka porownan z tym samym budynkiem, okresem i ziarnem - dane
wejsciowe (pogoda, obecnosc, zgloszenia) sa wtedy identyczne i rozni sie tylko cennik.

Kazda taryfa obejmuje te same skladniki rachunku: cene energii, skladnik zmienny stawki
sieciowej, stala oplate sieciowa, abonament i oplate handlowa (ceny brutto, przylacze
3-fazowe, rozliczenie miesieczne). Stawka jakosciowa, oplata OZE, kogeneracyjna i mocowa
sa pominiete we wszystkich taryfach - sa jednakowe u wszystkich sprzedawcow i nie zmieniaja
roznic miedzy ofertami. Kazda oferta ma stawki dystrybucyjne wlasnego operatora (TAURON
Dystrybucja, PGE Dystrybucja, Enea Operator, Energa-Operator); w rzeczywistosci zmiana
sprzedawcy nie zmienia operatora sieci, wiec zestawienie porownuje pelne cenniki
regionow, a nie samych sprzedawcow.

### TAURON G13s

Strefy (TAURON Dystrybucja): zima (1.10-31.03) noc 21-7, szczyt 7-10 i 15-21, poza
szczytem 10-15; latem (1.04-30.09) szczyt 7-9 i 17-21, poza szczytem 9-17. Dni wolne maja
te same godziny stref, ale inne stawki.

Stawki brutto (zl/kWh) wg materialu TAURON "Tanie godziny - jak dziala taryfa G13s"
(08/2026); dystrybucja to skladnik zmienny stawki sieciowej:

| Zestaw | Strefa | Energia | Dystrybucja | Razem |
| --- | --- | --- | --- | --- |
| Zima, dzien roboczy | szczyt 7-10, 15-21 | 0,8723 | 0,4098 | 1,2821 |
| | poza szczytem 10-15 | 0,6827 | 0,2459 | 0,9286 |
| | noc 21-7 | 0,6089 | 0,1346 | 0,7435 |
| Zima, dzien wolny | szczyt 7-10, 15-21 | 0,5258 | 0,2411 | 0,7669 |
| | poza szczytem 10-15 | 0,4121 | 0,1476 | 0,5597 |
| | noc 21-7 | 0,6089 | 0,1346 | 0,7435 |
| Lato, dzien roboczy | szczyt 7-9, 17-21 | 0,8723 | 0,3496 | 1,2219 |
| | poza szczytem 9-17 | 0,3383 | 0,1230 | 0,4613 |
| | noc 21-7 | 0,6212 | 0,1346 | 0,7558 |
| Lato, dzien wolny | szczyt 7-9, 17-21 | 0,3526 | 0,1446 | 0,4972 |
| | poza szczytem 9-17 | 0,1390 | 0,0492 | 0,1882 |
| | noc 21-7 | 0,6212 | 0,1346 | 0,7558 |

Latem najtansze jest poludnie, a noc jest droga - odwrotnie niz w klasycznej taryfie
nocnej. Oplaty stale: sieciowa 13,36, abonament 5,61, handlowa 29,50 zl/mies. Cena
odsprzedazy energii (0,35 zl/kWh) i emisyjnosc (0,65 kg CO2/kWh) nie wynikaja z cennika -
to stale przyblizenia, przyjete tak samo we wszystkich taryfach.

### PGE G12w

Energia wg Taryfy PGE Obrot dla grup G 2026, dystrybucja wg Taryfy PGE Dystrybucja 2026.
W dni robocze strefa nocna obejmuje 22-6 oraz zima 13-15, a latem 15-17; soboty, niedziele
i swieta sa w calosci w strefie nocnej.

| Strefa | Energia | Dystrybucja | Razem |
| --- | --- | --- | --- |
| dzienna | 0,7221 | 0,5260 | 1,2481 |
| nocna (z dniami wolnymi) | 0,5271 | 0,1039 | 0,6310 |

Oplaty stale: sieciowa 18,43, abonament 5,54 zl/mies., brak oplaty handlowej.

### Enea EneoPewnosc G13active

Energia wg cennika EneoPewnosc, dystrybucja wg stawek brutto Enea Operator na
1.10-31.12.2026. Godziny stref zmieniaja sie co miesiac i sa wspolne dla wszystkich dni
tygodnia:

| Miesiac | Zalecany pobor | Pozostale godziny | Zalecane ograniczanie |
| --- | --- | --- | --- |
| styczen | 23-6 | 6-7, 10-15, 20-23 | 7-10, 15-20 |
| luty | 23-6 | 6-7, 9-16, 21-23 | 7-9, 16-21 |
| marzec | 10-16 | 9-10, 23-6 | 6-9, 16-23 |
| kwiecien | 10-16 | 9-10, 16-18, 23-6 | 6-9, 18-23 |
| maj-sierpien | 9-17 | 17-18, 23-6 | 6-9, 18-23 |
| wrzesien | 10-16 | 9-10, 16-17, 23-6 | 6-9, 17-23 |
| pazdziernik | 10-16 | 9-10, 23-7 | 7-9, 16-23 |
| listopad | 23-6 | 6-7, 9-14, 21-23 | 7-9, 14-21 |
| grudzien | 23-6 | 6-7, 10-13, 20-23 | 7-10, 13-20 |

| Strefa | Energia | Dystrybucja | Razem |
| --- | --- | --- | --- |
| zalecany pobor | 0,3410 | 0,0898 | 0,4308 |
| pozostale godziny | 0,6089 | 0,3021 | 0,9110 |
| zalecane ograniczanie | 0,7915 | 0,3729 | 1,1644 |

Oplaty stale: sieciowa 17,91 zl/mies., abonament 0 zl (od 1.10.2026), handlowa 19,61
zl/mies. z e-faktura. Oferta obowiazuje do 31.12.2026; dla innych okresow symulacja
przyjmuje te same stawki.

### Energa G12r (Ekonomiczna Dolina)

Energia wg Taryfy ENERGA-OBROT dla grup G od 1.01.2026, dystrybucja wg stawek brutto
Energa-Operator od 1.02.2026. Ten sam podzial doby przez caly rok i we wszystkie dni:
strefa pozaszczytowa 22-7 i 13-16, szczytowa 7-13 i 16-22.

| Strefa | Energia | Dystrybucja | Razem |
| --- | --- | --- | --- |
| szczytowa | 0,8262 | 0,4477 | 1,2739 |
| pozaszczytowa | 0,3772 | 0,1081 | 0,4853 |

Oplaty stale: sieciowa 24,81, abonament 5,71 zl/mies., brak oplaty handlowej.

### Format definicji taryfy

Wszystkie pliki taryf maja ten sam uklad (`TariffDefinition`):

| Pole | Zawartosc |
| --- | --- |
| `id`, `name`, `description` | identyfikator, nazwa i opis oferty |
| `valid_from`, `sources` | data, od ktorej obowiazuja stawki, i dokumenty zrodlowe (informacyjnie) |
| `currency`, `prices_include_vat` | waluta i informacja, ze ceny sa brutto |
| `co2_intensity_kg_per_kwh`, `feed_in_price_pln_per_kwh` | emisyjnosc i cena odsprzedazy energii |
| `fixed_fees` | oplaty stale miesieczne: `network_fixed_monthly`, `subscription_monthly`, `trade_monthly` |
| `zones` | strefy taryfy z nazwami sprzedawcy |
| `price_sets` | cenniki: dla kazdej strefy jedna cena energii (`energy`) i jedna stawka dystrybucji (`distribution`) |
| `schedule` | reguly: miesiace (`months`), dni (`days`: `workday`, `holiday`, `all`), cennik (`price_set`) i godziny stref (`hours`) |

Godziny stref sa zapisane przedzialami jak w cennikach: `"10-15"` to godziny 10:00-15:00,
`"22-6"` przechodzi przez polnoc, `"0-24"` to cala doba. TAURON ma cztery cenniki i cztery
reguly (zima/lato x dzien roboczy/wolny), PGE - jeden cennik i trzy reguly (dni wolne w
calosci w strefie nocnej), Enea - jeden cennik i dziewiec regul miesiecznych, Energa - jeden
cennik i jedna regule na caly rok. Sezon w krzywej cen (lato kwiecien-wrzesien) jest tylko
informacja dla interfejsu; o cenach decyduje harmonogram.

Zmiana ceny to zmiana jednej liczby: stawki strefy w `price_sets` albo oplaty w
`fixed_fees`. Przy wczytaniu pliku sprawdzane jest, ze:

- godziny kazdej reguly pokrywaja cala dobe i sie nie nakladaja,
- kazdy miesiac i rodzaj dnia ma dokladnie jedna regule,
- regula wskazuje istniejacy cennik, a cennik ma stawki wszystkich stref reguly,
- kazda strefa z harmonogramu ma nazwe w `zones` (i odwrotnie),
- ceny i oplaty nie sa ujemne.

Blad w pliku zatrzymuje uruchomienie z komunikatem wskazujacym regule i godziny.
`GET /api/tariffs/{tariff_id}` zwraca definicje w tym samym formacie, w jakim jest zapisana
w pliku.

Identyfikatory stref sa wspolne dla wszystkich taryf: `day_peak` to strefa najdrozsza dnia
roboczego, a `night` i `day_offpeak` - strefy tansze. Dzieki temu wskaznik "udzial tanich
stref" ma w kazdej taryfie to samo znaczenie (energia pobrana poza strefa najdrozsza).
Odwzorowanie: PGE - dzienna `day_peak`, nocna `night`; Energa - szczytowa `day_peak`,
pozaszczytowa `day_offpeak`; Enea - zalecane ograniczanie `day_peak`, pozostale godziny
`day_offpeak`, zalecany pobor `night`.

Planer nie korzysta z nazw ani godzin stref - decyduje wylacznie na podstawie krzywej cen
calkowitych w horyzoncie (najtansze okna, percentyle, plan magazynu), wiec ten sam algorytm
dziala bez zmian w kazdej taryfie.

Koszt kroku symulacji:

```
koszt = E_pobrana * (cena_energii + stawka_dystrybucyjna) - E_oddana * cena_odsprzedazy
```

Oplaty stale sa doliczane proporcjonalnie do dlugosci okna symulacji, dzieki czemu koszt
tygodnia mozna ekstrapolowac na miesiac i rok. Metryka rozliczeniowa raportu to **cena
srednia wazona** poborem: suma kosztu energii i dystrybucji podzielona przez pobrana energie.

## Planer regulowy

Strategia `optimized` (`control/rule_based.py`) przelicza plan co godzine w schemacie
rolling horizon, na podstawie krzywej cen i prognozy pogody na 36 godzin. Decyzje, ktorych
wykonanie juz sie zaczelo, nie sa cofane.

- **Cykle AGD** - dla kazdego zgloszenia wybierany jest najtanszy start (kandydaci co
  5 minut, koszt liczony na siatce minutowej), przy ktorym cykl skonczy sie przed terminem,
  a suma mocy nie przekroczy mocy przylacza. Zaplanowany cykl rezerwuje swoj profil mocy w
  tabeli rezerwacji; urzadzenie zalezne (suszarka) dostaje start po koncu nadrzednego, a
  termin nadrzednego jest skracany tak, by zalezne zdazylo. Urzadzenia `prefer_absent`
  (odkurzacz) dostaja kare za start pod obecnosc domownikow.
- **Ladowanie** - wybierane sa najtansze godziny do pokrycia potrzebnej energii; w godzinie,
  w ktorej przylacze jest czesciowo zajete, liczy sie tylko moc, ktora zostala.
- **Bufory cieplne** - cena biezaca jest tania, gdy lezy ponizej 35. percentyla krzywej, a w
  ciagu 5 godzin bedzie o 15% wyzsza (przegrzewanie budynku, podgrzanie CWU na zapas), i
  droga, gdy przekracza 70. percentyl, a w ciagu 5 godzin bedzie o 10% nizsza (obnizenie
  nastawy). Przegrzewanie wymaga zapasu mocy pompy ciepla (80%) i jej pracy w ostatnich
  6 godzinach; latem analogicznie dziala wychladzanie klimatyzacja.
- **Magazyn energii** - plan stanu naladowania na caly horyzont, liczony programowaniem
  dynamicznym (`control/battery_plan.py`, opis nizej).

### Plan magazynu energii

Wczesniejsza wersja ladowala magazyn z sieci ponizej 25. percentyla cen i rozladowywala go
tylko powyzej 75. percentyla. W domu z PV latem dawalo to wynik gorszy niz zwykla
autokonsumpcja: magazyn trzymal energie "na szczyt" zamiast pokryc noc, dokupowal energie z
sieci, a nastepnego dnia nie mial miejsca na nadwyzke PV, ktora trafiala do sieci po
0,35 zl/kWh.

Obecny plan minimalizuje koszt wymiany z siecia na horyzoncie prognozy:

```
min  suma_t c_t(n_t + b_t)
c_t(g) = g * cena_zakupu_t    dla g >= 0
c_t(g) = g * cena_oddania     dla g < 0
```

`n_t` to prognozowany bilans domu w godzinie `t`: tabela rezerwacji (odbiorniki
nieprzesuwalne, zaplanowane cykle AGD i ladowanie) minus prognoza PV z tej samej prognozy
pogody. `b_t` to moc magazynu po stronie instalacji; ograniczenia to pojemnosc i minimalny
stan naladowania, moc ladowania i rozladowania, sprawnosc w obie strony, moc przylacza przy
ladowaniu z sieci oraz brak oddawania energii z magazynu do sieci (falownik pokrywa tylko
zuzycie domu). Stan naladowania jest dyskretyzowany na 20 przedzialow, a funkcja wartosci
liczona wstecz od konca horyzontu; energia pozostala na koniec jest wyceniona po najnizszej
cenie horyzontu, wiec plan nie kupuje energii na zapas poza prognoze. Przy rownym koszcie
wygrywa zwykla autokonsumpcja.

Wykonywana jest tylko decyzja biezacej godziny: ladowanie z sieci do zadanego stanu,
pokrywanie zuzycia (ewentualnie tylko do zadanego stanu) albo wstrzymanie rozladowania.
Nadwyzka z PV jest przyjmowana zawsze. Co godzine plan powstaje od nowa z aktualnym stanem
naladowania, wiec bledy prognozy nie kumuluja sie.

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

### Pasmo komfortu wybrane przed przebiegiem

Pasmo budynku (np. 20-24 C dla domu) mozna przed przebiegiem zastapic wlasnym
(`comfort_min_c`, `comfort_max_c`; 16-28 C, co najmniej 2 K - tyle wymaga histereza pompy
ciepla z zapasem). Pasmo dziala identycznie w obu porownywanych przebiegach, bo modyfikuje
budynek, a nie strategie. Nastawy budynku sa przenoszone do nowego pasma
(`BuildingConfig.with_comfort_band`):

| Wielkosc | Przeliczenie |
| --- | --- |
| Nastawa bazowa, przegrzewania i obnizenia, temperatura poczatkowa | zachowuja polozenie wzgledem granic pasma: `T' = min' + (T - min) * (max' - min') / (max - min)` |
| Gorna granica letnia | przesuwa sie razem z gorna granica (zachowuje rozszerzenie adaptacyjne) |
| Nastawa chlodzenia i wychladzania | przesuwaja sie razem z gorna granica, w granicach `[min', max'_lato]` |

Dla domu i pasma 22-26 C nastawa bazowa wynosi wiec 23,5 C, obnizenie 22,8 C, a
przegrzewanie 25 C. Wezsze pasmo zostawia strategii mniej miejsca na prace na bezwladnosci
cieplnej, wiec oszczednosc zalezy od wybranego pasma - raport zapisuje pasmo, w ktorym
liczono przebieg.

Dla cieplej wody dopuszczalny jest udzial do 2% czasu poboru ponizej progu. W rozdzielczosci
minutowej krotki spadek na koncu dlugiego poboru jest wlasciwoscia zasobnika, a nie skutkiem
decyzji sterowania, i nie moze uniewazniac calego przebiegu. Terminy pozostaja bez tolerancji.
