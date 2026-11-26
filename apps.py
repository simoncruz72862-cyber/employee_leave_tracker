
from flask import Flask, render_template, request, redirect, url_for, flash
import sqlite3
import os
from datetime import datetime

app = Flask(__name__)
app.secret_key = "employee_leave_tracker_secret_key"

# Database file path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, "leave.db")


# --------------------------------
# DATABASE CONNECTION
# --------------------------------

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


# --------------------------------
# CREATE DATABASE TABLES
# --------------------------------

def init_db():
    conn = get_db()

    # Leave balances
    conn.execute("""
        CREATE TABLE IF NOT EXISTS leave_balances (
            employee_id INTEGER PRIMARY KEY,
            casual INTEGER DEFAULT 12,
            sick INTEGER DEFAULT 12,
            earned INTEGER DEFAULT 15
        )
    """)

    # Leave requests
    conn.execute("""
        CREATE TABLE IF NOT EXISTS leave_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id INTEGER DEFAULT 1,
            employee_name TEXT DEFAULT 'Employee',
            leave_type TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            days INTEGER NOT NULL,
            reason TEXT NOT NULL,
            status TEXT DEFAULT 'pending'
        )
    """)

    # Add employee_name to an older database if missing
    columns = [
        row["name"]
        for row in conn.execute(
            "PRAGMA table_info(leave_requests)"
        ).fetchall()
    ]

    if "employee_name" not in columns:
        conn.execute("""
            ALTER TABLE leave_requests
            ADD COLUMN employee_name TEXT DEFAULT 'Employee'
        """)

    # Add employee_id to an older database if missing
    if "employee_id" not in columns:
        conn.execute("""
            ALTER TABLE leave_requests
            ADD COLUMN employee_id INTEGER DEFAULT 1
        """)

    # Create demo employee leave balance
    conn.execute("""
        INSERT OR IGNORE INTO leave_balances
        (employee_id, casual, sick, earned)
        VALUES (1, 12, 12, 15)
    """)

    conn.commit()
    conn.close()


# --------------------------------
# DASHBOARD
# --------------------------------

@app.route("/")
def dashboard():

    conn = get_db()

    # Get demo employee's leave balance
    balance = conn.execute("""
        SELECT casual, sick, earned
        FROM leave_balances
        WHERE employee_id = 1
    """).fetchone()

    # Get all leave requests
    requests_list = conn.execute("""
        SELECT *
        FROM leave_requests
        ORDER BY id DESC
    """).fetchall()

    # Dashboard statistics
    total = conn.execute("""
        SELECT COUNT(*) FROM leave_requests
    """).fetchone()[0]

    pending = conn.execute("""
        SELECT COUNT(*)
        FROM leave_requests
        WHERE status = 'pending'
    """).fetchone()[0]

    approved = conn.execute("""
        SELECT COUNT(*)
        FROM leave_requests
        WHERE status = 'approved'
    """).fetchone()[0]

    conn.close()

    return render_template(
        "index.html",
        balance=balance,
        requests=requests_list,
        total=total,
        pending=pending,
        approved=approved
    )


# --------------------------------
# APPLY FOR LEAVE
# --------------------------------

@app.route("/apply", methods=["POST"])
def apply_leave():

    # Read form information
    employee_name = request.form.get(
        "employee_name", ""
    ).strip()

    leave_type = request.form.get("leave_type")
    start_date = request.form.get("start_date")
    end_date = request.form.get("end_date")
    reason = request.form.get("reason", "").strip()

    # Check required fields
    if not all([
        employee_name,
        leave_type,
        start_date,
        end_date,
        reason
    ]):
        flash("Please fill in all fields.")
        return redirect(url_for("dashboard"))

    # Check leave type
    leave_columns = {
        "casual": "casual",
        "sick": "sick",
        "earned": "earned"
    }

    if leave_type not in leave_columns:
        flash("Invalid leave type.")
        return redirect(url_for("dashboard"))

    # Check dates
    try:
        start = datetime.strptime(
            start_date, "%Y-%m-%d"
        ).date()

        end = datetime.strptime(
            end_date, "%Y-%m-%d"
        ).date()

    except ValueError:
        flash("Please enter valid dates.")
        return redirect(url_for("dashboard"))

    if end < start:
        flash("End date cannot be before start date.")
        return redirect(url_for("dashboard"))

    # Calculate leave days
    days = (end - start).days + 1

    conn = get_db()

    # Check available leave balance
    column = leave_columns[leave_type]

    balance = conn.execute(
        f"""
        SELECT {column}
        FROM leave_balances
        WHERE employee_id = 1
        """
    ).fetchone()

    if balance is None or balance[column] < days:
        conn.close()
        flash("Not enough leave balance.")
        return redirect(url_for("dashboard"))

    # Check overlapping pending or approved leave
    existing = conn.execute("""
        SELECT id
        FROM leave_requests
        WHERE status IN ('pending', 'approved')
        AND start_date <= ?
        AND end_date >= ?
    """, (end_date, start_date)).fetchone()

    if existing:
        conn.close()
        flash("You already have a leave request during these dates.")
        return redirect(url_for("dashboard"))

    # Save leave request in database
    conn.execute("""
        INSERT INTO leave_requests
        (
            employee_id,
            employee_name,
            leave_type,
            start_date,
            end_date,
            days,
            reason,
            status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        1,
        employee_name,
        leave_type,
        start_date,
        end_date,
        days,
        reason,
        "pending"
    ))

    conn.commit()
    conn.close()

    flash("Leave request submitted successfully!")
    return redirect(url_for("dashboard"))


# --------------------------------
# MANAGER APPROVE / REJECT
# --------------------------------

@app.route(
    "/manager/<int:request_id>/<action>",
    methods=["POST"]
)
def manager_action(request_id, action):

    if action not in ["approve", "reject"]:
        flash("Invalid manager action.")
        return redirect(url_for("dashboard"))

    conn = get_db()

    # Find leave request
    leave = conn.execute("""
        SELECT *
        FROM leave_requests
        WHERE id = ?
    """, (request_id,)).fetchone()

    if leave is None:
        conn.close()
        flash("Leave request not found.")
        return redirect(url_for("dashboard"))

    if leave["status"] != "pending":
        conn.close()
        flash("This request has already been processed.")
        return redirect(url_for("dashboard"))

    if action == "approve":

        # Select correct leave balance column
        leave_columns = {
            "casual": "casual",
            "sick": "sick",
            "earned": "earned"
        }

        column = leave_columns.get(leave["leave_type"])

        if column is None:
            conn.close()
            flash("Invalid leave type.")
            return redirect(url_for("dashboard"))

        # Check balance again before approval
        balance = conn.execute(
            f"""
            SELECT {column}
            FROM leave_balances
            WHERE employee_id = ?
            """,
            (leave["employee_id"],)
        ).fetchone()

        if balance is None or balance[column] < leave["days"]:
            conn.close()
            flash("Not enough leave balance to approve.")
            return redirect(url_for("dashboard"))

        # Deduct approved leave days
        conn.execute(
            f"""
            UPDATE leave_balances
            SET {column} = {column} - ?
            WHERE employee_id = ?
            """,
            (leave["days"], leave["employee_id"])
        )

        # Update request status
        conn.execute("""
            UPDATE leave_requests
            SET status = 'approved'
            WHERE id = ?
        """, (request_id,))

        flash("Leave request approved!")

    else:

        # Reject request without deducting leave
        conn.execute("""
            UPDATE leave_requests
            SET status = 'rejected'
            WHERE id = ?
        """, (request_id,))

        flash("Leave request rejected.")

    conn.commit()
    conn.close()

    return redirect(url_for("dashboard"))


# --------------------------------
# START APPLICATION
# --------------------------------

if __name__ == "__main__":
    init_db()
    app.run(debug=True)

