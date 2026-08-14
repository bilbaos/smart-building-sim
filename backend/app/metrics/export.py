"""Eksport wynikow do formatow nadajacych sie do dalszej obrobki.

Szeregi czasowe i raporty trafiaja do plikow CSV, ktore mozna bezposrednio wczytac
do arkusza lub skryptu rysujacego wykresy do pracy dyplomowej.
"""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING

from app.metrics.comparison import ComparisonReport
from app.metrics.report import RunReport

if TYPE_CHECKING:
    from app.simulation.runner import TickSample

SAMPLE_COLUMNS = [
    "timestamp",
    "load_kw",
    "generation_kw",
    "storage_kw",
    "grid_import_kw",
    "grid_export_kw",
    "price_energy",
    "price_distribution",
    "price_total",
    "zone",
    "step_cost_pln",
    "cumulative_cost_pln",
    "cumulative_import_kwh",
    "cumulative_export_kwh",
    "indoor_temp_c",
    "outdoor_temp_c",
    "dhw_temp_c",
    "irradiance_w_m2",
    "occupants_home",
]


def samples_to_csv(samples: list[TickSample]) -> str:
    """Szereg czasowy z kolumnami mocy poszczegolnych urzadzen."""
    device_ids = sorted({device_id for sample in samples for device_id in sample.device_power_kw})
    header = SAMPLE_COLUMNS + [f"device.{device_id}_kw" for device_id in device_ids]

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)

    for sample in samples:
        row: list[object] = [
            sample.timestamp.isoformat(),
            sample.load_kw,
            sample.generation_kw,
            sample.storage_kw,
            sample.grid_import_kw,
            sample.grid_export_kw,
            sample.price_energy,
            sample.price_distribution,
            sample.price_total,
            sample.zone.value,
            sample.step_cost_pln,
            sample.cumulative_cost_pln,
            sample.cumulative_import_kwh,
            sample.cumulative_export_kwh,
            sample.indoor_temp_c,
            sample.outdoor_temp_c,
            sample.dhw_temp_c,
            sample.irradiance_w_m2,
            sample.occupants_home,
        ]
        row.extend(sample.device_power_kw.get(device_id, 0.0) for device_id in device_ids)
        writer.writerow(row)

    return buffer.getvalue()


def report_to_csv(report: RunReport) -> str:
    """Plaska lista wskaznikow przebiegu w ukladzie ``wskaznik;wartosc``."""
    rows = _report_rows(report)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["wskaznik", "wartosc"])
    for name, value in rows:
        writer.writerow([name, value])
    return buffer.getvalue()


def comparison_to_csv(comparison: ComparisonReport) -> str:
    """Zestawienie obu przebiegow z kolumna roznicy - gotowe do wklejenia do pracy."""
    baseline_rows = dict(_report_rows(comparison.baseline))
    optimized_rows = dict(_report_rows(comparison.optimized))

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["wskaznik", "bez optymalizacji", "z optymalizacja", "roznica"])

    for name, baseline_value in baseline_rows.items():
        optimized_value = optimized_rows.get(name, "")
        difference: object = ""
        if isinstance(baseline_value, int | float) and isinstance(optimized_value, int | float):
            difference = round(float(optimized_value) - float(baseline_value), 6)
        writer.writerow([name, baseline_value, optimized_value, difference])

    writer.writerow([])
    writer.writerow(["oszczednosc [PLN]", comparison.savings.cost_saving_pln])
    writer.writerow(["oszczednosc [%]", comparison.savings.cost_saving_percent])
    writer.writerow(
        ["obnizenie ceny srednioważonej [PLN/kWh]", comparison.savings.price_reduction_pln_per_kwh]
    )
    writer.writerow(["oszczednosc roczna [PLN]", comparison.savings.annual_saving_pln])
    writer.writerow(["porownanie wiarygodne", "tak" if comparison.comparable else "nie"])
    for note in comparison.notes:
        writer.writerow(["uwaga", note])

    return buffer.getvalue()


def _report_rows(report: RunReport) -> list[tuple[str, object]]:
    comfort = report.comfort
    return [
        ("strategia", report.strategy),
        ("scenariusz", report.scenario_id),
        ("taryfa", report.tariff_id),
        ("poczatek", report.start.isoformat()),
        ("dni", report.days),
        ("ziarno", report.seed),
        ("energia pobrana [kWh]", report.energy.import_kwh),
        ("energia oddana [kWh]", report.energy.export_kwh),
        ("zuzycie [kWh]", report.energy.consumption_kwh),
        ("produkcja [kWh]", report.energy.generation_kwh),
        ("koszt energii [PLN]", report.cost.energy_pln),
        ("koszt dystrybucji [PLN]", report.cost.distribution_pln),
        ("oplaty stale [PLN]", report.cost.fixed_pln),
        ("przychod z oddania [PLN]", report.cost.export_revenue_pln),
        ("koszt zmienny [PLN]", report.cost.variable_pln),
        ("koszt calkowity [PLN]", report.cost.total_pln),
        ("cena srednioważona [PLN/kWh]", report.weighted_average_price_pln_per_kwh),
        (
            "cena srednioważona samej energii [PLN/kWh]",
            report.weighted_average_energy_price_pln_per_kwh,
        ),
        ("udzial stref tanich", report.low_price_zone_share),
        ("moc szczytowa [kW]", report.peak_grid_import_kw),
        ("przekroczenia limitu mocy [kroki]", report.grid_limit_exceedance_steps),
        ("emisja CO2 [kg]", report.co2_kg),
        ("koszt miesieczny [PLN]", report.projection.monthly_pln),
        ("koszt roczny [PLN]", report.projection.annual_pln),
        ("czas ponizej pasma komfortu [min]", comfort.indoor_below_band_minutes),
        ("czas powyzej pasma komfortu [min]", comfort.indoor_above_band_minutes),
        ("czas CWU ponizej komfortu [min]", comfort.dhw_below_comfort_minutes),
        ("niedotrzymane terminy AGD", comfort.appliance_deadline_misses),
        ("niedotrzymane terminy ladowania", comfort.charge_deadline_misses),
        ("wykonane cykle AGD", comfort.completed_appliance_cycles),
        ("wykonane sesje ladowania", comfort.completed_charge_sessions),
    ]
