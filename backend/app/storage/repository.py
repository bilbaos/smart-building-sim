"""Zapis i odczyt historii przebiegow oraz porownan."""

from __future__ import annotations

import json
from typing import Any

from sqlmodel import Session, col, desc, select

from app.metrics.comparison import ComparisonReport
from app.metrics.report import RunReport
from app.storage.database import session_scope
from app.storage.models import (
    BuildingRecord,
    CatalogDeviceRecord,
    ComparisonRecord,
    SimulationRunRecord,
)


class RunNotFoundError(KeyError):
    """Zgloszany, gdy zadany przebieg nie istnieje w bazie."""


class ComparisonNotFoundError(KeyError):
    """Zgloszany, gdy zadane porownanie nie istnieje w bazie."""


class SimulationRepository:
    """Warstwa dostepu do danych - jedyne miejsce znajace format zapisu JSON."""

    def save_run(
        self,
        report: RunReport,
        samples: list[dict[str, Any]],
        mode: str,
        step_minutes: int,
    ) -> SimulationRunRecord:
        record = SimulationRunRecord(
            id=report.run_id,
            scenario_id=report.scenario_id,
            tariff_id=report.tariff_id,
            strategy=report.strategy,
            label=report.label,
            start=report.start,
            days=report.days,
            seed=report.seed,
            step_minutes=step_minutes,
            mode=mode,
            weather_source=report.weather_source,
            import_kwh=report.energy.import_kwh,
            total_cost_pln=report.cost.total_pln,
            weighted_average_price_pln_per_kwh=report.weighted_average_price_pln_per_kwh,
            peak_grid_import_kw=report.peak_grid_import_kw,
            co2_kg=report.co2_kg,
            comfort_acceptable=report.comfort.is_acceptable,
            report_json=report.model_dump_json(),
            samples_json=json.dumps(samples, default=str),
        )
        with session_scope() as session:
            session.merge(record)
        return record

    def save_comparison(
        self,
        comparison: ComparisonReport,
        baseline_strategy: str,
        optimized_strategy: str,
    ) -> ComparisonRecord:
        record = ComparisonRecord(
            id=comparison.comparison_id,
            scenario_id=comparison.scenario_id,
            tariff_id=comparison.tariff_id,
            start=comparison.start,
            days=comparison.days,
            seed=comparison.seed,
            baseline_run_id=comparison.baseline.run_id,
            optimized_run_id=comparison.optimized.run_id,
            baseline_strategy=baseline_strategy,
            optimized_strategy=optimized_strategy,
            cost_saving_pln=comparison.savings.cost_saving_pln,
            cost_saving_percent=comparison.savings.cost_saving_percent,
            price_reduction_pln_per_kwh=comparison.savings.price_reduction_pln_per_kwh,
            annual_saving_pln=comparison.savings.annual_saving_pln,
            comparable=comparison.comparable,
            report_json=comparison.model_dump_json(),
        )
        with session_scope() as session:
            session.merge(record)
        return record

    # ------------------------------------------------------------------
    # Odczyt
    # ------------------------------------------------------------------
    def get_run(self, run_id: str) -> SimulationRunRecord:
        with session_scope() as session:
            record = session.get(SimulationRunRecord, run_id)
            if record is None:
                raise RunNotFoundError(f"Nie znaleziono przebiegu {run_id!r}")
            session.expunge(record)
            return record

    def get_run_report(self, run_id: str) -> RunReport:
        return RunReport.model_validate_json(self.get_run(run_id).report_json)

    def get_run_samples(self, run_id: str) -> list[dict[str, Any]]:
        raw: list[dict[str, Any]] = json.loads(self.get_run(run_id).samples_json or "[]")
        return raw

    def get_comparison(self, comparison_id: str) -> ComparisonReport:
        with session_scope() as session:
            record = session.get(ComparisonRecord, comparison_id)
            if record is None:
                raise ComparisonNotFoundError(f"Nie znaleziono porownania {comparison_id!r}")
            return ComparisonReport.model_validate_json(record.report_json)

    def list_runs(self, limit: int = 50) -> list[SimulationRunRecord]:
        with session_scope() as session:
            return self._detach(
                session,
                list(
                    session.exec(
                        select(SimulationRunRecord)
                        .order_by(desc(SimulationRunRecord.created_at))
                        .limit(limit)
                    )
                ),
            )

    def list_comparisons(self, limit: int = 50) -> list[ComparisonRecord]:
        with session_scope() as session:
            return self._detach(
                session,
                list(
                    session.exec(
                        select(ComparisonRecord)
                        .order_by(desc(ComparisonRecord.created_at))
                        .limit(limit)
                    )
                ),
            )

    def delete_run(self, run_id: str) -> bool:
        with session_scope() as session:
            record = session.get(SimulationRunRecord, run_id)
            if record is None:
                return False
            session.delete(record)
            return True

    @staticmethod
    def _detach(session: Session, records: list[Any]) -> list[Any]:
        """Odlacza obiekty od sesji, by mozna je bylo bezpiecznie zwrocic z API."""
        for record in records:
            session.expunge(record)
        return records


class CatalogRepository:
    """Urzadzenia i budynki uzytkownika; walidacja tresci nalezy do warstwy katalogu."""

    def save_device(self, device_id: str, category: str, name: str, data_json: str) -> None:
        record = CatalogDeviceRecord(
            id=device_id, category=category, name=name, data_json=data_json
        )
        with session_scope() as session:
            session.merge(record)

    def list_devices(self) -> list[CatalogDeviceRecord]:
        with session_scope() as session:
            records = list(
                session.exec(
                    select(CatalogDeviceRecord).order_by(col(CatalogDeviceRecord.created_at))
                )
            )
            return SimulationRepository._detach(session, records)

    def delete_device(self, device_id: str) -> bool:
        with session_scope() as session:
            record = session.get(CatalogDeviceRecord, device_id)
            if record is None:
                return False
            session.delete(record)
            return True

    def save_building(self, building_id: str, name: str, spec_json: str) -> None:
        record = BuildingRecord(id=building_id, name=name, spec_json=spec_json)
        with session_scope() as session:
            session.merge(record)

    def list_buildings(self) -> list[BuildingRecord]:
        with session_scope() as session:
            records = list(
                session.exec(select(BuildingRecord).order_by(col(BuildingRecord.created_at)))
            )
            return SimulationRepository._detach(session, records)

    def delete_building(self, building_id: str) -> bool:
        with session_scope() as session:
            record = session.get(BuildingRecord, building_id)
            if record is None:
                return False
            session.delete(record)
            return True
