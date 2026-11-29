"""
Bizworld Malawi — single-file Flask application
Run:
    pip install flask
    python bizworld_final.py

Open:
    http://127.0.0.1:5000

Set your admin password BEFORE first run:
    Windows PowerShell: $env:BIZWORLD_ADMIN_PASSWORD="YourStrongPassword"
    Windows CMD: set BIZWORLD_ADMIN_PASSWORD=YourStrongPassword
    Linux/macOS: export BIZWORLD_ADMIN_PASSWORD="YourStrongPassword"

For deployment, use a production server (e.g. gunicorn) and set SECRET_KEY.
"""
import os
import sqlite3
import secrets
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import quote

from flask import (
    Flask, request, redirect, url_for, render_template_string, session,
    flash, jsonify, abort
)
from werkzeug.security import generate_password_hash, check_password_hash

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("BIZWORLD_DB", os.path.join(APP_DIR, "bizworld.db"))
ADMIN_PASSWORD = os.environ.get("BIZWORLD_ADMIN_PASSWORD", "CHANGE-THIS-PASSWORD")
SECRET_KEY = os.environ.get("BIZWORLD_SECRET_KEY") or secrets.token_hex(32)

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("BIZWORLD_HTTPS", "0") == "1",
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con

def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS businesses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL,
            whatsapp TEXT NOT NULL,
            image_url TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS promotions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            business_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            business_id INTEGER NOT NULL,
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            item TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'New',
            created_at TEXT NOT NULL,
            FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS whatsapp_clicks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            business_id INTEGER NOT NULL,
            clicked_at TEXT NOT NULL,
            FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE
        );
        """)
        # Store a password hash rather than a plaintext password in the database.
        con.execute("CREATE TABLE IF NOT EXISTS admin_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row = con.execute("SELECT value FROM admin_settings WHERE key='password_hash'").fetchone()
        if not row:
            con.execute(
                "INSERT INTO admin_settings(key,value) VALUES('password_hash',?)",
                (generate_password_hash(ADMIN_PASSWORD),)
            )
        elif ADMIN_PASSWORD != "CHANGE-THIS-PASSWORD":
            # If an environment password was supplied, update the hash at startup.
            con.execute("UPDATE admin_settings SET value=? WHERE key='password_hash'",
                        (generate_password_hash(ADMIN_PASSWORD),))

init_db()

def get_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]

def csrf_check():
    supplied = request.form.get("csrf") or request.headers.get("X-CSRF-Token")
    if not supplied or not secrets.compare_digest(supplied, session.get("csrf", "")):
        abort(400, "Invalid or missing CSRF token. Please reload the page.")

def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapped

BASE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0d6b52">
<title>{{ title }} · Bizworld Malawi</title>
<link rel="manifest" href="{{ url_for('manifest') }}">
<style>
:root{--green:#0d6b52;--dark:#102a24;--gold:#ffcf58;--bg:#f3f7f5;--card:#fff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--dark);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{background:var(--green);color:white;padding:16px 5%;display:flex;align-items:center;justify-content:space-between;gap:15px;flex-wrap:wrap}
header a{color:white;text-decoration:none;font-weight:700}.brand{font-size:1.35rem}
nav{display:flex;gap:14px;flex-wrap:wrap}main{max-width:1100px;margin:25px auto;padding:0 16px}
.hero{background:linear-gradient(130deg,#0d6b52,#174b3d);color:white;padding:28px;border-radius:18px;margin-bottom:22px}
.hero h1{margin:0 0 10px;font-size:clamp(1.7rem,4vw,2.5rem)}.hero p{margin:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:18px}
.card{background:var(--card);padding:18px;border-radius:15px;box-shadow:0 4px 15px #163a2b12}
.card img{width:100%;height:190px;object-fit:cover;border-radius:10px;background:#e6efeb}
h2,h3{margin-top:0}label{display:block;font-weight:650;margin:12px 0 5px}
input,textarea,select{width:100%;padding:11px;border:1px solid #cbd8d2;border-radius:9px;font:inherit}
textarea{min-height:90px}button,.btn{display:inline-block;border:0;border-radius:9px;padding:11px 15px;background:var(--green);color:white;text-decoration:none;font-weight:700;cursor:pointer;margin-top:12px}
.btn.gold{background:var(--gold);color:#163329}.btn.gray{background:#64746d}.btn.red{background:#b23a35}
.actions{display:flex;gap:8px;flex-wrap:wrap}.muted{color:#61736b}.tag{display:inline-block;background:#e1f3eb;color:#145a45;padding:5px 9px;border-radius:99px;font-size:.85rem}
.flash{padding:12px;border-radius:10px;background:#e3f4e8;margin:12px 0}.flash.error{background:#ffe5e2}
table{width:100%;border-collapse:collapse;background:white}td,th{text-align:left;padding:10px;border-bottom:1px solid #e2e8e4;vertical-align:top}
.table-wrap{overflow-x:auto}.small{font-size:.9rem}footer{text-align:center;padding:25px;color:#64756e}
</style>
</head>
<body>
<header><a class="brand" href="{{ url_for('home') }}">🌍 Bizworld Malawi</a>
<nav><a href="{{ url_for('home') }}">Home</a><a href="{{ url_for('add_business') }}">Add Business</a><a href="{{ url_for('promotions') }}">Promotions</a><a href="{{ url_for('admin_dashboard') }}">Admin</a></nav></header>
<main>
{% for msg in get_flashed_messages() %}<div class="flash">{{ msg }}</div>{% endfor %}
{{ body|safe }}
</main><footer>Bizworld Malawi · Connect with local businesses</footer>
<script>
if ('serviceWorker' in navigator) { navigator.serviceWorker.register('/sw.js').catch(()=>{}); }
</script>
</body></html>
"""

def page(title, content, **kwargs):
    return render_template_string(BASE, title=title, body=content, **kwargs)

@app.route("/")
def home():
    q = request.args.get("q", "").strip()
    with db() as con:
        if q:
            businesses = con.execute("""SELECT * FROM businesses
                WHERE name LIKE ? OR category LIKE ? OR location LIKE ?
                ORDER BY id DESC""", (f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
        else:
            businesses = con.execute("SELECT * FROM businesses ORDER BY id DESC").fetchall()
    cards = ""
    for b in businesses:
        image = f'<img src="{b["image_url"]}" alt="Business image" loading="lazy">' if b["image_url"] else ""
        wa = quote(f"Hello {b['name']}, I found your business on Bizworld Malawi.")
        cards += f"""
        <article class="card">{image}<h3>{b['name']}</h3><span class="tag">{b['category']}</span>
        <p>{b['description']}</p><p class="muted">📍 {b['location']}</p>
        <div class="actions"><a class="btn" href="/whatsapp/{b['id']}">WhatsApp seller</a>
        <a class="btn gray" href="/order/{b['id']}">Place order</a></div></article>"""
    if not cards:
        cards = '<div class="card"><p>No businesses found yet. Add the first business listing!</p></div>'
    content = f"""<section class="hero"><h1>Find and promote local businesses</h1>
    <p>Discover shops, services and offers around Malawi.</p></section>
    <form method="get" class="card"><label for="q">Search by business, category or location</label>
    <input id="q" name="q" value="{q}" placeholder="e.g. clothing, Blantyre">
    <button type="submit">Search</button> <a class="btn gray" href="/">Clear</a></form>
    <h2 style="margin-top:24px">Businesses</h2><div class="grid">{cards}</div>"""
    return page("Home", content)

@app.route("/add-business", methods=["GET", "POST"])
def add_business():
    if request.method == "POST":
        csrf_check()
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        location = request.form.get("location", "").strip()
        phone = request.form.get("phone", "").strip()
        whatsapp = request.form.get("whatsapp", "").strip().replace("+", "").replace(" ", "")
        image_url = request.form.get("image_url", "").strip()
        if not all([name, category, phone, whatsapp]):
            flash("Please fill in the business name, category and phone details.")
        elif len(name) > 100 or len(description) > 1500 or len(location) > 200:
            flash("Some fields are too long.")
        elif not whatsapp.isdigit() or len(whatsapp) < 8 or len(whatsapp) > 15:
            flash("Enter a WhatsApp number using digits, including country code (e.g. 265...).")
        elif image_url and not (image_url.startswith("https://") or image_url.startswith("http://")):
            flash("Image URL must begin with http:// or https://.")
        else:
            with db() as con:
                con.execute("""INSERT INTO businesses(name,category,description,location,phone,whatsapp,image_url,created_at)
                VALUES(?,?,?,?,?,?,?,?)""", (name,category,description,location,phone,whatsapp,image_url,now_iso()))
            flash("Business submitted successfully.")
            return redirect(url_for("home"))
    content = f"""<div class="card"><h1>Add your business</h1><p class="muted">Listings are submitted for review. Admin can remove listings.</p>
    <form method="post"><input type="hidden" name="csrf" value="{get_csrf()}">
    <label>Business name *</label><input name="name" required maxlength="100">
    <label>Category *</label><input name="category" required placeholder="e.g. Clothing, Food, Mechanics">
    <label>Description</label><textarea name="description" maxlength="1500"></textarea>
    <label>Location</label><input name="location" placeholder="Town or area">
    <label>Phone *</label><input name="phone" required>
    <label>WhatsApp number (digits with country code) *</label><input name="whatsapp" required placeholder="265...">
    <label>Image URL (optional)</label><input name="image_url" placeholder="https://...">
    <button type="submit">Submit business</button></form></div>"""
    return page("Add Business", content)

@app.route("/whatsapp/<int:business_id>")
def whatsapp(business_id):
    with db() as con:
        b = con.execute("SELECT * FROM businesses WHERE id=?", (business_id,)).fetchone()
        if not b: abort(404)
        con.execute("INSERT INTO whatsapp_clicks(business_id,clicked_at) VALUES(?,?)", (business_id,now_iso()))
    message = quote(f"Hello {b['name']}, I found your business on Bizworld Malawi.")
    return redirect(f"https://wa.me/{b['whatsapp']}?text={message}")

@app.route("/order/<int:business_id>", methods=["GET","POST"])
def order(business_id):
    with db() as con:
        b = con.execute("SELECT * FROM businesses WHERE id=?", (business_id,)).fetchone()
    if not b: abort(404)
    if request.method == "POST":
        csrf_check()
        customer = request.form.get("customer_name","").strip()
        phone = request.form.get("customer_phone","").strip()
        item = request.form.get("item","").strip()
        qty = request.form.get("quantity","1")
        notes = request.form.get("notes","").strip()
        try: qty = int(qty)
        except ValueError: qty = 0
        if not customer or not phone or not item or qty < 1 or qty > 10000:
            flash("Please enter valid order details.")
        else:
            with db() as con:
                con.execute("""INSERT INTO orders(business_id,customer_name,customer_phone,item,quantity,notes,created_at)
                VALUES(?,?,?,?,?,?,?)""", (business_id,customer,phone,item,qty,notes,now_iso()))
            flash("Order submitted. The seller can follow up with you.")
            return redirect(url_for("home"))
    content = f"""<div class="card"><h1>Order from {b['name']}</h1>
    <form method="post"><input type="hidden" name="csrf" value="{get_csrf()}">
    <label>Your name *</label><input name="customer_name" required>
    <label>Your phone *</label><input name="customer_phone" required>
    <label>Item or service *</label><input name="item" required>
    <label>Quantity *</label><input type="number" name="quantity" min="1" max="10000" value="1" required>
    <label>Notes</label><textarea name="notes"></textarea><button type="submit">Send order</button></form></div>"""
    return page("Place Order", content)

@app.route("/promotions")
def promotions():
    with db() as con:
        rows = con.execute("""SELECT p.*,b.name AS business_name FROM promotions p
        JOIN businesses b ON b.id=p.business_id ORDER BY p.expires_at ASC""").fetchall()
    active = []
    for p in rows:
        try:
            if datetime.fromisoformat(p["expires_at"]) >= datetime.now():
                active.append(p)
        except Exception:
            active.append(p)
    cards = "".join(f"""<article class="card"><h3>{p['title']}</h3><span class="tag">{p['business_name']}</span>
    <p>{p['details']}</p><p class="muted">Expires: {p['expires_at']}</p></article>""" for p in active)
    if not cards: cards = '<div class="card"><p>No active promotions yet.</p></div>'
    return page("Promotions", f"<h1>Promotions</h1><div class='grid'>{cards}</div>")

@app.route("/admin/login", methods=["GET","POST"])
def admin_login():
    if request.method == "POST":
        csrf_check()
        password = request.form.get("password","")
        with db() as con:
            row = con.execute("SELECT value FROM admin_settings WHERE key='password_hash'").fetchone()
        if row and check_password_hash(row["value"],password):
            session.clear()
            session["admin"] = True
            session["csrf"] = secrets.token_urlsafe(24)
            return redirect(url_for("admin_dashboard"))
        flash("Incorrect password.")
    content = f"""<div class="card"><h1>Admin login</h1><form method="post">
    <input type="hidden" name="csrf" value="{get_csrf()}"><label>Password</label>
    <input type="password" name="password" required autocomplete="current-password">
    <button type="submit">Log in</button></form></div>"""
    return page("Admin Login", content)

@app.route("/admin/logout")
@admin_required
def admin_logout():
    session.clear()
    return redirect(url_for("home"))

@app.route("/admin")
@admin_required
def admin_dashboard():
    with db() as con:
        businesses = con.execute("""SELECT b.*, (SELECT COUNT(*) FROM whatsapp_clicks w WHERE w.business_id=b.id) AS clicks
        FROM businesses b ORDER BY b.id DESC""").fetchall()
        orders = con.execute("""SELECT o.*,b.name AS business_name FROM orders o JOIN businesses b ON b.id=o.business_id
        ORDER BY o.id DESC LIMIT 100""").fetchall()
        promotions = con.execute("""SELECT p.*,b.name AS business_name FROM promotions p JOIN businesses b ON b.id=p.business_id
        ORDER BY p.id DESC""").fetchall()
    business_rows = "".join(f"""<tr><td>{b['id']}</td><td>{b['name']}<br><small>{b['category']} · {b['location']}</small></td>
    <td>{b['clicks']}</td><td><form method="post" action="/admin/delete-business/{b['id']}" onsubmit="return confirm('Delete this business and related orders/promotions?')">
    <input type="hidden" name="csrf" value="{get_csrf()}"><button class="btn red">Delete</button></form></td></tr>""" for b in businesses)
    order_rows = "".join(f"""<tr><td>#{o['id']}</td><td>{o['business_name']}</td><td>{o['customer_name']}<br>{o['customer_phone']}</td>
    <td>{o['item']} × {o['quantity']}<br><small>{o['notes']}</small></td><td>{o['status']}</td>
    <td><form method="post" action="/admin/order-status/{o['id']}"><input type="hidden" name="csrf" value="{get_csrf()}">
    <select name="status"><option>New</option><option>Confirmed</option><option>Completed</option><option>Cancelled</option></select><button>Update</button></form></td></tr>""" for o in orders)
    business_options = "".join(f'<option value="{b["id"]}">{b["name"]}</option>' for b in businesses)
    promo_rows = "".join(f"""<tr><td>{p['business_name']}</td><td>{p['title']}</td><td>{p['expires_at']}</td>
    <td><form method="post" action="/admin/delete-promotion/{p['id']}"><input type="hidden" name="csrf" value="{get_csrf()}"><button class="btn red">Delete</button></form></td></tr>""" for p in promotions)
    content = f"""<h1>Admin Dashboard</h1><div class="actions"><a class="btn gray" href="/admin/logout">Log out</a></div>
    <section class="card"><h2>Create promotion</h2><form method="post" action="/admin/add-promotion">
    <input type="hidden" name="csrf" value="{get_csrf()}"><label>Business</label><select name="business_id" required>{business_options}</select>
    <label>Promotion title</label><input name="title" required maxlength="120"><label>Details</label><textarea name="details"></textarea>
    <label>Expiry date and time</label><input type="datetime-local" name="expires_at" required><button>Add promotion</button></form></section>
    <section class="card"><h2>Businesses and WhatsApp clicks</h2><div class="table-wrap"><table><tr><th>ID</th><th>Business</th><th>WhatsApp clicks</th><th>Action</th></tr>{business_rows}</table></div></section>
    <section class="card"><h2>Promotions</h2><div class="table-wrap"><table><tr><th>Business</th><th>Promotion</th><th>Expiry</th><th>Action</th></tr>{promo_rows}</table></div></section>
    <section class="card"><h2>Orders (latest 100)</h2><div class="table-wrap"><table><tr><th>ID</th><th>Business</th><th>Customer</th><th>Order</th><th>Status</th><th>Update</th></tr>{order_rows}</table></div></section>"""
    return page("Admin", content)

@app.route("/admin/delete-business/<int:business_id>", methods=["POST"])
@admin_required
def delete_business(business_id):
    csrf_check()
    with db() as con:
        con.execute("DELETE FROM businesses WHERE id=?", (business_id,))
    flash("Business deleted (and its related orders/promotions/click records).")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/add-promotion", methods=["POST"])
@admin_required
def add_promotion():
    csrf_check()
    business_id = request.form.get("business_id","")
    title = request.form.get("title","").strip()
    details = request.form.get("details","").strip()
    expiry = request.form.get("expires_at","").strip()
    try:
        expiry_dt = datetime.fromisoformat(expiry)
    except ValueError:
        flash("Please enter a valid expiry date.")
        return redirect(url_for("admin_dashboard"))
    if not title or len(title)>120 or len(details)>1500:
        flash("Please enter a valid promotion title and details.")
        return redirect(url_for("admin_dashboard"))
    with db() as con:
        exists = con.execute("SELECT id FROM businesses WHERE id=?", (business_id,)).fetchone()
        if exists:
            con.execute("INSERT INTO promotions(business_id,title,details,expires_at,created_at) VALUES(?,?,?,?,?)",
                        (business_id,title,details,expiry_dt.isoformat(),now_iso()))
            flash("Promotion added.")
        else:
            flash("Business not found.")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/delete-promotion/<int:promotion_id>", methods=["POST"])
@admin_required
def delete_promotion(promotion_id):
    csrf_check()
    with db() as con:
        con.execute("DELETE FROM promotions WHERE id=?", (promotion_id,))
    flash("Promotion deleted.")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/order-status/<int:order_id>", methods=["POST"])
@admin_required
def order_status(order_id):
    csrf_check()
    status = request.form.get("status","New")
    if status not in {"New","Confirmed","Completed","Cancelled"}:
        abort(400)
    with db() as con:
        con.execute("UPDATE orders SET status=? WHERE id=?", (status,order_id))
    flash("Order status updated.")
    return redirect(url_for("admin_dashboard"))

@app.route("/manifest.json")
def manifest():
    return jsonify({
        "name":"Bizworld Malawi","short_name":"Bizworld","start_url":"/",
        "display":"standalone","background_color":"#f3f7f5","theme_color":"#0d6b52",
        "icons":[]
    })

@app.route("/sw.js")
def service_worker():
    return Response("""self.addEventListener('install',e=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{});""", mimetype="application/javascript")

@app.errorhandler(400)
def bad_request(e):
    return page("Error", f'<div class="card"><h2>Request error</h2><p>{e}</p><a class="btn" href="/">Home</a></div>'),400

@app.errorhandler(404)
def not_found(e):
    return page("Not Found", '<div class="card"><h2>Page not found</h2><a class="btn" href="/">Home</a></div>'),404

if __name__ == "__main__":
    print("Bizworld Malawi is starting.")
    print("Open http://127.0.0.1:5000 in your browser.")
    if ADMIN_PASSWORD == "CHANGE-THIS-PASSWORD":
        print("WARNING: Default admin password is CHANGE-THIS-PASSWORD. Set BIZWORLD_ADMIN_PASSWORD.")
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT",5000)), debug=False)
