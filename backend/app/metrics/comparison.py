"""Porownanie przebiegu bazowego z zoptymalizowanym.

Oba przebiegi musza pochodzic z tego samego scenariusza, taryfy i ziarna - tylko
wtedy jedyna roznica miedzy nimi jest strategia sterowania, a przypisanie
oszczednosci optymalizacji jest uprawnione. Raport sam sprawdza te warunki i
oznacza wynik jako niewiarygodny, jesli ktorys z nich nie jest spelniony.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.metrics.comfort import DHW_UNMET_DRAW_TOLERANCE
from app.metrics.report import DAYS_IN_MONTH, DAYS_IN_YEAR, RunReport

#: Powyzej tej roznicy zuzycia energii oszczednosc przestaje wynikac z samego
#: przesuniecia obciazen i wynik wymaga komentarza.
ENERGY_DELTA_WARNING = 0.05


class ComparisonSavings(BaseModel):
    """Roznice miedzy scenariuszem bazowym a zoptymalizowanym."""

    cost_saving_pln: float
    cost_saving_percent: float
    variable_saving_pln: float
    variable_saving_percent: float
    price_reduction_pln_per_kwh: float
    price_reduction_percent: float
    energy_delta_kwh: float
    energy_delta_percent: float
    peak_delta_kw: float
    co2_saving_kg: float
    low_price_zone_share_delta: float
    monthly_saving_pln: float
    annual_saving_pln: float


class ComparisonReport(BaseModel):
    """Zestawienie obu przebiegow wraz z ocena wiarygodnosci porownania."""

    comparison_id: str
    scenario_id: str
    tariff_id: str
    tariff_name: str
    start: datetime
    days: float
    seed: int
    baseline: RunReport
    optimized: RunReport
    savings: ComparisonSavings
    comparable: bool
    notes: list[str] = []


def build_comparison(
    baseline: RunReport,
    optimized: RunReport,
    comparison_id: str | None = None,
) -> ComparisonReport:
    """Liczy oszczednosci i weryfikuje, czy porownanie jest uczciwe."""
    cost_saving = baseline.cost.total_pln - optimized.cost.total_pln
    variable_saving = baseline.cost.variable_pln - optimized.cost.variable_pln
    price_reduction = (
        baseline.weighted_average_price_pln_per_kwh - optimized.weighted_average_price_pln_per_kwh
    )
    # Zuzycie budynku, a nie pobor z sieci - przy PV i magazynie pobor zmienia sie
    # takze wtedy, gdy dom zuzywa tyle samo energii.
    energy_delta = optimized.energy.consumption_kwh - baseline.energy.consumption_kwh
    days = max(optimized.days, 1e-9)
    # Przy PV rachunek netto bywa bliski zera lub ujemny i procent od niego traci sens,
    # dlatego odniesieniem sa koszty zakupu energii i oplaty stale przed odjeciem
    # przychodu z oddania. Bez PV obie wartosci sa rowne.
    purchase_cost = baseline.cost.total_pln + baseline.cost.export_revenue_pln

    savings = ComparisonSavings(
        cost_saving_pln=round(cost_saving, 4),
        cost_saving_percent=_percent(cost_saving, purchase_cost),
        variable_saving_pln=round(variable_saving, 4),
        variable_saving_percent=_percent(variable_saving, baseline.cost.variable_pln),
        price_reduction_pln_per_kwh=round(price_reduction, 6),
        price_reduction_percent=_percent(
            price_reduction, baseline.weighted_average_price_pln_per_kwh
        ),
        energy_delta_kwh=round(energy_delta, 4),
        energy_delta_percent=_percent(energy_delta, baseline.energy.consumption_kwh),
        peak_delta_kw=round(optimized.peak_grid_import_kw - baseline.peak_grid_import_kw, 4),
        co2_saving_kg=round(baseline.co2_kg - optimized.co2_kg, 4),
        low_price_zone_share_delta=round(
            optimized.low_price_zone_share - baseline.low_price_zone_share, 4
        ),
        monthly_saving_pln=round(cost_saving / days * DAYS_IN_MONTH, 2),
        annual_saving_pln=round(cost_saving / days * DAYS_IN_YEAR, 2),
    )

    notes = _build_notes(baseline, optimized, savings)
    comparable = _is_comparable(baseline, optimized)

    return ComparisonReport(
        comparison_id=comparison_id or uuid.uuid4().hex,
        scenario_id=optimized.scenario_id,
        tariff_id=optimized.tariff_id,
        tariff_name=optimized.tariff_name,
        start=optimized.start,
        days=optimized.days,
        seed=optimized.seed,
        baseline=baseline,
        optimized=optimized,
        savings=savings,
        comparable=comparable,
        notes=notes,
    )


def _is_comparable(baseline: RunReport, optimized: RunReport) -> bool:
    same_inputs = (
        baseline.scenario_id == optimized.scenario_id
        and baseline.tariff_id == optimized.tariff_id
        and baseline.seed == optimized.seed
        and baseline.start == optimized.start
        and abs(baseline.days - optimized.days) < 1e-9
    )
    return same_inputs and optimized.comfort.is_acceptable and baseline.comfort.is_acceptable


def _build_notes(
    baseline: RunReport, optimized: RunReport, savings: ComparisonSavings
) -> list[str]:
    notes: list[str] = []

    if baseline.scenario_id != optimized.scenario_id or baseline.seed != optimized.seed:
        notes.append(
            "Przebiegi roznia sie danymi wejsciowymi - oszczednosci nie mozna przypisac "
            "wylacznie strategii sterowania."
        )

    if optimized.comfort.hard_constraint_violations > 0:
        notes.append(
            f"Scenariusz zoptymalizowany naruszyl {optimized.comfort.hard_constraint_violations} "
            "termin(ow) - oszczednosc jest zawyzona."
        )
    if baseline.comfort.hard_constraint_violations > 0:
        notes.append(
            f"Scenariusz bazowy naruszyl {baseline.comfort.hard_constraint_violations} "
            "termin(ow) - warto sprawdzic konfiguracje scenariusza."
        )

    if abs(savings.energy_delta_percent) > ENERGY_DELTA_WARNING * 100.0:
        notes.append(
            f"Zuzycie energii rozni sie o {savings.energy_delta_percent:.1f}% - oszczednosc "
            "nie wynika wylacznie z przesuniecia obciazen w czasie."
        )

    unfinished_delta = (
        optimized.comfort.unfinished_appliance_cycles - baseline.comfort.unfinished_appliance_cycles
    )
    if unfinished_delta != 0:
        notes.append(
            f"Na koniec horyzontu scenariusz zoptymalizowany ma {unfinished_delta:+d} "
            "niezakonczonych cykli AGD - to efekt brzegowy okna symulacji, ktory nalezy "
            "uwzglednic przy interpretacji roznicy zuzycia energii."
        )

    for name, report in (("bazowy", baseline), ("zoptymalizowany", optimized)):
        if report.comfort.dhw_unmet_draw_ratio > DHW_UNMET_DRAW_TOLERANCE:
            notes.append(
                f"Scenariusz {name}: cieplej wody brakowalo w "
                f"{report.comfort.dhw_unmet_draw_ratio * 100.0:.1f}% czasu poboru - "
                "zasobnik jest zbyt maly dla przyjetego profilu rozbioru."
            )

    if optimized.curtailed_energy_kwh > 0.1:
        notes.append(
            f"Uklad zarzadzania moca ograniczyl ladowanie o "
            f"{optimized.curtailed_energy_kwh:.2f} kWh, zeby utrzymac moc umowna przylacza."
        )

    if savings.peak_delta_kw > 0.5:
        notes.append(
            f"Optymalizacja podniosla moc szczytowa o {savings.peak_delta_kw:.2f} kW - "
            "koncentracja obciazen w tanich godzinach."
        )

    if optimized.grid_limit_exceedance_steps > 0:
        notes.append(
            f"Przekroczono limit mocy przylacza w {optimized.grid_limit_exceedance_steps} "
            "krokach symulacji."
        )

    if optimized.comfort.total_discomfort_minutes > baseline.comfort.total_discomfort_minutes:
        delta = (
            optimized.comfort.total_discomfort_minutes - baseline.comfort.total_discomfort_minutes
        )
        notes.append(f"Optymalizacja wydluzyla czas poza pasmem komfortu o {delta:.0f} min.")

    return notes


def _percent(delta: float, reference: float) -> float:
    """Zmiana w procentach wartosci odniesienia.

    Dzielenie przez wartosc bezwzgledna zachowuje znak przy ujemnym odniesieniu:
    strata pozostaje ujemna.
    """
    if abs(reference) < 1e-12:
        return 0.0
    return round(delta / abs(reference) * 100.0, 3)
