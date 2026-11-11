"""Jednorazowy import danych ze starej bazy (sprzed kont) do nowego schematu.

Stara baza ``data/simulations.db`` nie znala wlascicieli, wiec urzadzenia, budynki,
przebiegi i porownania trafiaja do wskazanego konta (domyslnie SBS_ADMIN_LOGIN):

    python scripts/migrate_legacy.py --owner admin
    python scripts/migrate_legacy.py --source sciezka/do/simulations.db --owner jan

Import jest idempotentny: rekordy o istniejacych identyfikatorach sa pomijane.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Uruchamianie skryptu bezposrednio z katalogu ``backend`` bez instalacji pakietu.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.storage.database import init_database, session_scope  # noqa: E402
from app.storage.legacy import LegacyImportError, import_legacy_database  # noqa: E402


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=settings.legacy_database_path)
    parser.add_argument("--owner", default=settings.admin_login, help="Login wlasciciela danych")
    args = parser.parse_args()
    if not args.owner:
        parser.error("podaj --owner albo ustaw SBS_ADMIN_LOGIN")

    init_database()
    try:
        with session_scope() as session:
            report = import_legacy_database(session, args.source, args.owner)
    except LegacyImportError as exc:
        print(f"Blad: {exc}", file=sys.stderr)
        return 1

    print(f"Zaimportowano z {args.source} do konta {args.owner}:")
    print(f"  urzadzenia:   {report.devices}")
    print(f"  budynki:      {report.configurations}")
    print(f"  przebiegi:    {report.runs}")
    print(f"  porownania:   {report.comparisons}")
    for item in report.skipped:
        print(f"  pominieto:    {item}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
