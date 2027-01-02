"""DISCREET STUDENT PERSONAL BUDGET & EXPENSE TRACKER blueprint.

PRIVACY GUARANTEES:
- EVERY route strictly enforces @student_required.
- Administrator / Mentor academic permissions NEVER grant access (403 Forbidden).
- Financial figures are stored strictly as integer paise (no floating-point drift).
- Financial records NEVER appear in academic analytics, academic CSV exports,
  or mentor audit logs.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from typing import Any

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

import database
from authz import student_required
from security import csv_safe_cell
from time_utils import now_ist_iso, today_ist
from v2_services import (
    EXPENSE_CATEGORIES,
    INCOME_CATEGORIES,
    build_budget_goals,
    build_budget_summary,
    paise_to_input,
    parse_rupees_to_paise,
)
from v3_services import build_budget_bills, build_budget_six_month_trend

budget_bp = Blueprint("budget", __name__, url_prefix="/budget")
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _clean_month(raw: str) -> str:
    val = (raw or "").strip()
    if _MONTH_RE.match(val):
        return val
    return today_ist().strftime("%Y-%m")


@budget_bp.route("")
@budget_bp.route("/")
@student_required
def index() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    year_month = _clean_month(request.args.get("month", ""))
    tx_type = (request.args.get("type") or "").strip()
    category = (request.args.get("category") or "").strip()
    q = (request.args.get("q") or "").strip()
    date_filter = (request.args.get("date") or "").strip()

    summary = build_budget_summary(
        db,
        uid,
        year_month,
        tx_type_filter=tx_type,
        category_filter=category,
        search_query=q,
        date_filter=date_filter,
    )

    edit_tx = None
    edit_raw = (request.args.get("edit") or "").strip()
    if edit_raw.isdigit():
        row = db.execute(
            "SELECT * FROM financial_transactions WHERE id = ? AND user_id = ?",
            (int(edit_raw), uid),
        ).fetchone()
        if row is not None:
            edit_tx = {**dict(row), "amount_input": paise_to_input(int(row["amount_paise"]))}

    goals = build_budget_goals(db, uid)
    bills = build_budget_bills(db, uid, year_month)
    trend = build_budget_six_month_trend(db, uid, year_month)
    return render_template(
        "student/budget.html",
        summary=summary,
        goals=goals,
        bills=bills,
        trend=trend,
        expense_categories=EXPENSE_CATEGORIES,
        income_categories=INCOME_CATEGORIES,
        all_categories=sorted(set(EXPENSE_CATEGORIES) | set(INCOME_CATEGORIES)),
        filters={"type": tx_type, "category": category, "q": q, "date": date_filter},
        today_iso=today_ist().isoformat(),
        edit_tx=edit_tx,
    )


@budget_bp.route("/set-budget", methods=["POST"])
@student_required
def set_budget() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    year_month = _clean_month(request.form.get("year_month", ""))
    err, paise = parse_rupees_to_paise(request.form.get("budget_amount", ""))
    if err:
        flash(err, "error")
        return redirect(url_for("budget.index", month=year_month))

    ts = now_ist_iso()
    db.execute(
        """
        INSERT INTO monthly_budgets (user_id, year_month, budget_paise, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, year_month) DO UPDATE SET budget_paise = excluded.budget_paise, updated_at = excluded.updated_at
        """,
        (uid, year_month, paise, ts, ts),
    )
    db.commit()
    flash(f"Monthly budget updated for {year_month}.", "success")
    return redirect(url_for("budget.index", month=year_month))


@budget_bp.route("/transactions/add", methods=["POST"])
@student_required
def add_transaction() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    tx_type = (request.form.get("tx_type") or "expense").strip()
    if tx_type not in ("income", "expense"):
        flash("Transaction type must be income or expense.", "error")
        return redirect(url_for("budget.index"))
    allowed_cats = EXPENSE_CATEGORIES if tx_type == "expense" else INCOME_CATEGORIES
    category = (request.form.get("category") or "Other").strip()
    if category not in allowed_cats:
        category = "Other"
    err, paise = parse_rupees_to_paise(request.form.get("amount", ""))
    if err or paise <= 0:
        flash(err or "Amount must be greater than zero.", "error")
        return redirect(url_for("budget.index"))
    tx_date = (request.form.get("tx_date") or today_ist().isoformat()).strip()
    try:
        date.fromisoformat(tx_date)
    except ValueError:
        flash("Please provide a valid date (YYYY-MM-DD).", "error")
        return redirect(url_for("budget.index"))
    note = (request.form.get("note") or "").strip()[:240]

    ts = now_ist_iso()
    db.execute(
        """
        INSERT INTO financial_transactions (user_id, tx_type, category, amount_paise, tx_date, note, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (uid, tx_type, category, paise, tx_date, note or None, ts, ts),
    )
    db.commit()
    flash(f"{tx_type.capitalize()} recorded.", "success")
    return redirect(url_for("budget.index", month=tx_date[:7]))


@budget_bp.route("/transactions/<int:tx_id>/edit", methods=["POST"])
@student_required
def edit_transaction(tx_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute(
        "SELECT * FROM financial_transactions WHERE id = ? AND user_id = ?",
        (tx_id, uid),
    ).fetchone()
    if row is None:
        abort(403)
    tx_type = (request.form.get("tx_type") or row["tx_type"]).strip()
    if tx_type not in ("income", "expense"):
        flash("Invalid transaction type.", "error")
        return redirect(url_for("budget.index", month=row["tx_date"][:7]))
    allowed_cats = EXPENSE_CATEGORIES if tx_type == "expense" else INCOME_CATEGORIES
    category = (request.form.get("category") or row["category"]).strip()
    if category not in allowed_cats:
        category = "Other"
    err, paise = parse_rupees_to_paise(request.form.get("amount", ""))
    if err or paise <= 0:
        flash(err or "Amount must be greater than zero.", "error")
        return redirect(url_for("budget.index", month=row["tx_date"][:7], edit=tx_id))
    tx_date = (request.form.get("tx_date") or row["tx_date"]).strip()
    try:
        date.fromisoformat(tx_date)
    except ValueError:
        flash("Please provide a valid date.", "error")
        return redirect(url_for("budget.index", month=row["tx_date"][:7], edit=tx_id))
    note = (request.form.get("note") or "").strip()[:240]

    db.execute(
        """
        UPDATE financial_transactions
        SET tx_type = ?, category = ?, amount_paise = ?, tx_date = ?, note = ?, updated_at = ?
        WHERE id = ? AND user_id = ?
        """,
        (tx_type, category, paise, tx_date, note or None, now_ist_iso(), tx_id, uid),
    )
    db.commit()
    flash("Transaction updated.", "success")
    return redirect(url_for("budget.index", month=tx_date[:7]))


@budget_bp.route("/transactions/<int:tx_id>/delete", methods=["POST"])
@student_required
def delete_transaction(tx_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute(
        "SELECT tx_date FROM financial_transactions WHERE id = ? AND user_id = ?",
        (tx_id, uid),
    ).fetchone()
    if row is None:
        abort(403)
    db.execute("DELETE FROM financial_transactions WHERE id = ? AND user_id = ?", (tx_id, uid))
    db.commit()
    flash("Transaction deleted.", "success")
    return redirect(url_for("budget.index", month=row["tx_date"][:7]))


@budget_bp.route("/export-csv")
@student_required
def export_csv() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    year_month = _clean_month(request.args.get("month", ""))
    summary = build_budget_summary(db, uid, year_month)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Type", "Category", "Amount (INR)", "Note"])
    for t in summary["transactions"]:
        writer.writerow([
            csv_safe_cell(t["tx_date"]),
            csv_safe_cell(t["tx_type"].capitalize()),
            csv_safe_cell(t["category"]),
            csv_safe_cell(paise_to_input(int(t["amount_paise"]))),
            csv_safe_cell(t["note"] or ""),
        ])
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="personal_budget_{year_month}.csv"'},
    )


@budget_bp.route("/goals/add", methods=["POST"])
@student_required
def add_goal() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    title = (request.form.get("title") or "").strip()[:100]
    if not title:
        flash("Goal title is required.", "error")
        return redirect(url_for("budget.index"))
    err, target_paise = parse_rupees_to_paise(request.form.get("target_amount", ""))
    if err or target_paise <= 0:
        flash(err or "Target amount must be greater than zero.", "error")
        return redirect(url_for("budget.index"))
    saved_raw = (request.form.get("initial_saved") or "0").strip() or "0"
    err2, saved_paise = parse_rupees_to_paise(saved_raw)
    if err2:
        flash(err2, "error")
        return redirect(url_for("budget.index"))
    tdate = (request.form.get("target_date") or "").strip() or None
    if tdate:
        try:
            date.fromisoformat(tdate)
        except ValueError:
            flash("Invalid target date.", "error")
            return redirect(url_for("budget.index"))
    status = "Completed" if saved_paise >= target_paise else "Active"
    ts = now_ist_iso()
    db.execute(
        """
        INSERT INTO budget_goals (user_id, title, target_paise, saved_paise, target_date, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (uid, title, target_paise, saved_paise, tdate, status, ts, ts),
    )
    db.commit()
    flash(f"Savings goal '{title}' created.", "success")
    return redirect(url_for("budget.index"))


@budget_bp.route("/goals/<int:goal_id>/adjust", methods=["POST"])
@student_required
def adjust_goal(goal_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute("SELECT * FROM budget_goals WHERE id = ? AND user_id = ?", (goal_id, uid)).fetchone()
    if row is None:
        abort(403)
    direction = (request.form.get("direction") or "add").strip()
    err, delta_paise = parse_rupees_to_paise(request.form.get("amount", ""))
    if err or delta_paise <= 0:
        flash(err or "Adjustment amount must be greater than zero.", "error")
        return redirect(url_for("budget.index"))
    cur_saved = int(row["saved_paise"])
    if direction == "withdraw":
        if delta_paise > cur_saved:
            flash("Cannot withdraw more than the saved balance.", "error")
            return redirect(url_for("budget.index"))
        new_saved = cur_saved - delta_paise
    else:
        new_saved = cur_saved + delta_paise
    new_status = "Completed" if new_saved >= int(row["target_paise"]) else "Active"
    db.execute(
        "UPDATE budget_goals SET saved_paise = ?, status = ?, updated_at = ? WHERE id = ? AND user_id = ?",
        (new_saved, new_status, now_ist_iso(), goal_id, uid),
    )
    db.commit()
    flash("Savings goal updated.", "success")
    return redirect(url_for("budget.index"))


@budget_bp.route("/goals/<int:goal_id>/delete", methods=["POST"])
@student_required
def delete_goal(goal_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute("SELECT id FROM budget_goals WHERE id = ? AND user_id = ?", (goal_id, uid)).fetchone()
    if row is None:
        abort(403)
    db.execute("DELETE FROM budget_goals WHERE id = ? AND user_id = ?", (goal_id, uid))
    db.commit()
    flash("Savings goal deleted.", "success")
    return redirect(url_for("budget.index"))


@budget_bp.route("/bills/add", methods=["POST"])
@student_required
def add_bill() -> Any:
    """Create a student-only recurring monthly bill (exact integer paise)."""
    db = database.get_db()
    uid = int(g.user["id"])
    title = (request.form.get("title") or "").strip()[:100]
    category = (request.form.get("category") or "Other").strip()
    if category not in EXPENSE_CATEGORIES:
        category = "Other"
    if not title:
        flash("Bill title is required.", "error")
        return redirect(url_for("budget.index"))
    err, paise = parse_rupees_to_paise(request.form.get("amount", ""))
    if err or paise <= 0:
        flash(err or "Amount must be greater than zero.", "error")
        return redirect(url_for("budget.index"))
    try:
        due_day = int(request.form.get("due_day") or "1")
        if not (1 <= due_day <= 28):
            raise ValueError
    except ValueError:
        flash("Due day must be between 1 and 28.", "error")
        return redirect(url_for("budget.index"))
    ts = now_ist_iso()
    db.execute(
        """
        INSERT INTO budget_recurring_bills (user_id, title, category, amount_paise, due_day, is_active, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 1, ?, ?)
        """,
        (uid, title, category, paise, due_day, ts, ts),
    )
    db.commit()
    flash(f"Recurring bill '{title}' saved.", "success")
    return redirect(url_for("budget.index"))


@budget_bp.route("/bills/<int:bill_id>/log", methods=["POST"])
@student_required
def log_bill_for_month(bill_id: int) -> Any:
    """Idempotently log a recurring bill as an expense for the selected YYYY-MM."""
    db = database.get_db()
    uid = int(g.user["id"])
    ym = _clean_month(request.form.get("year_month", ""))
    bill = db.execute(
        "SELECT * FROM budget_recurring_bills WHERE id = ? AND user_id = ? AND is_active = 1",
        (bill_id, uid),
    ).fetchone()
    if bill is None:
        abort(403)
    if bill["last_logged_month"] == ym:
        flash(f"'{bill['title']}' is already logged for {ym}.", "info")
        return redirect(url_for("budget.index", month=ym))

    tx_date = f"{ym}-{int(bill['due_day']):02d}"
    ts = now_ist_iso()
    db.execute(
        """
        INSERT INTO financial_transactions (user_id, tx_type, category, amount_paise, tx_date, note, created_at, updated_at)
        VALUES (?, 'expense', ?, ?, ?, ?, ?, ?)
        """,
        (uid, bill["category"], int(bill["amount_paise"]), tx_date, f"Recurring bill: {bill['title']}", ts, ts),
    )
    db.execute(
        "UPDATE budget_recurring_bills SET last_logged_month = ?, updated_at = ? WHERE id = ? AND user_id = ?",
        (ym, ts, bill_id, uid),
    )
    db.commit()
    flash(f"Logged '{bill['title']}' for {ym}.", "success")
    return redirect(url_for("budget.index", month=ym))


@budget_bp.route("/bills/<int:bill_id>/delete", methods=["POST"])
@student_required
def delete_bill(bill_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute("SELECT id FROM budget_recurring_bills WHERE id = ? AND user_id = ?", (bill_id, uid)).fetchone()
    if row is None:
        abort(403)
    db.execute("DELETE FROM budget_recurring_bills WHERE id = ? AND user_id = ?", (bill_id, uid))
    db.commit()
    flash("Recurring bill removed.", "success")
    return redirect(url_for("budget.index"))
