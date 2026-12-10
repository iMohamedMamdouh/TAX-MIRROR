"""Export every rule/bracket version approved in the staff update workflow as plain JSON.

Used by GET /api/staff/updates/export and by the nightly backup (deploy/backup.sh), so approved versions
can be restored or committed to rules_data/ without a database.

    python -m app.updates.export_registry > registry-export.json
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session


def export_workflow(db: Session, now: datetime | None = None) -> dict:
    from app.rules.models import RuleVersion
    from app.updates.models import BracketVersion

    rules = [r.payload for r in db.scalars(select(RuleVersion).where(RuleVersion.origin == "workflow")
                                           .order_by(RuleVersion.rule_id, RuleVersion.version))]
    tables = [t.payload for t in db.scalars(select(BracketVersion).order_by(BracketVersion.table_id,
                                                                            BracketVersion.version))]
    now = now or datetime.now(timezone.utc)
    return {"exported_at": now.isoformat(), "rules": rules, "bracket_tables": tables}


def main() -> int:
    from app.core.db import SessionLocal

    with SessionLocal() as db:
        data = export_workflow(db)
    json.dump(data, sys.stdout, ensure_ascii=False, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
