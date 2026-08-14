"""Metryki i raporty porownawcze.

Pakiet przeklada surowy wynik symulacji na wskazniki uzywane w czesci badawczej
pracy: rozbicie kosztu, cene srednioważona, udzial stref tanich, moc szczytowa,
slad weglowy oraz komplet naruszen komfortu.
"""

from app.metrics.comfort import ComfortAccumulator, ComfortMetrics
from app.metrics.comparison import ComparisonReport, ComparisonSavings, build_comparison
from app.metrics.export import comparison_to_csv, report_to_csv, samples_to_csv
from app.metrics.report import (
    CostBreakdown,
    DeviceEnergyShare,
    EnergySummary,
    Projection,
    RunReport,
    ZoneShare,
    build_report,
)

__all__ = [
    "ComfortAccumulator",
    "ComfortMetrics",
    "ComparisonReport",
    "ComparisonSavings",
    "CostBreakdown",
    "DeviceEnergyShare",
    "EnergySummary",
    "Projection",
    "RunReport",
    "ZoneShare",
    "build_comparison",
    "build_report",
    "comparison_to_csv",
    "report_to_csv",
    "samples_to_csv",
]
