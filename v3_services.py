"""V3.0 Flagship Enterprise Domain Services (100% Local & Offline, Stdlib-Only).

Modules:
- Institutional Settings (`system_settings` key-value store with safe defaults)
- Gradebook Matrix, Indian 10-Point CGPA / Letter Grade Scale & Transcript Builder
- Student Achievement Milestones (deterministic, computed from real DB records)
- Offline Submission Integrity & Similarity Engine (SHA-256 exact match +
  5-word shingle Jaccard similarity for TXT and DOCX with safe XML parsing)
- Personal Budget 6-Month Cashflow Trend & Recurring Monthly Bills (integer paise)
"""

from __future__ import annotations

import calendar
import io
import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Optional

from time_utils import now_ist_iso
from v2_services import format_inr, get_latest_submission_map, get_student_official_summary

# ---------------------------------------------------------------------------
# 1. Institutional Branding & System Settings
# ---------------------------------------------------------------------------

DEFAULT_SYSTEM_SETTINGS: dict[str, str] = {
    "institution_name": "Institutional Academic Portal",
    "department_name": "Computer Science & Engineering",
    "academic_year": "2026-27",
    "pass_percentage": "40",
    "late_grace_minutes": "0",
    "notice_banner": "",
}

_SETTING_LIMITS = {
    "institution_name": 120,
    "department_name": 120,
    "academic_year": 20,
    "pass_percentage": 3,
    "late_grace_minutes": 4,
    "notice_banner": 280,
}


def get_system_settings(db: sqlite3.Connection) -> dict[str, str]:
    """Return effective system settings merged cleanly with safe defaults."""
    out = dict(DEFAULT_SYSTEM_SETTINGS)
    try:
        rows = db.execute("SELECT setting_key, setting_value FROM system_settings").fetchall()
        for r in rows:
            k = str(r["setting_key"])
            if k in out:
                out[k] = str(r["setting_value"] or "")
    except sqlite3.OperationalError:
        pass
    return out


def update_system_settings(db: sqlite3.Connection, updates: dict[str, str], actor_id: int) -> dict[str, str]:
    """Persist validated institutional settings and return updated map."""
    ts = now_ist_iso()
    for key, raw_val in updates.items():
        if key not in DEFAULT_SYSTEM_SETTINGS:
            continue
        val = (raw_val or "").strip()[: _SETTING_LIMITS.get(key, 120)]
        if key == "pass_percentage":
            try:
                num = max(0, min(100, int(val or "40")))
                val = str(num)
            except ValueError:
                val = DEFAULT_SYSTEM_SETTINGS[key]
        elif key == "late_grace_minutes":
            try:
                num = max(0, min(1440, int(val or "0")))
                val = str(num)
            except ValueError:
                val = DEFAULT_SYSTEM_SETTINGS[key]
        db.execute(
            """
            INSERT INTO system_settings (setting_key, setting_value, updated_by, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value = excluded.setting_value,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (key, val, actor_id, ts),
        )
    return get_system_settings(db)


# ---------------------------------------------------------------------------
# 2. Letter Grade & Indian 10-Point CGPA Scale
# ---------------------------------------------------------------------------

def pct_to_grade(pct: Optional[float], pass_pct: float = 40.0) -> tuple[str, float]:
    """Map percentage (0-100) to (Letter Grade, Grade Point on 10-point scale)."""
    if pct is None:
        return "—", 0.0
    p = float(pct)
    if p >= 90:
        return "O", 10.0
    if p >= 80:
        return "A+", 9.0
    if p >= 70:
        return "A", 8.0
    if p >= 60:
        return "B+", 7.0
    if p >= 50:
        return "B", 6.0
    if p >= 45:
        return "C", 5.0
    if p >= pass_pct:
        return "P", 4.0
    return "F", 0.0


# ---------------------------------------------------------------------------
# 3. Mentor Gradebook Matrix
# ---------------------------------------------------------------------------

def build_gradebook_matrix(
    db: sqlite3.Connection,
    subject_id: Optional[int] = None,
    department: str = "",
    semester: Optional[int] = None,
    section: str = "",
) -> dict[str, Any]:
    """Build spreadsheet-style gradebook matrix (Students x Published Official Assignments)."""
    settings = get_system_settings(db)
    pass_pct = float(settings.get("pass_percentage") or "40")

    asg_clauses = ["oa.status = 'Published'"]
    asg_params: list[Any] = []
    if subject_id:
        asg_clauses.append("oa.subject_id = ?")
        asg_params.append(subject_id)
    assignments = db.execute(
        f"""
        SELECT oa.id, oa.title, oa.max_marks, oa.deadline_date, s.code AS subject_code, s.name AS subject_name
        FROM official_assignments oa
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE {' AND '.join(asg_clauses)}
        ORDER BY oa.deadline_date ASC, oa.id ASC
        """,
        asg_params,
    ).fetchall()

    st_clauses = ["u.role = 'STUDENT'"]
    st_params: list[Any] = []
    if department:
        st_clauses.append("LOWER(COALESCE(u.department,'')) = LOWER(?)")
        st_params.append(department)
    if semester is not None:
        st_clauses.append("u.semester = ?")
        st_params.append(semester)
    if section:
        st_clauses.append("LOWER(COALESCE(u.section,'')) = LOWER(?)")
        st_params.append(section)
    if subject_id:
        st_clauses.append(
            "EXISTS (SELECT 1 FROM subject_enrollments se WHERE se.student_id = u.id AND se.subject_id = ? AND se.status = 'Active')"
        )
        st_params.append(subject_id)
    students = db.execute(
        f"""
        SELECT u.id, u.name, u.usn, u.email, u.department, u.semester, u.section, u.is_active
        FROM users u
        WHERE {' AND '.join(st_clauses)}
        ORDER BY LOWER(u.name) ASC
        """,
        st_params,
    ).fetchall()

    alloc_set = {
        (int(r["assignment_id"]), int(r["student_id"]))
        for r in db.execute("SELECT assignment_id, student_id FROM assignment_recipients").fetchall()
    }
    latest_map = get_latest_submission_map(db)

    col_sums: dict[int, float] = {int(a["id"]): 0.0 for a in assignments}
    col_counts: dict[int, int] = {int(a["id"]): 0 for a in assignments}

    matrix_rows: list[dict[str, Any]] = []
    for st in students:
        sid = int(st["id"])
        cells: list[dict[str, Any]] = []
        obt = 0.0
        pos = 0.0
        for a in assignments:
            aid = int(a["id"])
            max_m = float(a["max_marks"])
            if (aid, sid) not in alloc_set:
                cells.append({"assignment_id": aid, "state": "unassigned", "display": "—", "marks": None, "max_marks": max_m})
                continue
            sub = latest_map.get((aid, sid))
            if sub is None:
                cells.append({"assignment_id": aid, "state": "missing", "display": "Miss", "marks": None, "max_marks": max_m})
            elif sub["evaluation_status"] == "Returned for Revision":
                cells.append({"assignment_id": aid, "state": "revision", "display": "Rev", "marks": None, "max_marks": max_m})
            elif sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                sc = float(sub["marks"])
                obt += sc
                pos += max_m
                col_sums[aid] += sc
                col_counts[aid] += 1
                cells.append({
                    "assignment_id": aid,
                    "state": "late_graded" if sub["is_late"] else "graded",
                    "display": f"{sc:g}",
                    "marks": sc,
                    "max_marks": max_m,
                })
            else:
                cells.append({
                    "assignment_id": aid,
                    "state": "pending_eval",
                    "display": "Sub*",
                    "marks": None,
                    "max_marks": max_m,
                })

        pct = round((obt * 100.0) / pos, 1) if pos > 0 else None
        letter, gp = pct_to_grade(pct, pass_pct=pass_pct)
        matrix_rows.append(
            {
                "student": dict(st),
                "cells": cells,
                "marks_obtained": round(obt, 2),
                "marks_possible": round(pos, 2),
                "pct": pct,
                "letter_grade": letter,
                "grade_point": gp,
            }
        )

    col_averages = []
    for a in assignments:
        aid = int(a["id"])
        cnt = col_counts[aid]
        col_averages.append(round(col_sums[aid] / cnt, 2) if cnt > 0 else None)

    return {
        "assignments": [dict(a) for a in assignments],
        "rows": matrix_rows,
        "col_averages": col_averages,
        "pass_pct": pass_pct,
        "settings": settings,
    }


# ---------------------------------------------------------------------------
# 4. Student Achievements & Official Academic Transcript
# ---------------------------------------------------------------------------

def compute_student_achievements(summary: dict[str, Any], evaluated_count: int, subject_rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Compute deterministic real-data achievement badges (zero fabricated metrics)."""
    badges: list[dict[str, str]] = []
    submitted = int(summary.get("submitted", 0))
    total = int(summary.get("total_assigned", 0))
    overdue = int(summary.get("overdue", 0))
    on_time_pct = float(summary.get("on_time_pct", 0.0))
    avg_marks = summary.get("avg_marks_pct")

    if submitted >= 1:
        badges.append({"icon": "flag", "title": "First Launch", "desc": "Submitted your first official assignment."})
    if submitted >= 5:
        badges.append({"icon": "layers", "title": "Consistent Scholar", "desc": "Completed 5 or more official submissions."})
    if total > 0 and overdue == 0:
        badges.append({"icon": "shield", "title": "Zero-Overdue Guard", "desc": "No overdue official assignments."})
    if submitted >= 2 and on_time_pct >= 90.0:
        badges.append({"icon": "clock", "title": "Punctuality Pro", "desc": f"{on_time_pct}% on-time submission rate."})
    if evaluated_count >= 1 and avg_marks is not None and float(avg_marks) >= 85.0:
        badges.append({"icon": "award", "title": "High Distinction", "desc": f"Average evaluated score of {avg_marks}%."})
    if any(sr["total"] > 0 and sr["completion_pct"] >= 100.0 for sr in subject_rows):
        badges.append({"icon": "check", "title": "Subject Master", "desc": "Reached 100% completion in a subject."})
    return badges


def build_student_transcript(db: sqlite3.Connection, student_id: int) -> dict[str, Any]:
    """Build official printable academic transcript with CGPA & letter grades."""
    settings = get_system_settings(db)
    pass_pct = float(settings.get("pass_percentage") or "40")
    student = db.execute(
        "SELECT id, name, email, usn, department, semester, section, created_at FROM users WHERE id = ? AND role = 'STUDENT'",
        (student_id,),
    ).fetchone()
    summary = get_student_official_summary(db, student_id)
    latest_map = get_latest_submission_map(db, student_id=student_id)

    subjects = db.execute(
        """
        SELECT s.id, s.name, s.code, s.color
        FROM subject_enrollments se JOIN academic_subjects s ON s.id = se.subject_id
        WHERE se.student_id = ? AND se.status = 'Active'
        ORDER BY LOWER(s.name) ASC
        """,
        (student_id,),
    ).fetchall()

    subject_rows: list[dict[str, Any]] = []
    gp_sum = 0.0
    gp_count = 0
    for subj in subjects:
        sid = int(subj["id"])
        asgs = db.execute(
            """
            SELECT oa.id, oa.title, oa.max_marks, oa.deadline_date
            FROM assignment_recipients ar JOIN official_assignments oa ON oa.id = ar.assignment_id
            WHERE ar.student_id = ? AND oa.subject_id = ? AND oa.status = 'Published'
            ORDER BY oa.deadline_date ASC
            """,
            (student_id, sid),
        ).fetchall()
        obt = 0.0
        pos = 0.0
        done = 0
        details = []
        for a in asgs:
            sub = latest_map.get((int(a["id"]), student_id))
            max_m = float(a["max_marks"])
            if sub is not None and sub["evaluation_status"] != "Returned for Revision":
                done += 1
            score_val = float(sub["marks"]) if (sub is not None and sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None) else None
            if score_val is not None:
                obt += score_val
                pos += max_m
            details.append({
                "title": a["title"],
                "deadline_date": a["deadline_date"],
                "max_marks": max_m,
                "marks": score_val,
                "status": sub["evaluation_status"] if sub else "Pending",
                "is_late": bool(sub["is_late"]) if sub else False,
            })
        pct = round((obt * 100.0) / pos, 1) if pos > 0 else None
        comp_pct = round((done * 100.0) / len(asgs), 1) if asgs else 0.0
        letter, gp = pct_to_grade(pct, pass_pct=pass_pct)
        if pct is not None:
            gp_sum += gp
            gp_count += 1
        subject_rows.append({
            "id": sid,
            "name": subj["name"],
            "code": subj["code"],
            "color": subj["color"],
            "total": len(asgs),
            "submitted": done,
            "completion_pct": comp_pct,
            "marks_obtained": round(obt, 2),
            "marks_possible": round(pos, 2),
            "pct": pct,
            "letter_grade": letter,
            "grade_point": gp,
            "assignments": details,
        })

    cgpa = round(gp_sum / gp_count, 2) if gp_count > 0 else None
    overall_letter, _ = pct_to_grade(summary["avg_marks_pct"], pass_pct=pass_pct)
    achievements = compute_student_achievements(summary, int(summary["evaluated"]), subject_rows)

    return {
        "student": dict(student) if student else {},
        "settings": settings,
        "summary": summary,
        "subjects": subject_rows,
        "cgpa": cgpa,
        "overall_letter": overall_letter,
        "achievements": achievements,
        "generated_at": now_ist_iso(),
    }


# ---------------------------------------------------------------------------
# 5. Offline Submission Integrity & Similarity Engine (Zero External APIs)
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-z0-9]+")


def _extract_document_text(path: Path, file_type: str) -> str:
    """Safely extract plain text from TXT or DOCX files using stdlib only."""
    if not path.is_file():
        return ""
    ftype = (file_type or "").upper()
    try:
        raw = path.read_bytes()
    except OSError:
        return ""

    if ftype == "TXT":
        return raw[:500_000].decode("utf-8", errors="ignore")

    if ftype == "DOCX":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                if "word/document.xml" not in zf.namelist():
                    return ""
                info = zf.getinfo("word/document.xml")
                if info.file_size > 10 * 1024 * 1024:
                    return ""
                xml_bytes = zf.read(info)
            # Guard against DTD/entity expansion attacks in XML text
            if b"<!DOCTYPE" in xml_bytes[:4096] or b"<!ENTITY" in xml_bytes[:4096]:
                return ""
            root = ET.fromstring(xml_bytes)
            chunks = [el.text for el in root.iter() if el.text]
            return " ".join(chunks)[:500_000]
        except Exception:
            return ""

    return ""


def _build_shingles(text: str, k: int = 5) -> set[tuple[str, ...]]:
    words = _WORD_RE.findall((text or "").lower())
    if not words:
        return set()
    if len(words) < k:
        return {tuple(words)}
    return {tuple(words[i : i + k]) for i in range(len(words) - k + 1)}


def build_similarity_report(
    db: sqlite3.Connection,
    assignment_id: int,
    submissions_folder: str,
) -> dict[str, Any]:
    """Compare latest submissions per student for exact SHA-256 duplicates & text Jaccard overlap."""
    base = Path(submissions_folder).resolve()
    latest_map = get_latest_submission_map(db, assignment_id=assignment_id)
    if not latest_map:
        return {"total_checked": 0, "pairs": [], "exact_matches": 0, "high_risk_pairs": 0}

    student_ids = [sid for (_, sid) in latest_map.keys()]
    placeholders = ",".join("?" for _ in student_ids)
    users = {
        int(r["id"]): dict(r)
        for r in db.execute(
            f"SELECT id, name, usn, email FROM users WHERE id IN ({placeholders})",
            student_ids,
        ).fetchall()
    }

    records = []
    for (_, sid), sub in latest_map.items():
        safe_name = Path(sub["stored_filename"]).name
        fpath = (base / safe_name).resolve()
        text = _extract_document_text(fpath, sub["file_type"]) if fpath.is_relative_to(base) else ""
        shingles = _build_shingles(text, k=5)
        records.append({
            "student_id": sid,
            "student_name": users.get(sid, {}).get("name", f"Student #{sid}"),
            "student_usn": users.get(sid, {}).get("usn") or "",
            "submission_id": int(sub["id"]),
            "filename": sub["original_filename"],
            "file_type": sub["file_type"],
            "sha256": sub["sha256_hash"] or "",
            "shingles": shingles,
        })

    pairs: list[dict[str, Any]] = []
    exact_matches = 0
    high_risk = 0
    for i in range(len(records)):
        for j in range(i + 1, len(records)):
            a, b = records[i], records[j]
            exact = bool(a["sha256"] and a["sha256"] == b["sha256"])
            sim_pct = 0.0
            method = "text_shingle"
            if exact:
                sim_pct = 100.0
                method = "exact_sha256"
                exact_matches += 1
            elif a["shingles"] and b["shingles"]:
                inter = len(a["shingles"] & b["shingles"])
                union = len(a["shingles"] | b["shingles"])
                sim_pct = round((inter * 100.0) / union, 1) if union > 0 else 0.0
            else:
                continue

            if sim_pct >= 60.0:
                risk = "Exact Match" if exact else "High"
                high_risk += 1
            elif sim_pct >= 30.0:
                risk = "Moderate"
            else:
                risk = "Low"
            pairs.append({
                "student_a": a["student_name"],
                "usn_a": a["student_usn"],
                "file_a": a["filename"],
                "student_b": b["student_name"],
                "usn_b": b["student_usn"],
                "file_b": b["filename"],
                "similarity_pct": sim_pct,
                "method": method,
                "risk": risk,
            })

    pairs.sort(key=lambda x: (-x["similarity_pct"], x["student_a"].lower()))
    return {
        "total_checked": len(records),
        "pairs": pairs,
        "exact_matches": exact_matches,
        "high_risk_pairs": high_risk,
    }


# ---------------------------------------------------------------------------
# 6. Personal Budget Pro: Recurring Bills & 6-Month Cashflow Trend
# ---------------------------------------------------------------------------

def build_budget_bills(db: sqlite3.Connection, user_id: int, current_month: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM budget_recurring_bills WHERE user_id = ? AND is_active = 1 ORDER BY due_day ASC, id ASC",
        (user_id,),
    ).fetchall()
    return [
        {
            **dict(r),
            "amount_label": format_inr(int(r["amount_paise"])),
            "paid_this_month": (r["last_logged_month"] == current_month),
        }
        for r in rows
    ]


def build_budget_six_month_trend(db: sqlite3.Connection, user_id: int, end_year_month: str) -> dict[str, Any]:
    """Compute 6-month income vs expense bars using exact integer paise."""
    y, m = int(end_year_month[:4]), int(end_year_month[5:7])
    months: list[str] = []
    for _ in range(6):
        months.insert(0, f"{y:04d}-{m:02d}")
        if m == 1:
            y -= 1
            m = 12
        else:
            m -= 1

    buckets = {
        ym: {
            "year_month": ym,
            "label": calendar.month_abbr[int(ym[5:7])] + " " + ym[2:4],
            "income_paise": 0,
            "expense_paise": 0,
        }
        for ym in months
    }
    rows = db.execute(
        """
        SELECT SUBSTR(tx_date, 1, 7) AS ym, tx_type, SUM(amount_paise) AS total
        FROM financial_transactions
        WHERE user_id = ? AND SUBSTR(tx_date, 1, 7) >= ? AND SUBSTR(tx_date, 1, 7) <= ?
        GROUP BY ym, tx_type
        """,
        (user_id, months[0], months[-1]),
    ).fetchall()
    for r in rows:
        b = buckets.get(str(r["ym"]))
        if b is not None:
            if r["tx_type"] == "income":
                b["income_paise"] = int(r["total"] or 0)
            else:
                b["expense_paise"] = int(r["total"] or 0)

    series = []
    max_paise = 1
    for ym in months:
        b = buckets[ym]
        max_paise = max(max_paise, b["income_paise"], b["expense_paise"])
        series.append({
            **b,
            "income_label": format_inr(b["income_paise"]),
            "expense_label": format_inr(b["expense_paise"]),
        })
    return {"series": series, "max_paise": max_paise}
