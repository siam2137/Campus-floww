"""My courses: add courses by semester (open-credit friendly), with code, name and teacher."""

import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from .extensions import db
from .models import Course, user_courses
from .security import login_required

bp = Blueprint("courses", __name__, url_prefix="/courses")

MAX_COURSES_PER_STUDENT = 40
BROWSE_LIMIT = 60
CODE_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9._-]{1,29}$")


def _ordinal(number: int) -> str:
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(number, f"{number}th")


# Open credit: a student may take a course from any semester, so every
# semester is always selectable.
SEMESTERS = [f"{_ordinal(number)} Semester" for number in range(1, 13)]


def normalize_code(raw: str) -> str:
    """'cse 3292' and 'CSE3292' are the same course, so they share one board."""
    return re.sub(r"\s+", "", raw or "").upper()


def clean_text(raw: str) -> str:
    return " ".join((raw or "").split())


def semester_sort_key(label: str):
    match = re.match(r"\s*(\d+)", label or "")
    return (int(match.group(1)) if match else 999, label or "")


def default_semester(user) -> str:
    """Pre-select the student's own semester when it matches the list."""
    wanted = clean_text(user.semester).lower()
    return next((item for item in SEMESTERS if item.lower() == wanted), "")


def my_enrollments(user):
    """[(Course, teacher_name)] for this student, ordered by semester then code."""
    rows = db.session.execute(
        select(Course, user_courses.c.teacher_name)
        .join(user_courses, user_courses.c.course_id == Course.id)
        .where(user_courses.c.user_id == user.id)
    ).all()
    return sorted(((course, teacher) for course, teacher in rows),
                  key=lambda row: (semester_sort_key(row[0].semester_label), row[0].course_code))


def is_enrolled(user_id: int, course_id: int) -> bool:
    return db.session.execute(
        select(user_courses.c.course_id).where(
            user_courses.c.user_id == user_id, user_courses.c.course_id == course_id)
    ).first() is not None


def enroll(user_id: int, course_id: int, teacher: str) -> bool:
    """Add the course to the student's list. Returns False if it was already there."""
    if is_enrolled(user_id, course_id):
        if teacher:
            db.session.execute(update(user_courses).where(
                user_courses.c.user_id == user_id, user_courses.c.course_id == course_id
            ).values(teacher_name=teacher))
        return False
    db.session.execute(insert(user_courses).values(
        user_id=user_id, course_id=course_id, teacher_name=teacher or None))
    return True


def page_context(form=None, selected_semester=""):
    user = g.current_user
    enrollments = my_enrollments(user)
    my_ids = {course.id for course, _ in enrollments}

    groups = []
    for course, teacher in enrollments:
        label = course.semester_label or "Other"
        if not groups or groups[-1]["label"] != label:
            groups.append({"label": label, "rows": []})
        groups[-1]["rows"].append((course, teacher))

    browse_query = select(Course)
    if my_ids:
        browse_query = browse_query.where(Course.id.not_in(my_ids))
    if selected_semester:
        browse_query = browse_query.where(Course.semester_label == selected_semester)
    browse = sorted(db.session.scalars(browse_query.limit(BROWSE_LIMIT * 4)).all(),
                    key=lambda c: (semester_sort_key(c.semester_label), c.course_code))[:BROWSE_LIMIT]

    labels = [label for label in db.session.scalars(
        select(Course.semester_label).where(Course.semester_label != "").distinct()).all()]
    browse_labels = sorted(set(labels), key=semester_sort_key)

    known = {course.course_code: {"title": course.course_title, "semester": course.semester_label}
             for course in db.session.scalars(select(Course).limit(500)).all()}

    return dict(
        groups=groups, total=len(enrollments), browse=browse, browse_labels=browse_labels,
        selected_semester=selected_semester, semesters=SEMESTERS, known=known,
        form=form or {}, default_semester=default_semester(user),
        my_semester=clean_text(user.semester).lower(), max_courses=MAX_COURSES_PER_STUDENT,
    )


@bp.get("/")
@login_required
def index():
    selected = request.args.get("semester", "").strip()
    return render_template("courses/index.html", **page_context(selected_semester=selected))


@bp.post("/add")
@login_required
def add():
    raw_title = clean_text(request.form.get("course_title"))
    raw_teacher = clean_text(request.form.get("teacher_name"))
    code = normalize_code(request.form.get("course_code"))
    semester = request.form.get("semester", "").strip()

    errors = []
    if not CODE_PATTERN.match(code):
        errors.append("Enter a course code such as CSE3292 (letters and numbers, up to 30 characters).")
    if len(raw_title) < 2:
        errors.append("Enter the course name.")
    elif len(raw_title) > 180:
        errors.append("The course name must be 180 characters or fewer.")
    if len(raw_teacher) > 120:
        errors.append("The teacher name must be 120 characters or fewer.")
    if semester not in SEMESTERS:
        errors.append("Choose the semester this course belongs to.")
    if len(my_enrollments(g.current_user)) >= MAX_COURSES_PER_STUDENT and not errors:
        errors.append(f"You can keep up to {MAX_COURSES_PER_STUDENT} courses. Remove one before adding another.")
    if errors:
        for message in errors:
            flash(message, "danger")
        return render_template("courses/index.html", **page_context(form=request.form)), 400

    user_id = g.current_user.id
    course = db.session.scalar(select(Course).where(Course.course_code == code))
    created = False
    if course is None:
        course = Course(course_code=code, course_title=raw_title, semester_label=semester)
        db.session.add(course)
        try:
            db.session.flush()
            created = True
        except IntegrityError:  # someone added the same code a moment ago
            db.session.rollback()
            course = db.session.scalar(select(Course).where(Course.course_code == code))
    if course is None:
        abort(400, description="Could not add that course. Please try again.")

    added = enroll(user_id, course.id, raw_teacher)
    db.session.commit()

    if not added:
        flash(f"{course.course_code} is already in your list." + (" Teacher updated." if raw_teacher else ""), "info")
    elif created:
        flash(f"Added {course.course_code} — {course.course_title} to your courses.", "success")
    elif clean_text(course.course_title).lower() != raw_title.lower():
        flash(f"{course.course_code} already exists as “{course.course_title}”, so we added that course for you.", "info")
    else:
        flash(f"Added {course.course_code} — {course.course_title} to your courses.", "success")
    return redirect(url_for("courses.index"))


@bp.post("/<int:course_id>/join")
@login_required
def join(course_id):
    course = db.session.get(Course, course_id)
    if course is None:
        abort(404)
    teacher = clean_text(request.form.get("teacher_name"))
    if len(teacher) > 120:
        flash("The teacher name must be 120 characters or fewer.", "danger")
    elif len(my_enrollments(g.current_user)) >= MAX_COURSES_PER_STUDENT:
        flash(f"You can keep up to {MAX_COURSES_PER_STUDENT} courses. Remove one before adding another.", "danger")
    else:
        added = enroll(g.current_user.id, course.id, teacher)
        db.session.commit()
        flash(f"Added {course.course_code} — {course.course_title} to your courses." if added
              else f"{course.course_code} is already in your list.", "success" if added else "info")
    return redirect(request.form.get("return_to") if request.form.get("return_to", "").startswith("/courses") else url_for("courses.index"))


@bp.post("/<int:course_id>/teacher")
@login_required
def set_teacher(course_id):
    if not is_enrolled(g.current_user.id, course_id):
        abort(404)
    teacher = clean_text(request.form.get("teacher_name"))
    if len(teacher) > 120:
        flash("The teacher name must be 120 characters or fewer.", "danger")
    else:
        db.session.execute(update(user_courses).where(
            user_courses.c.user_id == g.current_user.id, user_courses.c.course_id == course_id
        ).values(teacher_name=teacher or None))
        db.session.commit()
        flash("Teacher saved." if teacher else "Teacher cleared.", "success")
    return redirect(url_for("courses.index"))


@bp.post("/<int:course_id>/remove")
@login_required
def remove(course_id):
    if not is_enrolled(g.current_user.id, course_id):
        abort(404)
    course = db.session.get(Course, course_id)
    db.session.execute(delete(user_courses).where(
        user_courses.c.user_id == g.current_user.id, user_courses.c.course_id == course_id))
    db.session.commit()
    flash(f"Removed {course.course_code} from your courses.", "info")
    return redirect(url_for("courses.index"))
