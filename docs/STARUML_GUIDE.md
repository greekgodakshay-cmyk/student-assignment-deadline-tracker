# StarUML Build Guide — Presentation Version

Use the six diagrams in `docs/diagrams/` for the report and slides. If your teacher specifically asks for a native StarUML project, recreate the same compact set in StarUML using the following checklist. The editable PlantUML equivalents are in `docs/uml_source/`.

## Create the model

1. Choose **File → New** and create a UML 2 model named `Student Assignment Tracker`.
2. Create a package named `Presentation Diagrams`.
3. Add six diagrams: Use Case, Activity, Sequence, Class, ERD, and Component (system architecture).
4. Keep the palette simple: blue system elements, light backgrounds, and one amber accent for decisions or warnings.

## Use Case Diagram

- Actor: `Student`
- System boundary: `Student Assignment Tracker`
- Use cases: `Register / Log in`, `View dashboard`, `Manage subjects`, `Add assignment`, `View, search & filter assignments`, `Edit or delete assignment`, `Update assignment status`, and `Track deadlines & overdue work`.
- `Add assignment` includes subject selection. Editing and status updates extend viewing assignments. Deadline tracking extends the dashboard.

## Activity Diagram

`Start → Sign in / open form → Enter details → Submit → Validate session, CSRF, input and subject ownership → [Valid?] → Save in SQLite → Updated list → End`

The **No** branch from `Valid?` goes to `Show errors and keep entered values`, then returns to `Enter details`.

## Sequence Diagram

- Lifelines: `Student`, `Browser`, `Flask application`, `SQLite database`.
- Messages: open form; GET form; read subjects; return subjects; show form + CSRF; submit details; POST details + CSRF; validate; verify subject ownership; insert assignment; redirect; show updated list.
- Use an `alt` fragment for invalid versus valid input.

## Class Diagram

Create `User`, `Subject`, and `Assignment` classes.

- `User`: id, name, email, password_hash, created_at.
- `Subject`: id, user_id, subject_name, subject_code, created_at.
- `Assignment`: id, user_id, subject_id, title, due_date, priority, status.

Relationships: `User 1 → 0..* Subject`, `User 1 → 0..* Assignment`, and `Subject 1 → 0..* Assignment`.

## ER Diagram

Create tables `users`, `subjects`, and `assignments` from `schema.sql`. Mark `id` as the primary key; mark `user_id` and `subject_id` as foreign keys. User deletion cascades, but deleting a subject is restricted while assignments remain.

## System Architecture Diagram

`Student → Web Browser (templates, CSS, JavaScript) ↔ Flask application (routes, sessions, CSRF, validation, database layer) ↔ SQLite assignments.db`

## Presentation tip

Start with the use case diagram, use the activity and sequence diagrams to tell the “add assignment” story, then finish with the ERD and architecture diagram to prove the design matches the code.
