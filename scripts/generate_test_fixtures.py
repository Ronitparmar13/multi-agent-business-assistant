"""Regenerate clearly fictional Analytics CSV fixtures into evaluation/fixtures/analytics/."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.agents.analytics_agent.fixtures import SYNTHETIC_ANALYTICS_FIXTURES  # noqa: E402


def main() -> None:
    out_dir = REPO_ROOT / "evaluation" / "fixtures" / "analytics"
    out_dir.mkdir(parents=True, exist_ok=True)
    for fixture in SYNTHETIC_ANALYTICS_FIXTURES:
        target = out_dir / fixture.filename
        target.write_text(fixture.csv_content, encoding="utf-8")
        print(f"Wrote {target.relative_to(REPO_ROOT)} ({fixture.row_count} rows)")


if __name__ == "__main__":
    main()
