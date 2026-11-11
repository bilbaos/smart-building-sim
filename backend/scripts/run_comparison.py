"""Przeliczenie porownania z linii komend, bez uruchamiania serwera.

Narzedzie przydaje sie do generowania danych do pracy dyplomowej: pozwala szybko
przeliczyc wiele scenariuszy, sezonow i ziaren, a wyniki zapisac w plikach CSV
gotowych do wykresow.

Przyklady:

    python scripts/run_comparison.py --days 7 --offline
    python scripts/run_comparison.py --scenario apartment --start 2025-01-13 --days 14
    python scripts/run_comparison.py --seeds 0 1 2 --out exports/
    python scripts/run_comparison.py --tariff pge_g12w --days 7 --offline
    python scripts/run_comparison.py --tariff all --start 2026-01-12 --days 14 --offline
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

# Uruchamianie skryptu bezposrednio z katalogu ``backend`` bez instalacji pakietu.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.control.registry import BASELINE, OPTIMIZED  # noqa: E402
from app.metrics.comparison import ComparisonReport  # noqa: E402
from app.metrics.export import comparison_to_csv, samples_to_csv  # noqa: E402
from app.services.simulation_service import (  # noqa: E402
    ComparisonRequest,
    SimulationService,
)
from app.simulation.runner import TickSample  # noqa: E402
from app.tariff.registry import DEFAULT_TARIFF_ID  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="default", help="Identyfikator scenariusza")
    parser.add_argument(
        "--tariff",
        nargs="+",
        default=[DEFAULT_TARIFF_ID],
        help="Identyfikatory taryf albo 'all' - wszystkie taryfy na tych samych danych",
    )
    parser.add_argument("--start", default=None, help="Data poczatkowa RRRR-MM-DD")
    parser.add_argument("--days", type=float, default=7.0, help="Dlugosc okresu w dniach")
    parser.add_argument(
        "--seeds", type=int, nargs="+", default=[0], help="Lista ziaren generatora losowego"
    )
    parser.add_argument("--baseline", default=BASELINE, help="Strategia odniesienia")
    parser.add_argument("--optimized", default=OPTIMIZED, help="Strategia optymalizujaca")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Wymus generator pogody syntetycznej (bez zapytan do Open-Meteo)",
    )
    parser.add_argument(
        "--out", default=None, help="Katalog na pliki CSV z wynikami i szeregami czasowymi"
    )
    parser.add_argument(
        "--comfort",
        type=float,
        nargs=2,
        metavar=("MIN", "MAX"),
        default=None,
        help="Pasmo komfortu w C zamiast pasma budynku, np. --comfort 21 25",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    service = SimulationService()
    start = datetime.fromisoformat(args.start) if args.start else None
    comfort_min_c, comfort_max_c = args.comfort or (None, None)
    tariff_ids = service.tariffs.ids() if args.tariff == ["all"] else args.tariff
    # Bez jawnej daty kazda taryfa musi dostac ten sam okres, inaczej porownanie taryf
    # zalezaloby od momentu uruchomienia kolejnych przebiegow.
    start = start or service.default_start(args.days)

    by_tariff: dict[str, list[ComparisonReport]] = {}
    for tariff_id in tariff_ids:
        results = by_tariff.setdefault(tariff_id, [])
        for seed in args.seeds:
            request = ComparisonRequest(
                scenario_id=args.scenario,
                tariff_id=tariff_id,
                start=start,
                days=args.days,
                seed=seed,
                baseline_strategy=args.baseline,
                optimized_strategy=args.optimized,
                allow_network=not args.offline,
                comfort_min_c=comfort_min_c,
                comfort_max_c=comfort_max_c,
            )
            comparison = service.compare(request)
            results.append(comparison)
            _print_report(comparison)

            if args.out:
                _write_outputs(Path(args.out), comparison, service)

        if len(results) > 1:
            _print_seed_summary(results)

    if len(by_tariff) > 1:
        _print_tariff_summary(by_tariff)
    return 0


def _print_report(comparison: ComparisonReport) -> None:
    baseline = comparison.baseline
    optimized = comparison.optimized
    savings = comparison.savings

    print()
    print("=" * 78)
    print(
        f"Scenariusz {comparison.scenario_id} | taryfa {comparison.tariff_id} | "
        f"start {comparison.start:%Y-%m-%d} | {comparison.days:g} dni | ziarno {comparison.seed}"
    )
    print(f"Zrodlo pogody: {optimized.weather_source}")
    if optimized.comfort_min_c is not None and optimized.comfort_max_c is not None:
        print(f"Pasmo komfortu: {optimized.comfort_min_c:g}-{optimized.comfort_max_c:g} C")
    print("=" * 78)

    rows = [
        ("Energia pobrana [kWh]", baseline.energy.import_kwh, optimized.energy.import_kwh),
        ("Koszt energii [PLN]", baseline.cost.energy_pln, optimized.cost.energy_pln),
        (
            "Koszt dystrybucji [PLN]",
            baseline.cost.distribution_pln,
            optimized.cost.distribution_pln,
        ),
        ("Koszt zmienny [PLN]", baseline.cost.variable_pln, optimized.cost.variable_pln),
        ("Koszt calkowity [PLN]", baseline.cost.total_pln, optimized.cost.total_pln),
        (
            "Cena srednia [PLN/kWh]",
            baseline.weighted_average_price_pln_per_kwh,
            optimized.weighted_average_price_pln_per_kwh,
        ),
        (
            "Udzial stref tanich [%]",
            baseline.low_price_zone_share * 100.0,
            optimized.low_price_zone_share * 100.0,
        ),
        ("Moc szczytowa [kW]", baseline.peak_grid_import_kw, optimized.peak_grid_import_kw),
        ("Emisja CO2 [kg]", baseline.co2_kg, optimized.co2_kg),
        (
            "Czas poza komfortem [min]",
            baseline.comfort.total_discomfort_minutes,
            optimized.comfort.total_discomfort_minutes,
        ),
        (
            "Niedotrzymane terminy",
            baseline.comfort.hard_constraint_violations,
            optimized.comfort.hard_constraint_violations,
        ),
        (
            "Wykonane cykle AGD",
            baseline.comfort.completed_appliance_cycles,
            optimized.comfort.completed_appliance_cycles,
        ),
        (
            "Sesje ladowania",
            baseline.comfort.completed_charge_sessions,
            optimized.comfort.completed_charge_sessions,
        ),
    ]

    print(f"{'Wskaznik':<28}{'Bazowy':>14}{'Optymalizacja':>16}{'Roznica':>14}")
    print("-" * 78)
    for name, base_value, optimized_value in rows:
        delta = optimized_value - base_value
        print(f"{name:<28}{base_value:>14.3f}{optimized_value:>16.3f}{delta:>+14.3f}")

    print("-" * 78)
    diagnostics = [
        (
            "Ponizej pasma komfortu [min]",
            baseline.comfort.indoor_below_band_minutes,
            optimized.comfort.indoor_below_band_minutes,
        ),
        (
            "Powyzej pasma komfortu [min]",
            baseline.comfort.indoor_above_band_minutes,
            optimized.comfort.indoor_above_band_minutes,
        ),
        (
            "Max odchylka temperatury [K]",
            baseline.comfort.max_indoor_deviation_k,
            optimized.comfort.max_indoor_deviation_k,
        ),
        (
            "CWU ponizej komfortu [min]",
            baseline.comfort.dhw_below_comfort_minutes,
            optimized.comfort.dhw_below_comfort_minutes,
        ),
        (
            "CWU rozbior bez wody [min]",
            baseline.comfort.dhw_unmet_draw_minutes,
            optimized.comfort.dhw_unmet_draw_minutes,
        ),
        (
            "Opoznienie cykli AGD [min]",
            baseline.comfort.appliance_late_minutes,
            optimized.comfort.appliance_late_minutes,
        ),
        (
            "Niedoladowana energia [kWh]",
            baseline.comfort.unmet_charge_energy_kwh,
            optimized.comfort.unmet_charge_energy_kwh,
        ),
        (
            "Ograniczono ladowanie [kWh]",
            baseline.curtailed_energy_kwh,
            optimized.curtailed_energy_kwh,
        ),
        (
            "Przekroczenia przylacza [krokow]",
            float(baseline.grid_limit_exceedance_steps),
            float(optimized.grid_limit_exceedance_steps),
        ),
    ]
    for name, base_value, optimized_value in diagnostics:
        print(f"{name:<32}{base_value:>12.2f}{optimized_value:>16.2f}")

    print("-" * 78)
    print("Zuzycie energii wg urzadzen [kWh]")
    base_devices = {item.id: item for item in baseline.devices}
    for item in sorted(optimized.devices, key=lambda entry: entry.energy_kwh, reverse=True):
        base_energy = base_devices[item.id].energy_kwh if item.id in base_devices else 0.0
        delta = item.energy_kwh - base_energy
        if abs(item.energy_kwh) < 0.01 and abs(base_energy) < 0.01:
            continue
        print(f"  {item.name:<38}{base_energy:>10.2f}{item.energy_kwh:>12.2f}{delta:>+12.2f}")

    print("-" * 78)
    print(
        f"Oszczednosc: {savings.cost_saving_pln:.2f} PLN "
        f"({savings.cost_saving_percent:.1f}%) w {comparison.days:g} dni"
    )
    print(
        f"Obnizenie ceny sredniej: {savings.price_reduction_pln_per_kwh:.4f} PLN/kWh "
        f"({savings.price_reduction_percent:.1f}%)"
    )
    print(
        f"Ekstrapolacja: {savings.monthly_saving_pln:.2f} PLN/miesiac, "
        f"{savings.annual_saving_pln:.2f} PLN/rok"
    )
    print(f"Porownanie wiarygodne: {'tak' if comparison.comparable else 'NIE'}")
    for note in comparison.notes:
        print(f"  [uwaga] {note}")


def _print_seed_summary(results: list[ComparisonReport]) -> None:
    savings = [item.savings.cost_saving_percent for item in results]
    average = sum(savings) / len(savings)
    print()
    print("=" * 78)
    print(f"Podsumowanie {len(results)} przebiegow")
    print(f"Oszczednosc srednia: {average:.2f}%")
    print(f"Oszczednosc minimalna: {min(savings):.2f}%")
    print(f"Oszczednosc maksymalna: {max(savings):.2f}%")
    print("=" * 78)


def _print_tariff_summary(by_tariff: dict[str, list[ComparisonReport]]) -> None:
    """Zestawienie taryf na tych samych danych wejsciowych (srednie po ziarnach)."""

    def mean(values: list[float]) -> float:
        return sum(values) / len(values)

    print()
    print("=" * 78)
    print("Porownanie taryf (koszt calkowity w okresie, srednia po ziarnach)")
    print(
        f"{'Taryfa':<20}{'Bazowy [PLN]':>14}{'Optym. [PLN]':>14}"
        f"{'Oszcz. [%]':>12}{'Cena sr. opt.':>15}"
    )
    print("-" * 78)
    rows = sorted(
        by_tariff.items(), key=lambda item: mean([r.optimized.cost.total_pln for r in item[1]])
    )
    for tariff_id, results in rows:
        print(
            f"{tariff_id:<20}"
            f"{mean([r.baseline.cost.total_pln for r in results]):>14.2f}"
            f"{mean([r.optimized.cost.total_pln for r in results]):>14.2f}"
            f"{mean([r.savings.cost_saving_percent for r in results]):>12.1f}"
            f"{mean([r.optimized.weighted_average_price_pln_per_kwh for r in results]):>15.4f}"
        )
    print("=" * 78)


def _write_outputs(
    directory: Path, comparison: ComparisonReport, service: SimulationService
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{comparison.scenario_id}_{comparison.tariff_id}_seed{comparison.seed}"

    (directory / f"porownanie_{stem}.csv").write_text(
        comparison_to_csv(comparison), encoding="utf-8"
    )
    (directory / f"porownanie_{stem}.json").write_text(
        comparison.model_dump_json(indent=2), encoding="utf-8"
    )

    for label, report in (("bazowy", comparison.baseline), ("optymalizacja", comparison.optimized)):
        # Przebiegi skryptu sa systemowe (bez wlasciciela) - widzi je tylko administrator.
        raw = service.system_workspace.run_samples(report.run_id) or []
        samples = [TickSample.model_validate(item) for item in raw]
        (directory / f"szereg_{stem}_{label}.csv").write_text(
            samples_to_csv(samples), encoding="utf-8"
        )

    print(f"  Zapisano wyniki w katalogu {directory}")


if __name__ == "__main__":
    raise SystemExit(main())
