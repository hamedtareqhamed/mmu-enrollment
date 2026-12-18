# MMU Student Enrollment & Smart Timetable System

A full-stack university course registration and smart timetable management backend built with **Python**, **Flask**, and **SQLAlchemy** for the Faculty of Information Science and Technology (FIST) at Multimedia University (MMU).

## Key Features

- **Role-Based Access Control (RBAC):** Separate authenticated workflows for **Students** and **Administrators**, backed by `Werkzeug` password hashing (`login_required`, `admin_required`).
- **Normalized Relational Schema:** Models `Major`, `User`, `Course`, `Section` (`Lecture`, `Tutorial`, `Lab`), `Enrollment`, `CourseAttempt`, `OfferedCourse`, and many-to-many `course_major` relationships with cascading constraints.
- **Real-Time Schedule Clash Detection:** Parses time ranges and prevents overlapping class registrations across lectures, tutorials, and labs before checkout.
- **Eligibility & Prerequisite Validation:** Dynamically filters eligible courses per student based on major, intake, semester progression, and prior course attempts.
- **Shopping-Cart Enrollment & Capacity Tracking:** Supports adding/removing sections to a registration cart, live seat availability validation (`available_seats`, `is_full`), transactional checkout, and course dropping.
- **Smart Timetable Recommendation Engine:** Generates scored, conflict-free schedule previews and template-based timetable recommendations (`get_advisor_recommendations`, `generate_schedule_preview`).
- **Admin Management Console:** Full CRUD workflows for managing majors, courses, sections, semester offerings, students, and enrolled rosters.

## Tech Stack

- **Backend:** Python 3, Flask 3, Flask-SQLAlchemy 3, Werkzeug 3
- **Database:** SQLite (via SQLAlchemy ORM)
- **Templates:** Server-rendered Jinja2 HTML templates
- **Deployment:** Configured for Vercel (`vercel.json`)

## Project Structure

```text
mmu-enrollment/
├── app.py              # Routes, RBAC decorators, clash detection & scheduling engine
├── models.py           # SQLAlchemy ORM schema & relational models
├── setup_db.py         # Database initialization & sample data seeding script
├── templates/          # Student & admin Jinja2 views (dashboard, cart, timetable, admin CRUD)
├── requirements.txt    # Python dependencies
└── vercel.json         # Serverless deployment configuration
```

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/hamedtareqhamed/mmu-enrollment.git
cd mmu-enrollment

# 2. Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Initialize and seed the SQLite database
python setup_db.py

# 5. Run the development server
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

### Demo Credentials (Seeded by `setup_db.py`)

| Role | Username | Password |
| :--- | :--- | :--- |
| **Admin** | `admin` | `admin123` |
| **Student** | `hamed` *(or `mohamed`, `muhannad`, `amir`)* | `student123` |
