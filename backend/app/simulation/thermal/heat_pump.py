"""Sprawnosc pompy ciepla.

COP wyznaczany jest jako ulamek sprawnosci obiegu Carnota miedzy temperatura
zasilania instalacji a temperatura zrodla dolnego (powietrza zewnetrznego):

    COP = eta * T_zasilania / (T_zasilania - T_zewn)      [temperatury w kelwinach]

Wspolczynnik ``eta`` rzedu 0,40-0,50 dobrze odwzorowuje nowoczesne pompy
powietrze-woda. Zaleznosc COP od temperatury zewnetrznej jest istotna dla
optymalizacji: przegrzewanie w chlodnej nocy jest mniej efektywne niz w cieplejsze
popoludnie, wiec planer musi wazyc cene energii i biezaca sprawnosc.
"""

from __future__ import annotations

from dataclasses import dataclass

KELVIN_OFFSET = 273.15
MIN_TEMPERATURE_LIFT_K = 5.0


@dataclass(frozen=True)
class HeatPumpPerformance:
    """Charakterystyka sprawnosci pompy ciepla."""

    supply_temp_c: float = 35.0
    carnot_efficiency: float = 0.45
    cop_min: float = 1.8
    cop_max: float = 5.0

    def cop(self, outdoor_temp_c: float) -> float:
        supply_k = self.supply_temp_c + KELVIN_OFFSET
        lift = max(self.supply_temp_c - outdoor_temp_c, MIN_TEMPERATURE_LIFT_K)
        ideal = supply_k / lift
        return max(self.cop_min, min(self.cop_max, self.carnot_efficiency * ideal))

    def electrical_power_kw(self, thermal_kw: float, outdoor_temp_c: float) -> float:
        """Pobor mocy elektrycznej dla zadanej mocy cieplnej."""
        if thermal_kw <= 0.0:
            return 0.0
        return thermal_kw / self.cop(outdoor_temp_c)

    def thermal_power_kw(self, electrical_kw: float, outdoor_temp_c: float) -> float:
        return max(0.0, electrical_kw) * self.cop(outdoor_temp_c)

    def with_supply_temp(self, supply_temp_c: float) -> HeatPumpPerformance:
        """Kopia charakterystyki dla innej temperatury zasilania (np. tryb CWU)."""
        return HeatPumpPerformance(
            supply_temp_c=supply_temp_c,
            carnot_efficiency=self.carnot_efficiency,
            cop_min=self.cop_min,
            cop_max=self.cop_max,
        )
