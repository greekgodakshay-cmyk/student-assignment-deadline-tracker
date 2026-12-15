# StarUML Recreation Guide

## 1. What UML and StarUML Mean

- **UML (Unified Modeling Language)** is a standardized visual modeling language used in software engineering to design and document system behavior, interactions, and data structures before or alongside implementation.
- **StarUML** is a desktop UML modeling tool used by students and engineers to draw formal diagrams (Use Case, Activity, Sequence, Class, and Entity-Relationship diagrams) and export them for project reports and presentations.

> **Note:** The `.mmd` files in `docs/uml/` are Mermaid text source files designed as accurate blueprints for your diagrams. They are **not** native `.mdj` StarUML project files; recreate each diagram in StarUML using the specifications below.

---

## 2. Diagrams to Recreate in StarUML

### Diagram 1: Use Case Diagram (`docs/uml/use_case.mmd`)
- **Actor:** `Student`
- **System Boundary:** `Student Assignment & Deadline Tracker`
- **Use Cases:**
  - Register (`/register`)
  - Login (`/login`)
  - View Dashboard (`/dashboard`)
  - Manage Subjects (`/subjects`)
    - Add Subject (`/subjects/add`)
    - Edit Subject (`/subjects/edit/<id>`)
    - Delete Subject (`/subjects/delete/<id>`)
  - Manage Assignments (`/assignments`)
    - Add Assignment (`/assignments/add`)
    - Edit Assignment (`/assignments/edit/<id>`)
    - Delete Assignment (`/assignments/delete/<id>`)
    - Change Assignment Status (`/assignments/status/<id>`)
    - Search Assignments (`?q=...`)
    - Filter Assignments (`?subject_id=&status=&priority=&overdue=`)
  - View Deadlines (`/deadlines`)
  - View Overdue Assignments (`<<extend>>` from View Deadlines / View Dashboard)

### Diagram 2: Activity Diagram (`docs/uml/activity.mmd`)
- **Workflow:** Add Assignment (`GET, POST /assignments/add`)
- **Nodes:**
  1. Initial Node -> Student opens Add Assignment form (`GET /assignments/add`)
  2. Student enters title, subject, due date, priority, status, and optional description
  3. Student submits form (`POST /assignments/add` with `csrf_token`)
  4. Flask verifies CSRF token and runs `_validate_assignment_form`
  5. Decision Node (`Valid input and owned subject?`):
     - **No (Invalid):** Flash validation errors -> Re-render `assignment_form.html` with entered values preserved -> return to Student enters details
     - **Yes (Valid):** Insert record into SQLite `assignments` table -> Flash `"Assignment added successfully."` -> Redirect to `/assignments` and display updated list -> Final Node

### Diagram 3: Sequence Diagram (`docs/uml/sequence.mmd`)
- **Lifelines (Participants):**
  - `Student` (Actor)
  - `Browser`
  - `Flask Application` (`app.py` + `database.py`)
  - `SQLite Database` (`instance/assignments.db`)
- **Flow to model:**
  1. `Student` -> `Browser`: Click "Add Assignment"
  2. `Browser` -> `Flask Application`: `GET /assignments/add`
  3. `Flask Application` -> `SQLite Database`: `SELECT` owned subjects for `user_id`
  4. `SQLite Database` --> `Flask Application`: Subject rows
  5. `Flask Application` --> `Browser`: Render `assignment_form.html` with `csrf_token`
  6. `Student` -> `Browser`: Fill form and click Save
  7. `Browser` -> `Flask Application`: `POST /assignments/add`
  8. `Flask Application`: Verify CSRF token and validate input (`_validate_assignment_form`)
  9. `Flask Application` -> `SQLite Database`: Verify subject ownership (`SELECT id, user_id FROM subjects`) and `INSERT INTO assignments`
  10. `SQLite Database` --> `Flask Application`: Commit confirmation
  11. `Flask Application` --> `Browser`: `302 Redirect` to `/assignments`
  12. `Browser` -> `Flask Application`: `GET /assignments`
  13. `Flask Application` -> `SQLite Database`: `SELECT` user's assignments joined with subjects
  14. `Flask Application` --> `Browser`: `200 OK` updated assignment list with flash message

### Diagram 4: Class Diagram (`docs/uml/class_diagram.mmd`)
Model the three domain entities reflecting `schema.sql` and `app.py`:
- **`User`**
  - Attributes: `id: int`, `name: str`, `email: str`, `password_hash: str`, `created_at: datetime`
  - Operations: `register()`, `verify_password(password: str): bool`
- **`Subject`**
  - Attributes: `id: int`, `user_id: int`, `subject_name: str`, `subject_code: str`, `created_at: datetime`
  - Operations: `create()`, `update()`, `delete()`
- **`Assignment`**
  - Attributes: `id: int`, `user_id: int`, `subject_id: int`, `title: str`, `description: str`, `due_date: date`, `priority: str`, `status: str`, `created_at: datetime`, `updated_at: datetime`
  - Operations: `create()`, `update()`, `delete()`, `update_status(status: str)`, `is_overdue(today: date): bool`
- **Relationships:**
  - `User` `1` ---> `0..*` `Subject` (owns)
  - `User` `1` ---> `0..*` `Assignment` (owns)
  - `Subject` `1` ---> `0..*` `Assignment` (categorizes; `ON DELETE RESTRICT`)

### Diagram 5: Entity-Relationship Diagram (`docs/uml/er_diagram.mmd`)
- **Entities:** `users`, `subjects`, `assignments`
- **Keys & Relationships:**
  - `users.id` (PK) -> `subjects.user_id` (FK, `1:N`, `ON DELETE CASCADE`)
  - `users.id` (PK) -> `assignments.user_id` (FK, `1:N`, `ON DELETE CASCADE`)
  - `subjects.id` (PK) -> `assignments.subject_id` (FK, `1:N`, `ON DELETE RESTRICT`)
  - Composite ownership FK `(assignments.subject_id, assignments.user_id)` -> `(subjects.id, subjects.user_id)`
