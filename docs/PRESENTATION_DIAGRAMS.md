# Presentation Diagram Set

These diagrams are deliberately simple and aligned with the working application. Use them in this order during a presentation:

1. **Use Case Diagram** — who uses the system and what they can do.
2. **Activity Diagram** — how an assignment is added safely.
3. **Sequence Diagram** — how browser, Flask, and SQLite cooperate.
4. **Class Diagram** — the three main data concepts.
5. **ER Diagram** — the real SQLite table structure.
6. **System Architecture** — the complete local application at a glance.

## One-minute explanation

> The Student Assignment Tracker is a local web application for one student. After registering and logging in, the student first creates subjects and then creates assignments under those subjects. The dashboard and deadlines page help the student spot urgent and overdue work. Flask checks the session, validates every form, and stores the data in a local SQLite database.

## Important accuracy notes

- There is only one external actor: **Student**. The app does not have teacher, administrator, email, cloud, or notification actors.
- Assignments belong both to one student and one subject.
- A subject cannot be deleted while it still contains assignments.
- `priority` is Low / Medium / High, and `status` is Pending / In Progress / Completed.
- Every protected action requires a logged-in session and CSRF validation for POST forms.

## Source and image folders

- `uml_source/` contains editable PlantUML source files.
- `diagrams/` contains clean SVG diagrams for slides and reports. SVG keeps text sharp when enlarged.
- `STARUML_GUIDE.md` gives the exact elements and relationships to recreate natively in StarUML if your submission requires a `.mdj` file.
