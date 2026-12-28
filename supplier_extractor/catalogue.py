"""Step 4.4: into the catalogue.

Step 4.3 leaves a review queue, and the contracts team approves rows from it. Approved rows still have to reach the
catalogue that the itinerary builder prices holidays from, and that step has its own ways to go wrong: a row loaded
twice, a row nobody approved, a change nobody saw. This step loads approved rows into the catalogue (a SQLite
database, as in course 1's capstone) so that loading the same rows twice changes nothing, refuses the whole load when
one row is not ready, and shows the team the changes before they happen.
Run it with `python -m supplier_extractor.catalogue`.
"""

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

HERE = Path(__file__).parent / "data" / "catalogue"

FIELDS = ("nightly_rate", "currency", "season_start", "season_end", "release_days", "cancellation")
# The roles that may approve a catalogue row: the people who type the contracts today, and their lead (scope S5).
APPROVERS = ("contracts assistant", "contracts lead")


class Cancellation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    free_until_days: int
    charge_percent: int


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    nightly_rate: Decimal | None
    currency: str | None
    season_start: date | None
    season_end: date | None
    release_days: int | None
    cancellation: Cancellation | None


class Item(BaseModel):
    """A row for the catalogue, and the role of the person who approved it (None until someone does)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    row: Reading
    approved_by: str | None


SCHEMA = """
CREATE TABLE IF NOT EXISTS catalogue (
    case_id TEXT PRIMARY KEY,
    nightly_rate TEXT NOT NULL,
    currency TEXT NOT NULL,
    season_start TEXT NOT NULL,
    season_end TEXT NOT NULL,
    release_days INTEGER NOT NULL,
    free_until_days INTEGER NOT NULL,
    charge_percent INTEGER NOT NULL,
    approved_by TEXT NOT NULL
)
"""
COLUMNS = (
    "case_id, nightly_rate, currency, season_start, season_end, release_days, free_until_days, charge_percent, "
    "approved_by"
)


def open_catalogue(items: list[Item] | None = None) -> sqlite3.Connection:
    """A catalogue in memory, holding the given rows as they are. Given: nothing to write."""
    db = sqlite3.connect(":memory:")
    db.execute(SCHEMA)
    for item in items or []:
        db.execute(f"INSERT INTO catalogue ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", values(item))
    db.commit()
    return db


def values(item: Item) -> tuple[object, ...]:
    """An item as the catalogue's columns, money as text so nothing is rounded, and a missing value as SQL NULL, which
    the schema refuses. Given: nothing to write."""
    row, cancel = item.row, item.row.cancellation
    return (
        item.case_id,
        str(row.nightly_rate) if row.nightly_rate is not None else None,
        row.currency,
        row.season_start.isoformat() if row.season_start else None,
        row.season_end.isoformat() if row.season_end else None,
        row.release_days,
        cancel.free_until_days if cancel else None,
        cancel.charge_percent if cancel else None,
        item.approved_by,
    )


def stored(db: sqlite3.Connection) -> dict[str, Reading]:
    """Every row in the catalogue, by case id. Given: nothing to write."""
    found = {}
    for case_id, rate, currency, start, end, release, free, charge in db.execute(
        "SELECT case_id, nightly_rate, currency, season_start, season_end, release_days, free_until_days, "
        "charge_percent FROM catalogue ORDER BY case_id"
    ):
        found[case_id] = Reading(
            nightly_rate=Decimal(rate),
            currency=currency,
            season_start=date.fromisoformat(start),
            season_end=date.fromisoformat(end),
            release_days=release,
            cancellation=Cancellation(free_until_days=free, charge_percent=charge),
        )
    return found


def approvers(db: sqlite3.Connection) -> dict[str, str | None]:
    """Who approved each stored row, by case id."""
    return dict(db.execute("SELECT case_id, approved_by FROM catalogue"))


def show(value: object) -> str:
    """A value as a person reads it (step 0.2). Given: nothing to write."""
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Cancellation):
        return f"free until {value.free_until_days} days, then {value.charge_percent}%"
    return str(value)


def not_ready(items: list[Item]) -> list[str]:
    """Why each item cannot be loaded, item by item in order, and for each in this order:

    - A case id given before in the list: "<id>: given twice"
    - Not approved: "<id>: not approved"; approved by a role not in APPROVERS: "<id>: approved by the <role>, who may
      not approve catalogue rows"
    - Each field in FIELDS order with no value (None, or text that is blank or only spaces; 0 is a value): "<id>:
      <field> is empty"
    """
    problems: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item.case_id in seen:
            problems.append(f"{item.case_id}: given twice")
        seen.add(item.case_id)
        if item.approved_by is None:
            problems.append(f"{item.case_id}: not approved")
        elif item.approved_by not in APPROVERS:
            problems.append(f"{item.case_id}: approved by the {item.approved_by}, who may not approve catalogue rows")
        for field in FIELDS:
            value = getattr(item.row, field)
            if value is None or (isinstance(value, str) and not value.strip()):
                problems.append(f"{item.case_id}: {field} is empty")
    return problems


def diff(db: sqlite3.Connection, items: list[Item]) -> list[str]:
    """What loading the items would change, item by item in order:

    - Not in the catalogue: "<id>: new"
    - In it, with fields that differ, each in FIELDS order: "<id> <field>: <stored> -> <new>", values written by `show`
    - In it with the same fields and another approver: "<id> approved_by: <stored> -> <new>", so a load never
      writes a change the diff did not show
    - In it and the same: nothing.
    """
    current, approved = stored(db), approvers(db)
    lines: list[str] = []
    for item in items:
        before = current.get(item.case_id)
        if before is None:
            lines.append(f"{item.case_id}: new")
            continue
        changes = [
            f"{item.case_id} {field}: {show(getattr(before, field))} -> {show(getattr(item.row, field))}"
            for field in FIELDS
            if getattr(before, field) != getattr(item.row, field)
        ]
        lines += changes
        if not changes and approved[item.case_id] != item.approved_by:
            lines.append(f"{item.case_id} approved_by: {approved[item.case_id]} -> {item.approved_by}")
    return lines


def load(db: sqlite3.Connection, items: list[Item]) -> tuple[int, int, int]:
    """Load the items, all or none, and return (added, changed, unchanged).

    Any problem from `not_ready` refuses the whole load with ValueError, its message the problems joined with "; ",
    and nothing is written. Otherwise each item is inserted, or replaces the row with its case id, in one transaction.
    A row the same as the stored one, approved by the same role, counts as unchanged, so loading the same items twice
    gives (0, 0, n); a new approver alone counts as a change, as `diff` shows it.
    """
    problems = not_ready(items)
    if problems:
        raise ValueError("; ".join(problems))
    current, approved = stored(db), approvers(db)
    added = changed = unchanged = 0
    with db:
        for item in items:
            before = current.get(item.case_id)
            if before is None:
                added += 1
            elif before == item.row and approved[item.case_id] == item.approved_by:
                unchanged += 1
            else:
                changed += 1
            db.execute(f"INSERT OR REPLACE INTO catalogue ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", values(item))
    return added, changed, unchanged


def read_items(path: Path, key: str) -> list[Item]:
    """The items under `key` in a JSON file. Given: nothing to write."""
    return [Item.model_validate(entry) for entry in json.loads(path.read_text(encoding="utf-8"))[key]]


if __name__ == "__main__":
    db = open_catalogue(read_items(HERE / "catalogue.json", "rows"))
    approved = read_items(HERE / "approved.json", "items")
    for line in diff(db, approved):
        print(line)
    print("first load (added, changed, unchanged):", load(db, approved))
    print("second load:", load(db, approved))
