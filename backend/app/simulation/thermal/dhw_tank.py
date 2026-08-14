"""Model zasobnika cieplej wody uzytkowej.

Zasobnik jest w praktyce magazynem energii: mozna go naladowac w tanich godzinach
i rozladowac w drogich, o ile temperatura wody na wyplywie nie spadnie ponizej progu
komfortu.

Model jest wielowezlowy, bo w tym zastosowaniu stratyfikacja decyduje o wyniku.
W modelu jednowezlowym (idealne mieszanie) pobor 56 l na kapiel obniza temperature
calego zasobnika 250 l o ponad 9 K, wiec juz pierwsza kapiel konczy sie pozornym
naruszeniem komfortu - a w rzeczywistym zasobniku cieplejsza woda pozostaje pod
pokrywa i wyplyw utrzymuje temperature nastawy niemal do wyczerpania zapasu.

Zasobnik jest dzielony na warstwy o rownej objetosci, numerowane od gory:

* wyplyw do baterii zabiera wode z warstwy najwyzszej, a pobor przesuwa cala kolumne
  w gore (przeplyw tlokowy); od spodu doplywa woda zimna,
* wymiennik pompy ciepla pracuje w warstwie najnizszej,
* niestabilna stratyfikacja (warstwa dolna cieplejsza od gornej) jest usuwana przez
  wyporne mieszanie, a miedzy warstwami dziala przenikanie ciepla.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import fmean

# Cieplo wlasciwe wody: 4,186 kJ/(kg*K) = 0,0011628 kWh/(l*K)
WATER_HEAT_CAPACITY_KWH_PER_L_K = 4.186 / 3600.0
MAX_TANK_TEMPERATURE_C = 85.0
#: Maksymalna porcja poboru liczona jako udzial objetosci warstwy. Stale podzielenie
#: poboru na male porcje sprawia, ze wynik nie zalezy od dlugosci kroku calkowania.
DRAW_CHUNK_RATIO = 0.1


@dataclass
class WaterTankModel:
    """Wielowezlowy model zasobnika CWU ze stratyfikacja."""

    volume_l: float = 250.0
    #: Temperatura poczatkowa wszystkich warstw.
    temp_c: float = 50.0
    cold_inlet_temp_c: float = 10.0
    standing_loss_w_per_k: float = 1.8
    #: Liczba warstw. Cztery wystarczaja, by odwzorowac kolejne kapiele bez mieszania.
    node_count: int = 4
    #: Przenikanie ciepla miedzy sasiednimi warstwami przy stabilnej stratyfikacji.
    interface_loss_w_per_k: float = 8.0

    #: Temperatury warstw, poczawszy od najwyzszej (tej z wyplywem).
    temps_c: list[float] = field(init=False)

    def __post_init__(self) -> None:
        if self.node_count < 1:
            raise ValueError("node_count musi byc dodatnie")
        self.temps_c = [self.temp_c] * self.node_count

    # ------------------------------------------------------------------
    # Objetosci i pojemnosci
    # ------------------------------------------------------------------
    @property
    def node_volume_l(self) -> float:
        return self.volume_l / self.node_count

    @property
    def node_capacity_kwh_per_k(self) -> float:
        return self.node_volume_l * WATER_HEAT_CAPACITY_KWH_PER_L_K

    @property
    def heat_capacity_kwh_per_k(self) -> float:
        return self.volume_l * WATER_HEAT_CAPACITY_KWH_PER_L_K

    @property
    def tap_temp_c(self) -> float:
        """Temperatura wody na wyplywie - decyduje o komforcie uzytkownika."""
        return self.temps_c[0]

    @property
    def bottom_temp_c(self) -> float:
        """Temperatura warstwy dolnej, w ktorej pracuje wymiennik."""
        return self.temps_c[-1]

    @property
    def mean_temp_c(self) -> float:
        """Srednia objetosciowa - odpowiada wskazaniu czujnika sterownika."""
        return fmean(self.temps_c)

    @property
    def stored_kwh(self) -> float:
        """Energia uzyteczna zgromadzona wzgledem temperatury wody zimnej."""
        return max(
            0.0,
            (self.mean_temp_c - self.cold_inlet_temp_c) * self.heat_capacity_kwh_per_k,
        )

    # ------------------------------------------------------------------
    # Bilans
    # ------------------------------------------------------------------
    def standing_loss_kw(self, ambient_temp_c: float) -> float:
        """Straty postojowe calego zasobnika do pomieszczenia."""
        return self.standing_loss_w_per_k * (self.mean_temp_c - ambient_temp_c) / 1000.0

    def draw_energy_kwh(self, liters: float) -> float:
        """Energia oddana z zasobnika przy poborze ``liters`` wody z warstwy gornej."""
        return (
            max(0.0, liters)
            * WATER_HEAT_CAPACITY_KWH_PER_L_K
            * (self.tap_temp_c - self.cold_inlet_temp_c)
        )

    def energy_to_reach(self, target_temp_c: float) -> float:
        """Energia potrzebna do podniesienia calego zasobnika do zadanej temperatury."""
        return (target_temp_c - self.mean_temp_c) * self.heat_capacity_kwh_per_k

    def step(
        self,
        *,
        heat_input_kw: float,
        draw_l_per_min: float,
        ambient_temp_c: float,
        hours: float,
    ) -> float:
        """Jeden krok calkowania; zwraca temperature wody na wyplywie."""
        self._apply_draw(max(0.0, draw_l_per_min) * hours * 60.0)
        self._apply_heat(heat_input_kw, hours)
        self._apply_conduction(hours)
        self._apply_standing_loss(ambient_temp_c, hours)
        # Mieszanie wyporne jest ostatnie, wiec zasobnik nigdy nie konczy kroku
        # z warstwa dolna cieplejsza od gornej.
        self._apply_buoyancy()
        self._clamp()
        return self.tap_temp_c

    def _apply_draw(self, liters: float) -> None:
        """Przeplyw tlokowy: pobor przesuwa kolumne wody w gore, od spodu wchodzi zimna.

        Pobor jest zawsze dzielony na porcje ulamka objetosci warstwy. Kazda warstwa
        zachowuje sie wtedy jak zbiornik z mieszaniem, a caly zasobnik jak kaskada takich
        zbiornikow - rozwiazanie standardowe dla modeli wielowezlowych. Staly rozmiar
        porcji sprawia, ze wynik nie zalezy od dlugosci kroku calkowania.
        """
        if liters <= 0.0:
            return
        node_volume = self.node_volume_l
        max_chunk = node_volume * DRAW_CHUNK_RATIO
        remaining = liters
        while remaining > 1e-9:
            chunk = min(remaining, max_chunk)
            weight = chunk / node_volume
            for index in range(self.node_count - 1):
                below = self.temps_c[index + 1]
                self.temps_c[index] = self.temps_c[index] * (1.0 - weight) + below * weight
            self.temps_c[-1] = self.temps_c[-1] * (1.0 - weight) + self.cold_inlet_temp_c * weight
            remaining -= chunk

    def _apply_heat(self, heat_input_kw: float, hours: float) -> None:
        """Wymiennik pompy ciepla pracuje w najnizszej warstwie zasobnika."""
        if heat_input_kw <= 0.0:
            return
        self.temps_c[-1] += heat_input_kw * hours / max(self.node_capacity_kwh_per_k, 1e-9)

    def _apply_buoyancy(self) -> None:
        """Cieplejsza woda unosi sie: odwrocona stratyfikacja nie utrzymuje sie.

        Warstwy naruszajace porzadek temperatur sa scalane w grupy i zastepowane wspolna
        srednia, dopoki profil nie jest nierosnacy od gory do dolu. Scalanie kolejnych
        naruszen w jednym przebiegu (algorytm PAVA) daje wynik dokladny i zachowuje energie,
        w odroznieniu od wielokrotnego usredniania sasiednich par.
        """
        groups: list[tuple[float, int]] = []
        for temperature in self.temps_c:
            groups.append((temperature, 1))
            while len(groups) >= 2 and groups[-1][0] > groups[-2][0]:
                lower_mean, lower_count = groups.pop()
                upper_mean, upper_count = groups.pop()
                count = upper_count + lower_count
                mixed = (upper_mean * upper_count + lower_mean * lower_count) / count
                groups.append((mixed, count))

        self.temps_c = [mean for mean, count in groups for _ in range(count)]

    def _apply_conduction(self, hours: float) -> None:
        """Przenikanie ciepla miedzy sasiednimi warstwami."""
        capacity = max(self.node_capacity_kwh_per_k, 1e-9)
        for index in range(self.node_count - 1):
            gradient_k = self.temps_c[index] - self.temps_c[index + 1]
            transfer_kwh = self.interface_loss_w_per_k * gradient_k / 1000.0 * hours
            self.temps_c[index] -= transfer_kwh / capacity
            self.temps_c[index + 1] += transfer_kwh / capacity

    def _apply_standing_loss(self, ambient_temp_c: float, hours: float) -> None:
        share = 1.0 / self.node_count
        capacity = max(self.node_capacity_kwh_per_k, 1e-9)
        for index, temperature in enumerate(self.temps_c):
            loss_kw = self.standing_loss_w_per_k * share * (temperature - ambient_temp_c) / 1000.0
            self.temps_c[index] = temperature - loss_kw * hours / capacity

    def _clamp(self) -> None:
        self.temps_c = [
            max(self.cold_inlet_temp_c, min(MAX_TANK_TEMPERATURE_C, temperature))
            for temperature in self.temps_c
        ]
