import secrets
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation
from math import ceil
from flask import Flask, render_template, request, redirect, url_for, flash, session, abort

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
DATABASE = "expenses.db"
PER_PAGE = 8
CATEGORIES = ["Food", "Travel", "Bills", "Shopping", "Health", "Other"]
INCOME = ["Salary", "Business", "Gift", "Other Income"]
MODES = ["Cash", "UPI", "Card", "Net Banking"]
SORTS = {"date_desc": "date DESC, id DESC", "date_asc": "date ASC, id ASC",
         "amount_desc": "amount DESC", "amount_asc": "amount ASC"}


def query(sql, params=()):
    with closing(sqlite3.connect(DATABASE)) as conn, conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(sql, params).fetchall()


def init_db():
    query("""CREATE TABLE IF NOT EXISTS entries (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK (amount > 0), category TEXT NOT NULL,
        date TEXT NOT NULL, mode TEXT NOT NULL)""")
    query("""CREATE TABLE IF NOT EXISTS budgets (
        category TEXT PRIMARY KEY, amount INTEGER NOT NULL)""")


def to_paise(text):
    """Store money as whole paise to avoid rounding errors."""
    try:
        value = Decimal(text)
        if not value.is_finite() or not 0 < value <= 1_000_000_000:
            return None
        return int((value * 100).quantize(Decimal("1"))) or None
    except InvalidOperation:
        return None


@app.template_filter("money")
def money(paise):
    return f"₹{paise / 100:,.2f}"


@app.context_processor
def common():
    session.setdefault("csrf", secrets.token_hex(16))
    return dict(categories=CATEGORIES, income=INCOME, modes=MODES, csrf=session["csrf"])


@app.before_request
def check_csrf():
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
        abort(400)


@app.route("/")
def index():
    f = {k: request.args.get(k, "").strip()
         for k in ("q", "category", "month", "start", "end", "sort")}
    rules = {"q": "instr(lower(title), lower(?))", "category": "category = ?",
             "month": "substr(date, 1, 7) = ?", "start": "date >= ?", "end": "date <= ?"}
    where = [rule for key, rule in rules.items() if f[key]]
    params = [f[key] for key in rules if f[key]]
    clause = " WHERE " + " AND ".join(where) if where else ""

    totals = query("""SELECT COUNT(*) AS n,
        COALESCE(SUM(CASE WHEN kind='expense' THEN amount END), 0) AS spent,
        COALESCE(SUM(CASE WHEN kind='income' THEN amount END), 0) AS earned
        FROM entries""" + clause, params)[0]
    pages = max(1, ceil(totals["n"] / PER_PAGE))
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    order = SORTS.get(f["sort"], SORTS["date_desc"])
    entries = query(f"SELECT * FROM entries{clause} ORDER BY {order} LIMIT ? OFFSET ?",
                    params + [PER_PAGE, (page - 1) * PER_PAGE])

    # Dashboard uses the selected month, otherwise the current month
    month = f["month"] or date.today().isoformat()[:7]
    scope = "FROM entries WHERE kind='expense' AND substr(date, 1, 7) = ?"
    spent = {r["category"]: r["total"] for r in query(
        f"SELECT category, SUM(amount) AS total {scope} GROUP BY category", (month,))}
    top = query(f"SELECT * {scope} ORDER BY amount DESC LIMIT 1", (month,))
    budgets = {r["category"]: r["amount"] for r in query("SELECT * FROM budgets")}
    balance = query("""SELECT COALESCE(SUM(CASE WHEN kind='income' THEN amount
        ELSE -amount END), 0) FROM entries""")[0][0]

    return render_template("index.html", entries=entries, f=f, page=page, pages=pages,
                           totals=totals, month=month, spent=spent, budgets=budgets,
                           month_total=sum(spent.values()), balance=balance,
                           highest=top[0] if top else None)


def read_form():
    form = request.form
    kind, category, mode = form.get("kind"), form.get("category"), form.get("mode")
    title = form.get("title", "").strip()
    amount = to_paise(form.get("amount", ""))
    try:
        day = date.fromisoformat(form.get("date", "")).isoformat()
    except ValueError:
        day = None
    allowed = {"expense": CATEGORIES, "income": INCOME}.get(kind, [])
    if not (title and amount and day and category in allowed and mode in MODES):
        flash("Fill all fields. Amount must be positive and category must match the type.", "danger")
        return None
    return (kind, title, amount, category, day, mode)


@app.route("/add", methods=["GET", "POST"])
def add():
    if request.method == "POST":
        data = read_form()
        if data:
            query("""INSERT INTO entries (kind, title, amount, category, date, mode)
                     VALUES (?, ?, ?, ?, ?, ?)""", data)
            flash("Entry added.", "success")
            return redirect(url_for("index"))
    e = request.form if request.method == "POST" else {"date": date.today().isoformat()}
    return render_template("add.html", e=e)


@app.route("/edit/<int:id>", methods=["GET", "POST"])
def edit(id):
    rows = query("SELECT * FROM entries WHERE id = ?", (id,))
    if not rows:
        abort(404)
    e = dict(rows[0], amount=f"{rows[0]['amount'] / 100:.2f}")
    if request.method == "POST":
        data = read_form()
        if data:
            query("""UPDATE entries SET kind=?, title=?, amount=?, category=?,
                     date=?, mode=? WHERE id=?""", (*data, id))
            flash("Entry updated.", "success")
            return redirect(url_for("index"))
        e = request.form
    return render_template("edit.html", e=e)


@app.route("/delete/<int:id>", methods=["POST"])
def delete(id):
    query("DELETE FROM entries WHERE id = ?", (id,))
    flash("Entry deleted.", "info")
    return redirect(url_for("index"))


@app.route("/budget", methods=["POST"])
def budget():
    category = request.form.get("category")
    amount = to_paise(request.form.get("amount", ""))
    if category in CATEGORIES and amount:
        query("INSERT OR REPLACE INTO budgets VALUES (?, ?)", (category, amount))
        flash("Budget saved.", "success")
    else:
        flash("Enter a valid budget.", "danger")
    return redirect(url_for("index"))


if __name__ == "__main__":
    init_db()
    app.run(debug=True)