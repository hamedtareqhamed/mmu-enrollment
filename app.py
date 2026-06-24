# app.py
# MMU Student Enrollment System Project

import os
from functools import wraps
import random
from flask import (Flask, render_template, redirect, url_for,
                   request, session, flash)
from models import db, User, Course, Section, Enrollment, CourseAttempt, Major, OfferedCourse, SECTION_TYPES, SUB_COMPONENT_TYPES

# Flask App Configuration
app = Flask(__name__)
app.config['SECRET_KEY'] = 'mmu-secret-key-change-in-production'

app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///sample.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)


# Access-Control Decorators

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if session.get('role') != 'admin':
            flash('Access denied. Admins only.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated


# Shared Helpers

def parse_time_range(t_str):
    """Parses e.g. '08:00 - 10:00' into (8, 10)."""
    try:
        parts = t_str.split('-')
        start = int(parts[0].strip().split(':')[0])
        end = int(parts[1].strip().split(':')[0])
        return start, end
    except Exception:
        return 0, 0


def times_overlap(t1_str, t2_str):
    """Returns True if two time range strings overlap."""
    s1, e1 = parse_time_range(t1_str)
    s2, e2 = parse_time_range(t2_str)
    return max(s1, s2) < min(e1, e2)


def get_student_enrollment_map(user_id):
    """
    Build lookup structures for a student's current enrollments.

    Returns:
        enrolled_section_ids (set)  — all section IDs the student holds
        lecture_by_course    (dict) — course_id -> lecture Section object
        subsection_by_lecture(dict) — parent_lecture_id -> sub-section Section object
    """
    records = Enrollment.query.filter_by(user_id=user_id).all()

    enrolled_section_ids  = {e.section_id for e in records}

    lecture_by_course = {}
    subsection_by_lecture = {}

    for e in records:
        sec = e.section
        if not sec:
            continue
        if sec.section_type == 'Lecture':
            lecture_by_course[sec.course_id] = sec
        else:
            # sub-section (Tutorial or Lab)
            subsection_by_lecture[sec.parent_lecture_id] = sec

    return enrolled_section_ids, lecture_by_course, subsection_by_lecture


def check_time_clash(user_id, day, time_str, exclude_ids=None):
    """
    Return the first enrolled Section that clashes with (day, time_str),
    or None if no clash exists.
    """
    exclude_ids = set(exclude_ids or [])
    user_enrollments = Enrollment.query.filter_by(user_id=user_id).all()
    for e in user_enrollments:
        sec = e.section
        if not sec or sec.id in exclude_ids:
            continue
        if sec.day == day and times_overlap(sec.time, time_str):
            return sec
    return None


def get_eligible_courses(student):
    """
    Returns the list of courses the student is eligible to enroll in.
    A course is eligible if:
      1. It is linked to the student's major.
      2. The admin has offered it (via OfferedCourse) for the student's current_semester.
      3. The student has NOT already passed it.
    Failed carry-over courses also appear only if offered in the current semester.
    """
    if not student or not student.major_id:
        return []

    # Get IDs of courses offered for this student's current semester
    offered_ids = {
        oc.course_id
        for oc in OfferedCourse.query.filter_by(semester=student.current_semester).all()
    }

    # Get all courses linked to student's major
    all_major_courses = Course.query.filter(Course.majors.any(id=student.major_id)).all()

    # Get passed course IDs from attempts
    passed_course_ids = set()
    sorted_attempts = sorted(student.attempts, key=lambda a: a.attempted_at)
    for attempt in sorted_attempts:
        if attempt.status == 'Passed':
            passed_course_ids.add(attempt.course_id)
            # If they passed it later, it's no longer failed
        elif attempt.status == 'Failed':
            passed_course_ids.discard(attempt.course_id)

    eligible = []
    for course in all_major_courses:
        if course.id in passed_course_ids:
            continue
        if course.id in offered_ids:
            eligible.append(course)

    return sorted(eligible, key=lambda c: c.course_code)


def get_timetable_grid_data(student_id, cart_dict=None):
    """
    Builds the 2D grid structure, clash list, and cart sections list
    for the student's timetable and cart views.
    """
    if cart_dict is None:
        cart_dict = {}

    DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    HOURS = [
        "08:00 - 09:00", "09:00 - 10:00", "10:00 - 11:00", "11:00 - 12:00",
        "12:00 - 13:00", "13:00 - 14:00", "14:00 - 15:00", "15:00 - 16:00",
        "16:00 - 17:00", "17:00 - 18:00"
    ]

    # Initialize grid
    grid = {hour: {day: [] for day in DAYS} for hour in HOURS}

    # Fetch enrolled sections
    enrolled_records = Enrollment.query.filter_by(user_id=student_id).all()
    enrolled_sections = [r.section for r in enrolled_records if r.section]

    # Fetch cart sections
    cart_sections = []
    for cid_str, val in cart_dict.items():
        lec_id = val.get('lecture_id')
        sub_id = val.get('subsection_id')
        if lec_id:
            lec = db.session.get(Section, lec_id)
            if lec:
                cart_sections.append(lec)
        if sub_id:
            sub = db.session.get(Section, sub_id)
            if sub:
                cart_sections.append(sub)

    # Detect clashes
    all_sections = enrolled_sections + cart_sections
    clash_ids = set()
    for i in range(len(all_sections)):
        for j in range(i + 1, len(all_sections)):
            s1 = all_sections[i]
            s2 = all_sections[j]
            if s1.day == s2.day and times_overlap(s1.time, s2.time):
                clash_ids.add(s1.id)
                clash_ids.add(s2.id)

    # Populate grid
    def add_to_grid(sec, is_cart):
        start_h, end_h = parse_time_range(sec.time)
        is_clash = sec.id in clash_ids

        for hour in HOURS:
            hs, he = parse_time_range(hour)
            if sec.day in grid[hour] and max(start_h, hs) < min(end_h, he):
                grid[hour][sec.day].append({
                    'section': sec,
                    'course': sec.course,
                    'is_cart': is_cart,
                    'is_clash': is_clash,
                    'duration': sec.time
                })

    for sec in enrolled_sections:
        add_to_grid(sec, is_cart=False)

    for sec in cart_sections:
        add_to_grid(sec, is_cart=True)

    return grid, clash_ids, cart_sections


def get_advisor_recommendations(student_id, eligible_courses, enrolled_sections, cart_sections):
    """
    Detects courses in student's eligibility catalog where all combinations clash
    with the current schedule (enrolled + cart). Generates drop-and-swap suggestions.
    """
    current_schedule = enrolled_sections + cart_sections
    fully_clashing_courses = []
    advisor_suggestions = {}

    for course in eligible_courses:
        # Generate all combinations of sections
        combinations = []
        if len(course.sub_sections) == 0:
            for lec in course.lecture_sections:
                combinations.append((lec, None))
        else:
            for lec in course.lecture_sections:
                for sub in course.sub_sections:
                    if sub.parent_lecture_id == lec.id:
                        combinations.append((lec, sub))

        if not combinations:
            continue

        # Check if there is at least one clean combo
        has_clean_slot = False
        for lec, sub in combinations:
            clash = False
            for s in current_schedule:
                if s.day == lec.day and times_overlap(s.time, lec.time):
                    clash = True
                    break
                if sub and s.day == sub.day and times_overlap(s.time, sub.time):
                    clash = True
                    break
            if not clash:
                has_clean_slot = True
                break

        if not has_clean_slot:
            fully_clashing_courses.append(course.id)

            # Build advisor suggestions
            suggestions = []
            schedule_by_course = {}
            for s in current_schedule:
                if s.course_id not in schedule_by_course:
                    schedule_by_course[s.course_id] = []
                schedule_by_course[s.course_id].append(s)

            for clash_course_id, clash_secs in schedule_by_course.items():
                clash_course = clash_secs[0].course
                # Exclude this course's sections from schedule
                reduced_schedule = [s for s in current_schedule if s.course_id != clash_course_id]

                for target_lec, target_sub in combinations:
                    clash_with_reduced = False
                    for s in reduced_schedule:
                        if s.day == target_lec.day and times_overlap(s.time, target_lec.time):
                            clash_with_reduced = True
                            break
                        if target_sub and s.day == target_sub.day and times_overlap(s.time, target_sub.time):
                            clash_with_reduced = True
                            break

                    if not clash_with_reduced:
                        # Dropping the course helps! Find alternative slots for the clashing course
                        temp_schedule = reduced_schedule + [target_lec]
                        if target_sub:
                            temp_schedule.append(target_sub)

                        clash_combinations = []
                        if len(clash_course.sub_sections) == 0:
                            for alt_lec in clash_course.lecture_sections:
                                clash_combinations.append((alt_lec, None))
                        else:
                            for alt_lec in clash_course.lecture_sections:
                                for alt_sub in clash_course.sub_sections:
                                    if alt_sub.parent_lecture_id == alt_lec.id:
                                        clash_combinations.append((alt_lec, alt_sub))

                        alt_options = []
                        for alt_l, alt_s in clash_combinations:
                            if alt_l.id in [s.id for s in clash_secs]:
                                continue
                            alt_clash = False
                            for s in temp_schedule:
                                if s.day == alt_l.day and times_overlap(s.time, alt_l.time):
                                    alt_clash = True
                                    break
                                if alt_s and s.day == alt_s.day and times_overlap(s.time, alt_s.time):
                                    alt_clash = True
                                    break
                            if not alt_clash:
                                add_secs = [alt_l]
                                if alt_s:
                                    add_secs.append(alt_s)
                                alt_options.append(add_secs)

                        for opt in alt_options:
                            suggestions.append({
                                'clash_course': clash_course.course_code,
                                'add_sections': opt,
                                'target_lec': target_lec,
                                'target_sub': target_sub
                            })

            advisor_suggestions[course.id] = suggestions[:3]

    return fully_clashing_courses, advisor_suggestions


def generate_schedule_preview(eligible_courses, template_name):
    """
    Generates a schedule template preview from eligible courses.
    Returns (best_comb, grid, clash_ids).
    """
    course_options = []
    for course in eligible_courses:
        opts = []
        if len(course.sub_sections) == 0:
            for lec in course.lecture_sections:
                opts.append({'course': course, 'lecture': lec, 'subsection': None})
        else:
            for lec in course.lecture_sections:
                for sub in course.sub_sections:
                    if sub.parent_lecture_id == lec.id:
                        opts.append({'course': course, 'lecture': lec, 'subsection': sub})
        if opts:
            course_options.append(opts)

    if not course_options:
        return [], {}, set()

    import itertools
    best_comb = None
    min_clashes = 999
    max_preference_score = -999

    def get_option_score(opt):
        score = 0
        lec = opt['lecture']
        sub = opt['subsection']

        def get_start_h(t_str):
            try:
                return int(t_str.split('-')[0].strip().split(':')[0])
            except:
                return 12

        l_h = get_start_h(lec.time)
        s_h = get_start_h(sub.time) if sub else None

        if template_name == 'morning':
            if l_h < 12: score += 10
            if s_h is not None and s_h < 12: score += 10
        elif template_name == 'evening':
            if l_h >= 12: score += 10
            if s_h is not None and s_h >= 12: score += 10
        elif template_name == 'compact':
            if lec.day in ('Monday', 'Wednesday'): score += 10
            if sub and sub.day in ('Monday', 'Wednesday'): score += 10
        return score

    # Limit product search to prevent CPU spikes
    all_combs = itertools.product(*course_options)
    for comb in all_combs:
        clashes = 0
        sections = []
        for opt in comb:
            sections.append(opt['lecture'])
            if opt['subsection']:
                sections.append(opt['subsection'])

        clashing_sec_ids = set()
        for i in range(len(sections)):
            for j in range(i + 1, len(sections)):
                s1 = sections[i]
                s2 = sections[j]
                if s1.day == s2.day and times_overlap(s1.time, s2.time):
                    clashing_sec_ids.add(s1.id)
                    clashing_sec_ids.add(s2.id)
                    clashes += 1

        pref_score = sum(get_option_score(opt) for opt in comb)
        if (clashes < min_clashes) or (clashes == min_clashes and pref_score > max_preference_score):
            min_clashes = clashes
            max_preference_score = pref_score
            best_comb = comb

    DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    HOURS = [
        "08:00 - 09:00", "09:00 - 10:00", "10:00 - 11:00", "11:00 - 12:00",
        "12:00 - 13:00", "13:00 - 14:00", "14:00 - 15:00", "15:00 - 16:00",
        "16:00 - 17:00", "17:00 - 18:00"
    ]
    grid = {hour: {day: [] for day in DAYS} for hour in HOURS}
    clash_ids = set()

    if best_comb:
        sections = []
        for opt in best_comb:
            sections.append(opt['lecture'])
            if opt['subsection']:
                sections.append(opt['subsection'])
        for i in range(len(sections)):
            for j in range(i + 1, len(sections)):
                s1 = sections[i]
                s2 = sections[j]
                if s1.day == s2.day and times_overlap(s1.time, s2.time):
                    clash_ids.add(s1.id)
                    clash_ids.add(s2.id)

        for opt in best_comb:
            course = opt['course']
            lec = opt['lecture']
            sub = opt['subsection']

            def add_to_grid(sec):
                start_h, end_h = parse_time_range(sec.time)
                is_clash = sec.id in clash_ids
                for hour in HOURS:
                    hs, he = parse_time_range(hour)
                    if sec.day in grid[hour] and max(start_h, hs) < min(end_h, he):
                        grid[hour][sec.day].append({
                            'course': course,
                            'section': sec,
                            'is_clash': is_clash
                        })
            add_to_grid(lec)
            if sub:
                add_to_grid(sub)

    return best_comb, grid, clash_ids


# Authentication Routes

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = User.query.filter_by(username=username).first()

        if user and user.check_password(password):
            session['user_id'] = user.id
            session['username'] = user.username
            session['full_name'] = user.full_name
            session['role'] = user.role
            if user.role == 'student' and user.major:
                session['major_code'] = user.major.code
                session['major_name'] = user.major.name
            else:
                session['major_code'] = None
                session['major_name'] = None
            flash(f'Welcome back, {user.full_name}!', 'success')
            return redirect(url_for('dashboard'))

        flash('Invalid username or password.', 'danger')

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        full_name = request.form.get('full_name', '').strip()
        major_id = request.form.get('major_id')
        intake = request.form.get('intake', 'March Intake')
        password = request.form.get('password', '')

        def int_val(v):
            try: return int(v)
            except: return None

        if not username or not full_name or not major_id or not password:
            flash("All fields are required.", "danger")
        elif User.query.filter_by(username=username).first():
            flash("Username already exists.", "danger")
        else:
            user = User(
                username=username,
                full_name=full_name,
                major_id=int_val(major_id),
                intake=intake,
                role='student',
                current_semester=1
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash("Registration successful. Please log in.", "success")
            return redirect(url_for('login'))

    majors = Major.query.order_by(Major.code).all()
    return render_template('register.html', majors=majors)


# Dashboard Router

@app.route('/dashboard')
@login_required
def dashboard():
    if session.get('role') == 'admin':
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('student_dashboard'))


# Student Routes

@app.route('/student/dashboard')
@login_required
def student_dashboard():
    student_id = session['user_id']
    student = db.session.get(User, student_id)
    if not student or student.role != 'student':
        flash("Student not found.", "danger")
        return redirect(url_for('login'))

    eligible_courses = get_eligible_courses(student)

    # Check for schedule previews query
    generate = request.args.get('generate')
    show_generated = False
    previews = {}

    DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    HOURS = [
        "08:00 - 09:00", "09:00 - 10:00", "10:00 - 11:00", "11:00 - 12:00",
        "12:00 - 13:00", "13:00 - 14:00", "14:00 - 15:00", "15:00 - 16:00",
        "16:00 - 17:00", "17:00 - 18:00"
    ]

    if generate == '1':
        show_generated = True
        for t_type in ['morning', 'evening', 'compact']:
            _, grid, clash_ids = generate_schedule_preview(eligible_courses, t_type)
            previews[t_type] = {
                'grid': grid,
                'clash_ids': list(clash_ids)
            }

    # Enrollments lookup
    enrolled_section_ids, lecture_by_course, subsection_by_lecture = get_student_enrollment_map(student_id)

    # Cart lookup
    cart_dict = session.get('cart', {})
    cart_sections = []
    for cid_str, val in cart_dict.items():
        lec = db.session.get(Section, val['lecture_id'])
        if lec:
            cart_sections.append(lec)
        if val.get('subsection_id'):
            sub = db.session.get(Section, val['subsection_id'])
            if sub:
                cart_sections.append(sub)

    enrolled_sections = [db.session.get(Section, eid) for eid in enrolled_section_ids if db.session.get(Section, eid)]
    current_schedule = enrolled_sections + cart_sections

    # Calculate clashing section IDs for catalog UI
    clashing_section_ids = set()
    for s in Section.query.all():
        for cs in current_schedule:
            if s.id == cs.id:
                continue
            if s.day == cs.day and times_overlap(s.time, cs.time):
                clashing_section_ids.add(s.id)

    # Advisor Recommendations
    fully_clashing_courses, advisor_suggestions = get_advisor_recommendations(
        student_id, eligible_courses, enrolled_sections, cart_sections
    )

    return render_template(
        'student_dashboard.html',
        student=student,
        courses=eligible_courses,
        enrolled_section_ids=enrolled_section_ids,
        lecture_by_course=lecture_by_course,
        subsection_by_lecture=subsection_by_lecture,
        cart=cart_dict,
        show_generated=show_generated,
        previews=previews,
        DAYS=DAYS,
        HOURS=HOURS,
        clashing_section_ids=list(clashing_section_ids),
        fully_clashing_courses=fully_clashing_courses,
        advisor_suggestions=advisor_suggestions
    )


# Cart Management

@app.route('/student/cart')
@login_required
def view_cart():
    student_id = session['user_id']
    student = db.session.get(User, student_id)
    if not student or student.role != 'student':
        flash("Student not found.", "danger")
        return redirect(url_for('login'))

    cart_dict = session.get('cart', {})
    cart_courses = []
    for cid_str, val in cart_dict.items():
        course = db.session.get(Course, int(cid_str))
        if course:
            lecture = db.session.get(Section, val['lecture_id'])
            subsection = db.session.get(Section, val['subsection_id']) if val.get('subsection_id') else None
            cart_courses.append({
                'course': course,
                'lecture': lecture,
                'subsection': subsection
            })

    DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    HOURS = [
        "08:00 - 09:00", "09:00 - 10:00", "10:00 - 11:00", "11:00 - 12:00",
        "12:00 - 13:00", "13:00 - 14:00", "14:00 - 15:00", "15:00 - 16:00",
        "16:00 - 17:00", "17:00 - 18:00"
    ]

    grid, clash_ids, _ = get_timetable_grid_data(student_id, cart_dict)

    return render_template(
        'cart.html',
        cart_courses=cart_courses,
        clashing_section_ids=list(clash_ids),
        days=DAYS,
        hours=HOURS,
        grid=grid
    )


@app.route('/student/cart/add', methods=['POST'])
@login_required
def cart_add():
    try:
        course_id = request.form.get('course_id')
        lecture_id = request.form.get('lecture_id')
        subsection_id = request.form.get('subsection_id')

        if not course_id or not lecture_id:
            flash("Invalid registration request.", "danger")
            return redirect(url_for('student_dashboard'))

        course = db.session.get(Course, int(course_id))
        lecture = db.session.get(Section, int(lecture_id))

        if not course or not lecture:
            flash("Selected course or section not found.", "danger")
            return redirect(url_for('student_dashboard'))

        # If sub-sections exist, make sure one was selected
        has_subs = len(course.sub_sections) > 0
        sub_sec = None
        if has_subs:
            if not subsection_id:
                flash(f"You must select a {course.sub_component_type} section.", "warning")
                return redirect(url_for('student_dashboard'))
            sub_sec = db.session.get(Section, int(subsection_id))
            if not sub_sec or sub_sec.parent_lecture_id != lecture.id:
                flash("Invalid sub-section selection.", "danger")
                return redirect(url_for('student_dashboard'))

        if 'cart' not in session:
            session['cart'] = {}

        cart = dict(session['cart'])
        cart[str(course_id)] = {
            'lecture_id': lecture.id,
            'subsection_id': sub_sec.id if sub_sec else None
        }
        session['cart'] = cart
        flash(f"Added {course.course_code} to your Registration Cart.", "success")
    except Exception as e:
        flash(f"Error adding to cart: {str(e)}", "danger")

    return redirect(url_for('student_dashboard'))


@app.route('/student/cart/remove/<int:course_id>', methods=['POST'])
@login_required
def cart_remove(course_id):
    if 'cart' in session:
        cart = dict(session['cart'])
        if str(course_id) in cart:
            cart.pop(str(course_id))
            session['cart'] = cart
            flash("Removed course from Registration Cart.", "info")
    return redirect(request.referrer or url_for('view_cart'))


@app.route('/student/cart/clear', methods=['POST'])
@login_required
def cart_clear():
    if 'cart' in session:
        session.pop('cart')
    flash("Cart cleared.", "info")
    return redirect(url_for('view_cart'))


@app.route('/student/cart/checkout', methods=['POST'])
@login_required
def cart_checkout():
    student_id = session['user_id']
    if 'cart' not in session or not session['cart']:
        flash("Your cart is empty.", "warning")
        return redirect(url_for('view_cart'))

    cart = session['cart']
    sections_to_enroll = []
    enrolled_section_ids, lecture_by_course, subsection_by_lecture = get_student_enrollment_map(student_id)

    # Validate items in the cart
    for cid_str, val in cart.items():
        course_id = int(cid_str)
        course = db.session.get(Course, course_id)
        if not course:
            flash(f"Course ID {course_id} not found.", "danger")
            return redirect(url_for('view_cart'))

        if course.id in lecture_by_course:
            flash(f"You are already enrolled in {course.course_code}. Drop it first to switch sections.", "warning")
            return redirect(url_for('view_cart'))

        lec_id = val['lecture_id']
        sub_id = val['subsection_id']

        lec = db.session.get(Section, lec_id)
        if not lec:
            flash("Selected Lecture not found.", "danger")
            return redirect(url_for('view_cart'))
        if lec.is_full:
            flash(f"Lecture {lec.section_name} of {course.course_code} is full.", "danger")
            return redirect(url_for('view_cart'))
        sections_to_enroll.append(lec)

        if sub_id:
            sub = db.session.get(Section, sub_id)
            if not sub:
                flash("Selected sub-section not found.", "danger")
                return redirect(url_for('view_cart'))
            if sub.is_full:
                flash(f"{sub.section_type} {sub.section_name} of {course.course_code} is full.", "danger")
                return redirect(url_for('view_cart'))
            sections_to_enroll.append(sub)

    # Perform clash check
    active_sections = [db.session.get(Section, eid) for eid in enrolled_section_ids if db.session.get(Section, eid)]
    all_sections = active_sections + sections_to_enroll

    for i in range(len(all_sections)):
        for j in range(i + 1, len(all_sections)):
            s1 = all_sections[i]
            s2 = all_sections[j]
            if s1.day == s2.day and times_overlap(s1.time, s2.time):
                flash(f"Schedule clash between {s1.course.course_code} ({s1.section_name}) and {s2.course.course_code} ({s2.section_name}) on {s1.day} at {s1.time}.", "danger")
                return redirect(url_for('view_cart'))

    # All validations passed, insert atomically
    try:
        for sec in sections_to_enroll:
            db.session.add(Enrollment(user_id=student_id, section_id=sec.id))
        db.session.commit()
        session.pop('cart')
        flash("Successfully registered all courses in your cart!", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Database error during registration: {str(e)}", "danger")

    return redirect(url_for('timetable'))


# Timetable & Dropping & Templates & Semester Progression

@app.route('/student/timetable')
@login_required
def timetable():
    student_id = session['user_id']
    student = db.session.get(User, student_id)
    if not student or student.role != 'student':
        flash("Student not found.", "danger")
        return redirect(url_for('login'))

    cart_dict = session.get('cart', {})
    DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    HOURS = [
        "08:00 - 09:00", "09:00 - 10:00", "10:00 - 11:00", "11:00 - 12:00",
        "12:00 - 13:00", "13:00 - 14:00", "14:00 - 15:00", "15:00 - 16:00",
        "16:00 - 17:00", "17:00 - 18:00"
    ]

    grid, clash_ids, cart_sections = get_timetable_grid_data(student_id, cart_dict)
    enrollments = Enrollment.query.filter_by(user_id=student_id).all()

    return render_template(
        'timetable.html',
        enrollments=enrollments,
        cart_sections=cart_sections,
        clashing_section_ids=list(clash_ids),
        days=DAYS,
        hours=HOURS,
        grid=grid
    )


@app.route('/student/drop/<int:lecture_id>', methods=['POST'])
@login_required
def drop(lecture_id):
    student_id = session['user_id']
    lecture = db.session.get(Section, lecture_id)

    if not lecture or lecture.section_type != 'Lecture':
        flash('Invalid drop request: must target a Lecture section.', 'danger')
        return redirect(url_for('timetable'))

    lec_enrollment = Enrollment.query.filter_by(
        user_id=student_id, section_id=lecture_id
    ).first()

    if not lec_enrollment:
        flash('You are not enrolled in this Lecture.', 'warning')
        return redirect(url_for('timetable'))

    dropped = [f'{lecture.section_name} (Lecture)']
    db.session.delete(lec_enrollment)

    # Cascade: drop child sub-sections for this user
    child_ids = [s.id for s in lecture.child_sections]
    if child_ids:
        child_records = Enrollment.query.filter(
            Enrollment.user_id == student_id,
            Enrollment.section_id.in_(child_ids)
        ).all()
        for ce in child_records:
            dropped.append(f'{ce.section.section_name} ({ce.section.section_type})')
            db.session.delete(ce)

    db.session.commit()
    flash(f'Dropped from {lecture.course.course_name}: ' + ', '.join(dropped) + '.', 'info')
    return redirect(url_for('timetable'))


@app.route('/student/apply_template/<template_name>', methods=['POST'])
@login_required
def apply_template(template_name):
    student_id = session['user_id']
    student = db.session.get(User, student_id)
    if not student or student.role != 'student':
        flash("Student not found.", "danger")
        return redirect(url_for('login'))

    eligible_courses = get_eligible_courses(student)
    best_comb, _, _ = generate_schedule_preview(eligible_courses, template_name)

    if not best_comb:
        flash("No template could be generated.", "danger")
        return redirect(url_for('student_dashboard'))

    cart = {}
    for opt in best_comb:
        course = opt['course']
        lec = opt['lecture']
        sub = opt['subsection']
        cart[str(course.id)] = {
            'lecture_id': lec.id,
            'subsection_id': sub.id if sub else None
        }
    session['cart'] = cart
    flash(f"Loaded {template_name.capitalize()} schedule template into your cart. Review and register!", "success")
    return redirect(url_for('view_cart'))


# Admin Routes

@app.route('/admin/dashboard')
@login_required
@admin_required
def admin_dashboard():
    courses = Course.query.order_by(Course.course_code).all()
    return render_template('admin_dashboard.html', courses=courses)


@app.route('/admin/course/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add_course():
    DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
    if request.method == 'POST':
        course_code = request.form.get('course_code', '').strip().upper()
        course_name = request.form.get('course_name', '').strip()
        credit_hours = request.form.get('credit_hours', '3').strip()
        description = request.form.get('description', '').strip()
        semester = request.form.get('semester', '1').strip()

        section_name = request.form.get('section_name', '').strip()
        day = request.form.get('day', '').strip()
        time = request.form.get('time', '').strip()
        venue = request.form.get('venue', '').strip()
        max_capacity = request.form.get('max_capacity', '').strip()

        missing = [
            f for f, v in {
                'Course Code': course_code,
                'Course Name': course_name,
                'Section Name': section_name,
                'Day': day,
                'Time': time,
                'Venue': venue,
                'Max Capacity': max_capacity,
            }.items() if not v
        ]
        if missing:
            flash(f'Missing required fields: {", ".join(missing)}.', 'danger')
            return render_template('add_course.html', days=DAYS)

        try:
            max_capacity = int(max_capacity)
            credit_hours = int(credit_hours)
            sem_num = int(semester)
            if max_capacity < 1 or credit_hours < 1 or sem_num < 1 or sem_num > 6:
                raise ValueError
        except ValueError:
            flash('Credit hours, semester (1-6) and max capacity must be positive integers.', 'danger')
            return render_template('add_course.html', days=DAYS)

        if day not in DAYS:
            flash('Please select a valid day.', 'danger')
            return render_template('add_course.html', days=DAYS)

        if Course.query.filter_by(course_code=course_code).first():
            flash(f'Course code "{course_code}" already exists.', 'danger')
            return render_template('add_course.html', days=DAYS)

        course = Course(
            course_code=course_code,
            course_name=course_name,
            credit_hours=credit_hours,
            description=description,
            semester=sem_num,
            sub_component_type=None
        )
        db.session.add(course)
        db.session.flush()

        section = Section(
            section_name=section_name,
            section_type='Lecture',
            day=day,
            time=time,
            venue=venue,
            max_capacity=max_capacity,
            course_id=course.id,
            parent_lecture_id=None
        )
        db.session.add(section)
        db.session.commit()

        flash(f'Course "{course_name}" created with Lecture "{section_name}".', 'success')
        return redirect(url_for('admin_dashboard'))

    return render_template('add_course.html', days=DAYS)


@app.route('/admin/course/edit/<int:course_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_course(course_id):
    course = db.session.get(Course, course_id)
    if not course:
        flash("Course not found.", "danger")
        return redirect(url_for('admin_dashboard'))

    if request.method == 'POST':
        course_code = request.form.get('course_code', '').strip().upper()
        course_name = request.form.get('course_name', '').strip()
        credit_hours = int(request.form.get('credit_hours', '3'))
        semester = int(request.form.get('semester', '1'))
        description = request.form.get('description', '').strip()
        major_ids = request.form.getlist('majors')

        if not course_code or not course_name:
            flash("Course code and name are required.", "danger")
        else:
            course.course_code = course_code
            course.course_name = course_name
            course.credit_hours = credit_hours
            course.semester = semester
            course.description = description

            course.majors = [db.session.get(Major, int(mid)) for mid in major_ids if db.session.get(Major, int(mid))]
            db.session.commit()
            flash("Course updated successfully.", "success")
            return redirect(url_for('admin_dashboard'))

    majors = Major.query.all()
    return render_template('edit_course.html', course=course, majors=majors)


@app.route('/admin/course/delete/<int:course_id>', methods=['POST'])
@login_required
@admin_required
def delete_course(course_id):
    course = db.session.get(Course, course_id)
    if not course:
        flash("Course not found.", "danger")
    else:
        db.session.delete(course)
        db.session.commit()
        flash("Course deleted successfully.", "success")
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/course/<int:course_id>/add_section', methods=['GET', 'POST'])
@login_required
@admin_required
def add_section(course_id):
    DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
    course = db.session.get(Course, course_id)
    if not course:
        flash('Course not found.', 'danger')
        return redirect(url_for('admin_dashboard'))

    lecture_sections = course.lecture_sections

    if request.method == 'POST':
        section_name = request.form.get('section_name', '').strip()
        section_type = request.form.get('section_type', '').strip()
        day = request.form.get('day', '').strip()
        time = request.form.get('time', '').strip()
        venue = request.form.get('venue', '').strip()
        max_capacity = request.form.get('max_capacity', '').strip()
        parent_lecture_id = request.form.get('parent_lecture_id', '').strip() or None

        def _render(msg, category='danger'):
            flash(msg, category)
            return render_template(
                'add_section.html', course=course,
                lecture_sections=lecture_sections, days=DAYS
            )

        missing = [
            f for f, v in {
                'Section Name': section_name,
                'Section Type': section_type,
                'Day': day,
                'Time': time,
                'Venue': venue,
                'Max Capacity': max_capacity,
            }.items() if not v
        ]
        if missing:
            return _render(f'Missing required fields: {", ".join(missing)}.')

        if section_type not in SECTION_TYPES:
            return _render(f'Invalid section type "{section_type}".')

        if day not in DAYS:
            return _render('Please select a valid day.')

        try:
            max_capacity = int(max_capacity)
            if max_capacity < 1:
                raise ValueError
        except ValueError:
            return _render('Max capacity must be a positive integer.')

        resolved_parent_id = None
        if section_type in ('Tutorial', 'Lab'):
            if course.sub_component_type and course.sub_component_type != section_type:
                return _render(
                    f'This course already uses {course.sub_component_type} sections. '
                    f'You cannot add a {section_type} section.'
                )

            if not parent_lecture_id:
                return _render(f'A {section_type} section must be linked to a parent Lecture.')

            try:
                parent_lec = db.session.get(Section, int(parent_lecture_id))
            except (TypeError, ValueError):
                return _render('Invalid parent Lecture ID.')

            if not parent_lec or parent_lec.course_id != course.id or parent_lec.section_type != 'Lecture':
                return _render('The selected parent is not a valid Lecture for this course.')

            resolved_parent_id = parent_lec.id

        # Schedule conflict check within the course
        conflict = next((s for s in course.sections if s.day == day and s.time == time), None)
        if conflict:
            return _render(f'Schedule conflict: "{conflict.section_name}" ({conflict.section_type}) is already on {day} at {time}.')

        section = Section(
            section_name=section_name,
            section_type=section_type,
            day=day,
            time=time,
            venue=venue,
            max_capacity=max_capacity,
            course_id=course.id,
            parent_lecture_id=resolved_parent_id
        )
        db.session.add(section)

        if section_type in ('Tutorial', 'Lab') and not course.sub_component_type:
            course.sub_component_type = section_type

        db.session.commit()
        flash(f'{section_type} "{section_name}" added to "{course.course_name}".', 'success')
        return redirect(url_for('admin_dashboard'))

    return render_template(
        'add_section.html', course=course,
        lecture_sections=lecture_sections, days=DAYS
    )


@app.route('/admin/section/<int:section_id>/students')
@login_required
@admin_required
def view_enrolled_students(section_id):
    section = db.session.get(Section, section_id)
    if not section:
        flash('Section not found.', 'danger')
        return redirect(url_for('admin_dashboard'))

    enrollments = (
        Enrollment.query
        .filter_by(section_id=section_id)
        .join(User)
        .order_by(User.full_name)
        .all()
    )
    return render_template(
        'enrolled_students.html',
        section=section,
        enrollments=enrollments
    )


@app.route('/admin/majors', methods=['GET', 'POST'])
@login_required
@admin_required
def manage_majors():
    if request.method == 'POST':
        code = request.form.get('code', '').strip().upper()
        name = request.form.get('name', '').strip()
        if not code or not name:
            flash("Major code and name are required.", "danger")
        elif Major.query.filter_by(code=code).first():
            flash(f"Major code '{code}' already exists.", "danger")
        else:
            major = Major(code=code, name=name)
            db.session.add(major)
            db.session.commit()
            flash(f"Major '{name}' added successfully.", "success")

    majors = Major.query.order_by(Major.code).all()
    return render_template('manage_majors.html', majors=majors)


@app.route('/admin/major/delete/<int:major_id>', methods=['POST'])
@login_required
@admin_required
def delete_major(major_id):
    major = db.session.get(Major, major_id)
    if not major:
        flash("Major not found.", "danger")
    else:
        for user in major.users:
            user.major_id = None
        db.session.delete(major)
        db.session.commit()
        flash("Major deleted successfully.", "success")
    return redirect(url_for('manage_majors'))


# ── Admin: Offered Courses Management ──────────────────────────────────────

@app.route('/admin/offered-courses')
@login_required
@admin_required
def manage_offered_courses():
    """Admin page to control which courses are offered each semester."""
    selected_semester = request.args.get('semester', 1, type=int)
    all_courses = Course.query.order_by(Course.semester, Course.course_code).all()
    offered = OfferedCourse.query.filter_by(semester=selected_semester).all()
    offered_ids = {oc.course_id for oc in offered}

    return render_template(
        'manage_offered_courses.html',
        all_courses=all_courses,
        offered_ids=offered_ids,
        selected_semester=selected_semester,
        semesters=range(1, 7)
    )


@app.route('/admin/offered-courses/toggle', methods=['POST'])
@login_required
@admin_required
def toggle_offered_course():
    """Add or remove a course from the offered list for a given semester."""
    course_id = request.form.get('course_id', type=int)
    semester = request.form.get('semester', type=int)
    action = request.form.get('action', 'add')

    if not course_id or not semester:
        flash("Invalid request.", "danger")
        return redirect(url_for('manage_offered_courses', semester=semester or 1))

    course = db.session.get(Course, course_id)
    if not course:
        flash("Course not found.", "danger")
        return redirect(url_for('manage_offered_courses', semester=semester))

    existing = OfferedCourse.query.filter_by(course_id=course_id, semester=semester).first()

    if action == 'add' and not existing:
        db.session.add(OfferedCourse(course_id=course_id, semester=semester))
        db.session.commit()
        flash(f"'{course.course_code}' is now offered in Semester {semester}.", "success")
    elif action == 'remove' and existing:
        db.session.delete(existing)
        db.session.commit()
        flash(f"'{course.course_code}' removed from Semester {semester} offerings.", "warning")

    return redirect(url_for('manage_offered_courses', semester=semester))


# ── Admin: Student Semester Management ─────────────────────────────────────

@app.route('/admin/students')
@login_required
@admin_required
def manage_students():
    """Admin page to manage student semester levels."""
    students = User.query.filter_by(role='student').order_by(User.username).all()
    return render_template('manage_students.html', students=students)


@app.route('/admin/student/<int:student_id>/set-semester', methods=['POST'])
@login_required
@admin_required
def set_student_semester(student_id):
    """Admin sets a student's current semester."""
    student = db.session.get(User, student_id)
    if not student or student.role != 'student':
        flash("Student not found.", "danger")
        return redirect(url_for('manage_students'))

    new_semester = request.form.get('semester', type=int)
    if not new_semester or new_semester < 1 or new_semester > 6:
        flash("Invalid semester value (must be 1-6).", "danger")
        return redirect(url_for('manage_students'))

    student.current_semester = new_semester
    db.session.commit()
    flash(f"'{student.full_name}' promoted to Semester {new_semester}.", "success")
    return redirect(url_for('manage_students'))


# Database Seeding

def seed_database():
    """Populates initial database values including Majors, student users, and courses."""
    if not User.query.first():
        # Seed Majors first
        se_major = Major(code='SE', name='Bachelor of Computer Science (Hons.) Software Engineering')
        ds_major = Major(code='DS', name='Bachelor of Computer Science (Hons.) Data Science')
        cs_major = Major(code='CS', name='Bachelor of Computer Science (Hons.) Cybersecurity')
        it_major = Major(code='IT', name='Bachelor of Information Technology (Hons.) Information Technology')
        db.session.add_all([se_major, ds_major, cs_major, it_major])
        db.session.commit()

        # Seed Users
        admin = User(username='admin', full_name='System Administrator', role='admin')
        admin.set_password('admin123')

        members = [
            ('hamed', 'hamed albazeli', 'student123', se_major.id),
            ('mohamed', 'Mohamed Amer Hassan', 'student123', ds_major.id),
            ('muhannad', 'Gharawi, Muhannad Mohammed', 'student123', cs_major.id),
            ('amir', 'Amir Taha', 'student123', it_major.id),
        ]
        users = [admin]
        for uname, fname, pwd, mid in members:
            sem = 2 if uname == 'hamed' else 1  # hamed already completed Semester 1
            u = User(username=uname, full_name=fname, role='student', major_id=mid, intake='March Intake', current_semester=sem)
            u.set_password(pwd)
            users.append(u)

        db.session.add_all(users)
        db.session.commit()
        print('[Seed] Admin, Majors, and 4 student accounts created.')

    if not Course.query.first():
        se_major = Major.query.filter_by(code='SE').first()
        ds_major = Major.query.filter_by(code='DS').first()
        cs_major = Major.query.filter_by(code='CS').first()
        it_major = Major.query.filter_by(code='IT').first()

        courses_data = [
            # Semester 1
            {
                'code': 'CS101', 'name': 'Introduction to Programming', 'credits': 3, 'semester': 1,
                'description': 'Fundamentals of programming using Python.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Monday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 1', 'capacity': 120, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Monday', 'time': '10:00 - 11:00', 'venue': 'Room A101', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Monday', 'time': '11:00 - 13:00', 'venue': 'Auditorium 1', 'capacity': 120, 'parent': None},
                    {'name': 'Tutorial B1', 'type': 'Tutorial', 'day': 'Monday', 'time': '13:00 - 14:00', 'venue': 'Room A101', 'capacity': 30, 'parent': 'Lecture B'},
                    {'name': 'Lecture C', 'type': 'Lecture', 'day': 'Tuesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 1', 'capacity': 120, 'parent': None},
                    {'name': 'Tutorial C1', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '10:00 - 11:00', 'venue': 'Room A101', 'capacity': 30, 'parent': 'Lecture C'},
                ]
            },
            {
                'code': 'MAT101', 'name': 'Calculus and Algebra', 'credits': 3, 'semester': 1,
                'description': 'Limits, derivatives, integrals, and matrices.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Monday', 'time': '11:00 - 13:00', 'venue': 'Auditorium 1', 'capacity': 120, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Monday', 'time': '13:00 - 14:00', 'venue': 'Room A101', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Monday', 'time': '11:00 - 13:00', 'venue': 'Auditorium 1', 'capacity': 120, 'parent': None},
                    {'name': 'Tutorial B1', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '14:00 - 15:00', 'venue': 'Room A101', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            {
                'code': 'TME101', 'name': 'Time Clash Test', 'credits': 3, 'semester': 1,
                'description': 'Clashes with CS101 Lecture A (Monday 08:00 - 10:00)', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture 1', 'type': 'Lecture', 'day': 'Monday', 'time': '08:00 - 10:00', 'venue': 'Hall X', 'capacity': 50, 'parent': None},
                    {'name': 'Lab 1', 'type': 'Lab', 'day': 'Saturday', 'time': '14:00 - 16:00', 'venue': 'Lab Y', 'capacity': 50, 'parent': 'Lecture 1'},
                ]
            },
            {
                'code': 'PHY101', 'name': 'Physics for Computing', 'credits': 3, 'semester': 1,
                'description': 'Basic semiconductor physics and electronics principles.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Wednesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Wednesday', 'time': '10:00 - 11:00', 'venue': 'Room A103', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Tutorial A2', 'type': 'Tutorial', 'day': 'Thursday', 'time': '10:00 - 11:00', 'venue': 'Room A103', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Wednesday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial B1', 'type': 'Tutorial', 'day': 'Wednesday', 'time': '16:00 - 17:00', 'venue': 'Room A103', 'capacity': 30, 'parent': 'Lecture B'},
                    {'name': 'Tutorial B2', 'type': 'Tutorial', 'day': 'Thursday', 'time': '16:00 - 17:00', 'venue': 'Room A103', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            {
                'code': 'ENG101', 'name': 'Technical Communication', 'credits': 3, 'semester': 1,
                'description': 'Developing formal writing and speaking skills.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Tuesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '10:00 - 11:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Tuesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial B1', 'type': 'Tutorial', 'day': 'Thursday', 'time': '13:00 - 14:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            # Semester 2
            {
                'code': 'AI101', 'name': 'Introduction to AI', 'credits': 3, 'semester': 2,
                'description': 'Search algorithms, machine learning basics, and logic programming.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Tuesday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '12:00 - 13:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Tutorial A2', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '13:00 - 14:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Tuesday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial B1', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '16:00 - 17:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture B'},
                    {'name': 'Tutorial B2', 'type': 'Tutorial', 'day': 'Thursday', 'time': '10:00 - 11:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            {
                'code': 'CS102', 'name': 'Object Oriented Programming', 'credits': 3, 'semester': 2,
                'description': 'Classes, inheritance, polymorphism, and abstraction using C++.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Wednesday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Wednesday', 'time': '12:00 - 14:00', 'venue': 'Lab C101', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lab A2', 'type': 'Lab', 'day': 'Wednesday', 'time': '14:00 - 16:00', 'venue': 'Lab C101', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Wednesday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab B1', 'type': 'Lab', 'day': 'Wednesday', 'time': '16:00 - 18:00', 'venue': 'Lab C101', 'capacity': 30, 'parent': 'Lecture B'},
                    {'name': 'Lab B2', 'type': 'Lab', 'day': 'Friday', 'time': '10:00 - 12:00', 'venue': 'Lab C101', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            {
                'code': 'MAT102', 'name': 'Discrete Mathematics', 'credits': 3, 'semester': 2,
                'description': 'Logic, set theory, graph theory, and combinatorics.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Monday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Monday', 'time': '12:00 - 13:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Tutorial A2', 'type': 'Tutorial', 'day': 'Monday', 'time': '13:00 - 14:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Monday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial B1', 'type': 'Tutorial', 'day': 'Monday', 'time': '16:00 - 17:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture B'},
                    {'name': 'Tutorial B2', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '08:00 - 09:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            {
                'code': 'SYS101', 'name': 'Introduction to Systems', 'credits': 3, 'semester': 2,
                'description': 'Hardware structures and low-level computer architecture.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Thursday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Thursday', 'time': '12:00 - 14:00', 'venue': 'Lab B1', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lab A2', 'type': 'Lab', 'day': 'Thursday', 'time': '14:00 - 16:00', 'venue': 'Lab B1', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Thursday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab B1', 'type': 'Lab', 'day': 'Thursday', 'time': '16:00 - 18:00', 'venue': 'Lab B1', 'capacity': 30, 'parent': 'Lecture B'},
                    {'name': 'Lab B2', 'type': 'Lab', 'day': 'Friday', 'time': '14:00 - 16:00', 'venue': 'Lab B1', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            {
                'code': 'STA101', 'name': 'Probability and Statistics', 'credits': 3, 'semester': 2,
                'description': 'Descriptive stats, probability rules, distributions, hypothesis testing.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Friday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Friday', 'time': '12:00 - 13:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Tutorial A2', 'type': 'Tutorial', 'day': 'Friday', 'time': '13:00 - 14:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture A'},
                    {'name': 'Lecture B', 'type': 'Lecture', 'day': 'Friday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial B1', 'type': 'Tutorial', 'day': 'Friday', 'time': '16:00 - 17:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture B'},
                    {'name': 'Tutorial B2', 'type': 'Tutorial', 'day': 'Saturday', 'time': '10:00 - 11:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture B'},
                ]
            },
            # Semester 3
            {
                'code': 'SE301', 'name': 'Software Engineering Principles', 'credits': 3, 'semester': 3,
                'description': 'SDLC, agile methodologies, and software design patterns.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Tuesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Tuesday', 'time': '14:00 - 16:00', 'venue': 'Lab B1', 'capacity': 25, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'DB401', 'name': 'Database Systems', 'credits': 3, 'semester': 3,
                'description': 'Capacity Test Course: 1 Seat Only.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Thursday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 3', 'capacity': 1, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Friday', 'time': '08:00 - 09:00', 'venue': 'Room C101', 'capacity': 1, 'parent': 'Lecture A'},
                    {'name': 'Tutorial A2', 'type': 'Tutorial', 'day': 'Friday', 'time': '09:00 - 10:00', 'venue': 'Room C102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'CS201', 'name': 'Data Structures and Algorithms', 'credits': 3, 'semester': 3,
                'description': 'Lists, trees, hash tables, sorting, and complexity analysis.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Monday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Monday', 'time': '10:00 - 11:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'WEB201', 'name': 'Web Application Development', 'credits': 3, 'semester': 3,
                'description': 'Frontend HTML/CSS/JS and backend development basics.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Wednesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Wednesday', 'time': '10:00 - 12:00', 'venue': 'Lab C102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'ENG201', 'name': 'Professional Communication', 'credits': 3, 'semester': 3,
                'description': 'Written proposals, resumes, and interview simulations.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Thursday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Thursday', 'time': '12:00 - 13:00', 'venue': 'Room A105', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            # Semester 4
            {
                'code': 'NET201', 'name': 'Networking Fundamentals', 'credits': 3, 'semester': 4,
                'description': 'OSI model, routing protocols, and socket programming.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Wednesday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Wednesday', 'time': '16:00 - 18:00', 'venue': 'Lab B1', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'OS201', 'name': 'Operating Systems', 'credits': 3, 'semester': 4,
                'description': 'Processes, threads, memory management, and file systems.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Tuesday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Tuesday', 'time': '16:00 - 17:00', 'venue': 'Room A105', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'SE302', 'name': 'Software Architecture', 'credits': 3, 'semester': 4,
                'description': 'Design patterns, architectural styles, and system blueprints.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Monday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Monday', 'time': '16:00 - 17:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'SEC201', 'name': 'System Security', 'credits': 3, 'semester': 4,
                'description': 'Operating system security hardening and network defenses.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Thursday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Thursday', 'time': '16:00 - 18:00', 'venue': 'Lab C102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'DB402', 'name': 'Advanced Database Systems', 'credits': 3, 'semester': 4,
                'description': 'NoSQL databases, distributed transactions, database administration.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Friday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Friday', 'time': '16:00 - 17:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            # Semester 5
            {
                'code': 'SEC301', 'name': 'Cybersecurity Principles', 'credits': 3, 'semester': 5,
                'description': 'Cryptography, security policies, threat hunting, and vulnerability assessment.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Thursday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Thursday', 'time': '16:00 - 18:00', 'venue': 'Lab B2', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'HCI301', 'name': 'Human-Computer Interaction', 'credits': 3, 'semester': 5,
                'description': 'User-centered design, prototyping, usability testing, and UX design guidelines.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Friday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Friday', 'time': '12:00 - 13:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'AI201', 'name': 'Machine Learning Fundamentals', 'credits': 3, 'semester': 5,
                'description': 'Supervised and unsupervised learning algorithms with python.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Tuesday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Tuesday', 'time': '12:00 - 14:00', 'venue': 'Lab C102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'CLD201', 'name': 'Cloud Computing', 'credits': 3, 'semester': 5,
                'description': 'Cloud architecture, virtualization, AWS services and deployment.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Wednesday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Wednesday', 'time': '12:00 - 14:00', 'venue': 'Lab C103', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'PROJ301', 'name': 'Project Management in IT', 'credits': 3, 'semester': 5,
                'description': 'Agile practices, budgeting, Gantt charts, risk assessment.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Monday', 'time': '10:00 - 12:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Monday', 'time': '12:00 - 13:00', 'venue': 'Room A105', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            # Semester 6
            {
                'code': 'PROJ401', 'name': 'Capstone Project', 'credits': 3, 'semester': 6,
                'description': 'FIST Capstone Design and Implementation.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Friday', 'time': '14:00 - 16:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Friday', 'time': '16:00 - 17:00', 'venue': 'Room A104', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'ETH401', 'name': 'Professional Ethics in IT', 'credits': 3, 'semester': 6,
                'description': 'Ethical theories, professional codes of conduct, privacy, and intellectual property.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Wednesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Wednesday', 'time': '10:00 - 11:00', 'venue': 'Room A102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'ENT201', 'name': 'Technology Entrepreneurship', 'credits': 3, 'semester': 6,
                'description': 'Business models, marketing, fund-raising for tech startups.', 'sub_type': 'Tutorial',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Monday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 1', 'capacity': 100, 'parent': None},
                    {'name': 'Tutorial A1', 'type': 'Tutorial', 'day': 'Monday', 'time': '10:00 - 11:00', 'venue': 'Room A101', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'AI301', 'name': 'Deep Learning Applications', 'credits': 3, 'semester': 6,
                'description': 'Neural networks, CNNs, RNNs, computer vision applications.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Tuesday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 2', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Tuesday', 'time': '10:00 - 12:00', 'venue': 'Lab C102', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
            {
                'code': 'DS301', 'name': 'Big Data Analytics', 'credits': 3, 'semester': 6,
                'description': 'Hadoop, Spark, map-reduce, and analyzing massive datasets.', 'sub_type': 'Lab',
                'majors': [se_major, ds_major, cs_major, it_major],
                'sections': [
                    {'name': 'Lecture A', 'type': 'Lecture', 'day': 'Thursday', 'time': '08:00 - 10:00', 'venue': 'Auditorium 3', 'capacity': 100, 'parent': None},
                    {'name': 'Lab A1', 'type': 'Lab', 'day': 'Thursday', 'time': '10:00 - 12:00', 'venue': 'Lab B1', 'capacity': 30, 'parent': 'Lecture A'},
                ]
            },
        ]

        for data in courses_data:
            course = Course(
                course_code=data['code'],
                course_name=data['name'],
                credit_hours=data['credits'],
                description=data['description'],
                semester=data['semester'],
                sub_component_type=data['sub_type']
            )
            # Add linked majors
            course.majors = data.get('majors', [])
            db.session.add(course)
            db.session.flush()

            name_map = {}
            for sec in data['sections']:
                s = Section(
                    section_name=sec['name'],
                    section_type=sec['type'],
                    day=sec['day'],
                    time=sec['time'],
                    venue=sec['venue'],
                    max_capacity=sec['capacity'],
                    course_id=course.id,
                    parent_lecture_id=None
                )
                db.session.add(s)
                db.session.flush()
                name_map[sec['name']] = s

            for sec in data['sections']:
                if sec['parent']:
                    name_map[sec['name']].parent_lecture_id = name_map[sec['parent']].id

        db.session.commit()
        print('[Seed] Courses and sections created.')

        # ── Pre-Enroll Mohamed for Capacity Testing ──────────────────────────
        mohamed = User.query.filter_by(username='mohamed').first()
        db401 = Course.query.filter_by(course_code='DB401').first()
        if mohamed and db401:
            lec = Section.query.filter_by(course_id=db401.id, section_type='Lecture', section_name='Lecture A').first()
            tut = Section.query.filter_by(course_id=db401.id, section_type='Tutorial', section_name='Tutorial A1').first()
            if lec and tut:
                db.session.add(Enrollment(user_id=mohamed.id, section_id=lec.id))
                db.session.add(Enrollment(user_id=mohamed.id, section_id=tut.id))
                db.session.commit()
                print('[Seed] Mohamed enrolled in DB401 to reach full capacity.')

        # ── Hamed Academic Transcript: Passed Sem 1 but failed MAT101 ────────
        hamed = User.query.filter_by(username='hamed').first()
        if hamed and not CourseAttempt.query.filter_by(user_id=hamed.id).first():
            sem1_codes = ['CS101', 'ENG101', 'PHY101', 'TME101', 'MAT101']
            for code in sem1_codes:
                course = Course.query.filter_by(course_code=code).first()
                if course:
                    status = 'Failed' if code == 'MAT101' else 'Passed'
                    db.session.add(CourseAttempt(user_id=hamed.id, course_id=course.id, status=status))
            db.session.commit()
            print('[Seed] Hamed academic transcript created (MAT101 = Failed).')

        # ── Seed Offered Courses ─────────────────────────────────────────────
        if not OfferedCourse.query.first():
            # Offer all Semester 1 courses for students in Semester 1
            sem1_courses = Course.query.filter_by(semester=1).all()
            for c in sem1_courses:
                db.session.add(OfferedCourse(course_id=c.id, semester=1))

            # Offer all Semester 2 courses for students in Semester 2
            sem2_courses = Course.query.filter_by(semester=2).all()
            for c in sem2_courses:
                db.session.add(OfferedCourse(course_id=c.id, semester=2))

            # Also offer MAT101 (failed carry-over) in Semester 2 so hamed can retake
            mat101 = Course.query.filter_by(course_code='MAT101').first()
            if mat101:
                db.session.add(OfferedCourse(course_id=mat101.id, semester=2))

            # Offer remaining semester courses in their respective semesters
            for sem_num in range(3, 7):
                for c in Course.query.filter_by(semester=sem_num).all():
                    db.session.add(OfferedCourse(course_id=c.id, semester=sem_num))

            db.session.commit()
            print('[Seed] Offered courses configured for all semesters.')


# Entry Point

if __name__ == '__main__':
    app.run(debug=False)
