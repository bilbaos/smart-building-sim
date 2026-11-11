"""Przeniesienie danych z pliku SQLite na serwer bazy danych (np. PostgreSQL).

    python scripts/copy_database.py --target "postgresql://uzytkownik:haslo@host/baza?sslmode=require"

Zrodlem jest domyslnie ``data/smart_building.db``. Schemat bazy docelowej tworza
migracje, a dane sa kopiowane w jednej transakcji - przy bledzie baza docelowa
zostaje bez zmian. Potem wystarczy ustawic ``SBS_DATABASE_URL`` na adres serwera.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Uruchamianie skryptu bezposrednio z katalogu ``backend`` bez instalacji pakietu.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import BASE_DIR  # noqa: E402
from app.storage.transfer import DatabaseTransferError, copy_database  # noqa: E402

DEFAULT_SOURCE = f"sqlite:///{(BASE_DIR / 'data' / 'smart_building.db').as_posix()}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="Adres bazy zrodlowej")
    parser.add_argument("--target", required=True, help="Adres bazy docelowej")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Usun dotychczasowa zawartosc bazy docelowej przed kopiowaniem",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.source.startswith("sqlite:///"):
        path = Path(args.source.removeprefix("sqlite:///"))
        if not path.is_file():
            print(f"Blad: brak pliku bazy zrodlowej {path}", file=sys.stderr)
            return 1
    try:
        report = copy_database(args.source, args.target, replace=args.replace)
    except DatabaseTransferError as exc:
        print(f"Blad: {exc}", file=sys.stderr)
        return 1

    for table, count in report.rows.items():
        print(f"  {table:<24} {count:>6}")
    print(f"Skopiowano {report.total} wierszy. Ustaw SBS_DATABASE_URL na adres bazy docelowej.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
