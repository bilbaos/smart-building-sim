# Wymagania

## Cel systemu

System ma odpowiedziec na pytanie: **ile oszczedza gospodarstwo domowe, ktore steruje
odbiornikami swiadomie cen taryfy wielostrefowej, jesli nie wolno pogorszyc komfortu
domownikow.** Odpowiedz musi byc weryfikowalna, czyli oparta na porownaniu dwoch przebiegow
o identycznych danych wejsciowych i udokumentowanym poziomie uslugi.

Adresat: praca dyplomowa oraz demonstracja dzialania sterowania w czasie przyspieszonym.

## Wymagania funkcjonalne

### WF-1. Modelowanie budynku i urzadzen

| Nr | Wymaganie |
| --- | --- |
| WF-1.1 | System modeluje bilans cieplny budynku z uwzglednieniem strat, wentylacji, zyskow slonecznych i bytowych. |
| WF-1.2 | System modeluje ogrzewanie pompa ciepla o sprawnosci zaleznej od temperatury zewnetrznej, ogrzewanie miejskie (stala temperatura zima, bez poboru pradu) oraz chlodzenie klimatyzacja. |
| WF-1.3 | System modeluje zasobnik cieplej wody ze stratyfikacja, tak by temperatura wyplywu odpowiadala rzeczywistemu zachowaniu przy kolejnych kapielach. |
| WF-1.4 | System modeluje nieprzerywalne cykle AGD o stalej mocy wynikajacej z energii i czasu programu z etykiety energetycznej oraz zaleznosci miedzy urzadzeniami (suszarka po pralce). |
| WF-1.5 | System modeluje odbiorniki przerywalne (samochod elektryczny, gniazdka) z terminem dostarczenia energii. |
| WF-1.6 | System modeluje instalacje PV i magazyn energii, w tym oddanie nadwyzki do sieci. |
| WF-1.7 | Konfiguracja budynku jest danymi, nie kodem: budynek to typ, metraz, standard izolacji, liczba domownikow i urzadzenia z katalogu. Budynki wbudowane sa opisane plikami YAML, a uzytkownik tworzy wlasne w kreatorze. |
| WF-1.8 | Urzadzenia sa opisane wylacznie danymi z etykiety energetycznej UE, karty produktu, certyfikatu Keymark albo karty katalogowej; uzytkownik moze dodac do katalogu wlasne urzadzenie przez formularz kategorii. Wielkosci spoza dokumentow sa stalymi modelu oznaczonymi jako szacunek. |

### WF-2. Otoczenie

| Nr | Wymaganie |
| --- | --- |
| WF-2.1 | Dane pogodowe pochodza z zewnetrznego serwisu (Open-Meteo) i sa zapisywane w pamieci podrecznej. Planer korzysta z prognoz archiwalnych, a nie z pogody rzeczywistej. |
| WF-2.2 | Przy braku sieci system korzysta z generatora syntetycznego o tej samej strukturze danych. |
| WF-2.3 | Obecnosc domownikow, rozbior cieplej wody i zgloszenia uzytkownika sa generowane deterministycznie z ziarna. |
| WF-2.4 | Kalendarz rozroznia dni robocze i wolne (wraz ze swietami), bo taryfa stosuje inne stawki. |

### WF-3. Taryfa i rozliczenie

| Nr | Wymaganie |
| --- | --- |
| WF-3.1 | System obsluguje taryfe wielostrefowa z 24 stawkami godzinowymi w czterech zestawach sezon x typ dnia. |
| WF-3.2 | Koszt obejmuje energie, dystrybucje wedlug stref i oplaty stale liczone proporcjonalnie do dlugosci okresu. |
| WF-3.3 | System raportuje cene srednia wazona poborem jako metryke rozliczeniowa. |
| WF-3.4 | Rozliczenie odbywa sie w taryfie wybranej dla przebiegu: TAURON G13s "Tanie Godziny" (domyslna, punkt odniesienia), PGE G12w, Enea EneoPewnosc G13active albo Energa G12r. Wszystkie taryfy obejmuja te same skladniki rachunku (energia, zmienna i stala oplata sieciowa, abonament, oplata handlowa), a oba przebiegi porownania sa rozliczane ta sama taryfa. |
| WF-3.5 | Definicje taryf sa danymi i mozna je podmienic bez zmiany kodu. |
| WF-3.6 | Administrator zmienia ceny taryfy w aplikacji; kazda zmiana tworzy nowa, niezmienna wersje cennika z data obowiazywania i uwaga. Przebiegi i porownania zapisuja wersje, z ktora je policzono, a jej stawki mozna odczytac takze po kolejnych zmianach. |

### WF-4. Sterowanie

| Nr | Wymaganie |
| --- | --- |
| WF-4.1 | System udostepnia strategie odniesienia bez optymalizacji (zadanie rusza natychmiast, nastawy stale). |
| WF-4.2 | System udostepnia strategie regulowa: przesuwanie cykli AGD i ladowania, praca na bezwladnosci cieplnej, plan magazynu energii uwzgledniajacy prognoze PV i cene oddania. |
| WF-4.3 | Strategia korzysta wylacznie z informacji dostepnych rzeczywistemu systemowi: prognozy na horyzont planowania i deklarowanego trybu zycia domownikow. |
| WF-4.4 | Raz podjeta decyzja nie jest cofana (zasada zobowiazania), co pozwala przesledzic uzasadnienie kazdej akcji. |

### WF-5. Porownanie i raportowanie

| Nr | Wymaganie |
| --- | --- |
| WF-5.1 | Oba przebiegi otrzymuja identyczne dane wejsciowe: pogode, obecnosc i zgloszenia. |
| WF-5.2 | Raport zawiera koszt w rozbiciu na skladniki, bilans energii, udzial stref tanich, moc szczytowa, slad weglowy i zuzycie w podziale na urzadzenia. |
| WF-5.3 | Raport zawiera komplet metryk komfortu, w tym naruszenia ograniczen twardych. |
| WF-5.4 | Porownanie liczy oszczednosc bezwzgledna i procentowa (wzgledem kosztow zakupu energii i oplat stalych scenariusza bazowego, przed odjeciem przychodu z oddania) oraz ekstrapolacje miesieczna i roczna. |
| WF-5.5 | Porownanie jest oznaczane jako nieporownywalne, gdy ktorykolwiek przebieg naruszyl ograniczenie twarde. |
| WF-5.6 | Porownanie generuje uwagi tekstowe wyjasniajace zjawiska, ktore moglyby prowadzic do bledniej interpretacji liczby oszczednosci. |
| WF-5.7 | Wyniki i szeregi czasowe mozna wyeksportowac do CSV i JSON - takze w sesji goscia. |

### WF-6. Interfejs i praca na zywo

| Nr | Wymaganie |
| --- | --- |
| WF-6.1 | Uzytkownik konfiguruje przebieg (scenariusz, data, dlugosc, ziarno, strategia, tryb) i widzi krzywa cen wybranej doby przed uruchomieniem. |
| WF-6.2 | Przebieg na zywo jest widoczny w postaci rzutu mieszkania z kafelkami urzadzen, wykresow mocy i temperatur oraz stanu urzadzen. |
| WF-6.3 | Uzytkownik moze zmieniac tempo symulacji i wydawac reczne polecenia urzadzeniom. |
| WF-6.4 | Wyniki porownania sa prezentowane obok siebie wraz z panelem oszczednosci i wykresami zestawiajacymi oba przebiegi. |
| WF-6.5 | Historia przebiegow i porownan jest dostepna z filtrowaniem, sortowaniem i eksportem. |
| WF-6.6 | Aplikacja dziala takze bez WebSocket - stan przebiegu mozna odpytywac przez HTTP. |
| WF-6.7 | Kreator budynku prowadzi w trzech krokach (dane budynku, urzadzenia z katalogu, podglad parametrow modelu) i blokuje zapis budynku, ktorego nie da sie zlozyc; zapisany budynek jest od razu dostepny w konfiguratorze przebiegu i oznaczony jako wlasny. |
| WF-6.8 | Przed uruchomieniem uzytkownik moze zmienic pasmo komfortu (dolna i gorna granice temperatury wewnetrznej) zamiast pasma budynku; nastawy budynku sa przenoszone do tego pasma, a raport podaje pasmo, w ktorym liczono przebieg. |

### WF-7. Konta i role

| Nr | Wymaganie |
| --- | --- |
| WF-7.1 | Uzytkownik zaklada konto (login i haslo spelniajace zasady sily), loguje sie i wylogowuje. Haslo jest przechowywane wylacznie jako skrot Argon2id. |
| WF-7.2 | "Kontynuuj jako gosc" daje pelna funkcjonalnosc symulacji bez konta. Dane goscia (urzadzenia, budynki, przebiegi, porownania) zyja tylko w pamieci sesji i nie trafiaja do bazy; gosc nie ma historii ani panelu administratora. |
| WF-7.3 | Uzytkownik widzi urzadzenia globalne i wlasne oraz 3 konfiguracje domyslne i wlasne; historia zawiera tylko jego przebiegi i porownania. Edytuje i usuwa wylacznie wlasne zasoby. |
| WF-7.4 | Cudze zasoby sa niedostepne takze przez API i przy zgadywaniu identyfikatorow: odpowiedz jest taka sama jak dla nieistniejacego zasobu (`404`). |
| WF-7.5 | Urzadzenie uzytkownika jest prywatne; uzytkownik moze zglosic je do katalogu globalnego (`private` -> `pending`), a administrator zatwierdza je (`approved`, globalne), odrzuca z uzasadnieniem (`rejected`) albo cofa zatwierdzenie. Urzadzenie dodane przez administratora jest globalne od razu. |
| WF-7.6 | Administrator widzi wszystkie urzadzenia z wlascicielami, wszystkie przebiegi i porownania oraz liste kont. Usuniecie konta usuwa prywatne dane i przebiegi uzytkownika, a zatwierdzone urzadzenia globalne zostaja. Administrator nie moze usunac wlasnego konta. |
| WF-7.7 | Interfejs pokazuje ekran logowania, rejestracji i wejscia jako gosc, a menu i akcje dopasowuje do roli (historia - konta, panel administratora - administrator). |

## Wymagania niefunkcjonalne

| Nr | Wymaganie | Sposob spelnienia |
| --- | --- | --- |
| WN-1 | **Powtarzalnosc.** Ten sam scenariusz z tym samym ziarnem daje identyczny wynik. | Jeden generator losowy o zadanym ziarnie, stala kolejnosc kroku symulacji, jednoznaczne rozstrzyganie remisow w planerach. |
| WN-2 | **Uczciwosc porownania.** Roznica kosztu wynika wylacznie ze strategii. | Wspolne dane wejsciowe wstrzykiwane do obu przebiegow; ochrona przylacza i sterowanie roletami dzialaja w obu scenariuszach. |
| WN-3 | **Wykonalnosc fizyczna.** Plan nie moze przekraczac mocy umownej przylacza. | Tabela rezerwacji mocy w planerze, ograniczanie odbiornikow przerywalnych w silniku. |
| WN-4 | **Rozdzielczosc czasowa.** Krok symulacji jednominutowy. | Metryki komfortu liczone w kazdym kroku; szereg czasowy zapisywany co 15 minut. |
| WN-5 | **Wydajnosc.** Tygodniowe porownanie przelicza sie w kilkanascie sekund. | Planowanie w schemacie rolling horizon z przeliczeniem co godzine. |
| WN-6 | **Rozdzielenie odpowiedzialnosci.** Silnik nie wie o optymalizacji, strategia nie wie o rozliczeniu. | Kontrakt `ControlStrategy` jako jedyny punkt styku. |
| WN-7 | **Jakosc kodu.** Kod przechodzi analize statyczna i kontrole typow. | `ruff check`, `ruff format`, `mypy` na kodzie backendu; ESLint i `tsc --noEmit` na frontendzie. |
| WN-8 | **Testowalnosc.** Kazda warstwa ma testy automatyczne. | 415 testow backendu (jednostkowe, integracyjne, API, WebSocket, kontrola dostepu i baza danych), testy jednostkowe i end-to-end frontendu. Szczegoly: [plan-testow.md](plan-testow.md). |
| WN-9 | **Praca offline.** System dziala bez dostepu do sieci. | Generator pogody syntetycznej, baza SQLite. |
| WN-10 | **Kontrolowany schemat bazy.** Schemat powstaje wylacznie z migracji, a zmiana struktury raportu nie wymaga migracji. | Alembic jako jedyne zrodlo schematu, test zgodnosci migracji z modelami ORM; raporty i szeregi czasowe jako dokumenty JSON obok kolumn skalarnych do listowania. |
| WN-11 | **Bezpieczenstwo kont.** Dostep jest kontrolowany po stronie serwera, a nie w interfejsie. | Jedna polityka dostepu (`auth/policy.py`) i filtr wlasciciela w kazdym zapytaniu; sesja w ciasteczku `HttpOnly` + `SameSite=Lax`, token CSRF zwiazany z sesja, limit prob logowania (`429`), Argon2id. |
| WN-12 | **Integralnosc danych.** Baza nie dopuszcza osieroconych ani sprzecznych rekordow. | Klucze obce z jawnymi regulami `ON DELETE`, ograniczenia unikalnosci i `CHECK` (zatwierdzone urzadzenie nie ma wlasciciela), indeksy pod filtrowanie po wlascicielu. |

## Kryteria akceptacji

| Nr | Kryterium |
| --- | --- |
| KA-1 | Dwa uruchomienia tego samego przebiegu daja identyczne liczniki i identyczny szereg czasowy. |
| KA-2 | W obu scenariuszach liczba niedotrzymanych terminow wynosi zero, a udzial czasu poboru cieplej wody ponizej progu komfortu nie przekracza 2%. |
| KA-3 | Moc szczytowa nie przekracza mocy umownej przylacza w zadnym kroku zadnego przebiegu. |
| KA-4 | Scenariusz zoptymalizowany ma nizszy koszt i nizsza cene srednia wazona oraz wyzszy udzial energii pobranej w strefach tanich. |
| KA-5 | Oszczednosc nie wynika z niewykonanej pracy: liczba cykli zakonczonych i trwajacych na koniec horyzontu jest nie mniejsza niz w scenariuszu bazowym, a energia niedostarczona do ladowania wynosi zero. |
| KA-6 | Bilans energii zgadza sie z rozliczeniem kosztu, a suma energii przypisanej strefom taryfowym rowna sie energii pobranej. |
| KA-7 | Zestaw testow, analiza statyczna i kontrola typow przechodza bez bledow. |

## Poza zakresem

- Sterowanie rzeczywista instalacja (system jest symulatorem, nie sterownikiem).
- Optymalizacja stochastyczna uwzgledniajaca niepewnosc prognozy pogody i zachowan.
- Rozliczenia prosumenckie w pelnym modelu net-billing z indeksami rynkowymi (przyjeto stala cene odsprzedazy).
- Odzyskiwanie hasla przez e-mail, logowanie zewnetrznymi dostawcami (OAuth) i uwierzytelnianie dwuskladnikowe.
