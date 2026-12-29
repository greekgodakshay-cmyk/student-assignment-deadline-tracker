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
    build_budget_summary,
    paise_to_input,
    parse_rupees_to_paise,
)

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

    return render_template(
        "student/budget.html",
        summary=summary,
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
