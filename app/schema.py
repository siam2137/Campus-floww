"""Small, safe upgrades for databases created by an earlier version of CampusFlow.

``db.create_all()`` creates missing tables but never adds new columns to tables
that already exist (for example the live Railway database). Each step here is
checked first, so running this on every start is harmless.
"""

from sqlalchemy import inspect, text

from .extensions import db


def _column_names(table: str) -> set[str]:
    return {column["name"] for column in inspect(db.engine).get_columns(table)}


# The first release labelled the five demo courses by "Year". The app now groups
# courses by semester, so convert exactly those rows, and only if still unchanged.
LEGACY_DEMO_LABELS = {
    "CSE3292": ("3rd Year", "3rd Semester"),
    "CSE2101": ("2nd Year", "2nd Semester"),
    "CSE2203": ("2nd Year", "2nd Semester"),
    "MAT1205": ("1st Year", "1st Semester"),
    "ENG1101": ("1st Year", "1st Semester"),
}


def upgrade_schema() -> None:
    # v2: teacher name for each student's enrolment in a course.
    if "teacher_name" not in _column_names("user_courses"):
        try:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE user_courses ADD COLUMN teacher_name VARCHAR(120) NULL"))
            print("Database upgraded: added user_courses.teacher_name", flush=True)
        except Exception:
            # Another process may have added it a moment ago; only fail if it is still missing.
            if "teacher_name" not in _column_names("user_courses"):
                raise

    # v2: demo course labels use semesters (exact code + exact old label only).
    with db.engine.begin() as connection:
        for code, (old_label, new_label) in LEGACY_DEMO_LABELS.items():
            connection.execute(
                text("UPDATE courses SET semester_label = :new WHERE course_code = :code AND semester_label = :old"),
                {"new": new_label, "code": code, "old": old_label},
            )
