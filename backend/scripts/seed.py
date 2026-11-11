"""Inicjalizacja bazy: migracje Alembic do najnowszej rewizji i dane domyslne.

Zasiewa taryfy (wersja 1 cennika z ``data/tariffs``), urzadzenia globalne
(``data/catalog/devices.yaml``), trzy konfiguracje domyslne (``data/buildings``)
oraz pierwsze konto administratora ze zmiennych srodowiskowych:

    SBS_ADMIN_LOGIN=admin SBS_ADMIN_PASSWORD='...' python scripts/seed.py

Skrypt jest idempotentny - istniejace rekordy (takze zmienione cenniki) zostaja.
Serwer wykonuje to samo przy starcie, gdy ``SBS_AUTO_MIGRATE`` jest wlaczone.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Uruchamianie skryptu bezposrednio z katalogu ``backend`` bez instalacji pakietu.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.storage.database import get_session_factory  # noqa: E402
from app.storage.migrations import upgrade_database  # noqa: E402
from app.storage.seed import SeedError, seed_defaults  # noqa: E402


def main() -> int:
    settings = get_settings()
    settings.ensure_directories()
    upgrade_database(settings.database_url)
    try:
        with get_session_factory()() as session:
            report = seed_defaults(session, settings)
            session.commit()
    except SeedError as exc:
        print(f"Blad: {exc}", file=sys.stderr)
        return 1

    print(f"Baza: {settings.database_url}")
    print(f"  taryfy:        {', '.join(report.tariffs) or '(bez zmian)'}")
    print(f"  urzadzenia:    {len(report.devices) or '(bez zmian)'}")
    print(f"  konfiguracje:  {', '.join(report.configurations) or '(bez zmian)'}")
    if report.admin:
        print(f"  administrator: {report.admin} (utworzono)")
    elif not settings.admin_login:
        print("  administrator: pominieto - ustaw SBS_ADMIN_LOGIN i SBS_ADMIN_PASSWORD")
    else:
        print("  administrator: konto juz istnieje")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
