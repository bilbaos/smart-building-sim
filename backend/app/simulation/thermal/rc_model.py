"""Model termiczny budynku w ujeciu RC (jedna pojemnosc, jeden opor).

Bilans energii w kroku czasowym:

    C * dT/dt = Q_hvac + Q_solar + Q_internal - UA * (T_wewn - T_zewn)

gdzie ``C`` to zastepcza pojemnosc cieplna budynku (kWh/K), a ``UA`` sumaryczny
wspolczynnik strat przez przegrody i wentylacje (kW/K). Stala czasowa budynku
``C/UA`` wynosi kilkadziesiat godzin, co jest fizyczna podstawa strategii
przegrzewania (preheating): energie mozna kupic w tanich godzinach i "przechowac"
w masie budynku.
"""

from __future__ import annotations

from dataclasses import dataclass

MIN_TEMPERATURE_C = -20.0
MAX_TEMPERATURE_C = 45.0


@dataclass
class BuildingThermalModel:
    """Stan cieplny budynku wraz z parametrami RC."""

    thermal_capacity_kwh_per_k: float
    heat_loss_kw_per_k: float
    ventilation_kw_per_k: float = 0.0
    indoor_temp_c: float = 21.0

    @property
    def total_ua_kw_per_k(self) -> float:
        return self.heat_loss_kw_per_k + self.ventilation_kw_per_k

    @property
    def time_constant_hours(self) -> float:
        ua = self.total_ua_kw_per_k
        if ua <= 0.0:
            return float("inf")
        return self.thermal_capacity_kwh_per_k / ua

    def loss_kw(self, outdoor_temp_c: float, indoor_temp_c: float | None = None) -> float:
        """Chwilowa moc strat cieplnych (dodatnia, gdy budynek traci cieplo)."""
        indoor = self.indoor_temp_c if indoor_temp_c is None else indoor_temp_c
        return self.total_ua_kw_per_k * (indoor - outdoor_temp_c)

    def predict(
        self,
        *,
        indoor_temp_c: float,
        outdoor_temp_c: float,
        hvac_thermal_kw: float,
        solar_gain_kw: float,
        internal_gain_kw: float,
        hours: float,
    ) -> float:
        """Temperatura po kroku czasowym bez modyfikacji stanu - uzywane przez planer."""
        net_kw = (
            hvac_thermal_kw
            + solar_gain_kw
            + internal_gain_kw
            - self.total_ua_kw_per_k * (indoor_temp_c - outdoor_temp_c)
        )
        delta = net_kw * hours / max(self.thermal_capacity_kwh_per_k, 1e-6)
        return _clamp(indoor_temp_c + delta)

    def step(
        self,
        *,
        outdoor_temp_c: float,
        hvac_thermal_kw: float,
        solar_gain_kw: float,
        internal_gain_kw: float,
        hours: float,
    ) -> float:
        """Wykonuje jeden krok calkowania i zwraca nowa temperature wewnetrzna."""
        self.indoor_temp_c = self.predict(
            indoor_temp_c=self.indoor_temp_c,
            outdoor_temp_c=outdoor_temp_c,
            hvac_thermal_kw=hvac_thermal_kw,
            solar_gain_kw=solar_gain_kw,
            internal_gain_kw=internal_gain_kw,
            hours=hours,
        )
        return self.indoor_temp_c

    def energy_to_reach(self, target_temp_c: float) -> float:
        """Energia cieplna potrzebna do zmiany temperatury do zadanej wartosci (kWh)."""
        return (target_temp_c - self.indoor_temp_c) * self.thermal_capacity_kwh_per_k


def _clamp(value: float) -> float:
    return max(MIN_TEMPERATURE_C, min(MAX_TEMPERATURE_C, value))
