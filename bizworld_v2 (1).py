"""Bizworld Malawi - improved single-file Flask marketplace.
Run: pip install flask && python bizworld_v2.py
"""
import os, sqlite3, uuid, json, re
from pathlib import Path
from functools import wraps
from flask import Flask, request, redirect, url_for, render_template_string, session, flash, abort, send_from_directory
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

BASE = Path(__file__).resolve().parent
UPLOAD_DIR = BASE / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
DB_PATH = BASE / "bizworld.db"
ADMIN_WHATSAPP = os.environ.get("BIZWORLD_ADMIN_WHATSAPP", "26598676542")
PROMOTION_PACKAGES = {"7 days": "MK 5,000", "14 days": "MK 9,000", "30 days": "MK 15,000"}

app = Flask(__name__)
app.secret_key = os.environ.get("BIZWORLD_SECRET_KEY") or os.urandom(32)
app.config.update(UPLOAD_FOLDER=str(UPLOAD_DIR), MAX_CONTENT_LENGTH=20 * 1024 * 1024,
                 SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

DISTRICTS = ["Blantyre", "Lilongwe", "Mzuzu", "Zomba", "Mzimba", "Kasungu", "Mangochi", "Karonga", "Salima", "Dedza", "Other"]
CATEGORIES = ["Salon & Cosmetics", "Electronics & Phones", "Food", "Fashion & Clothes", "Phones & Accessories", "Grocery & Shops", "Services", "Other"]
EMOJI = {"Salon & Cosmetics":"💇‍♀️", "Electronics & Phones":"💻", "Food":"🍔", "Fashion & Clothes":"👗", "Phones & Accessories":"📱", "Grocery & Shops":"🛒", "Services":"🔧", "Other":"🛍️"}
PHOTOS = {"Salon & Cosmetics":"https://images.unsplash.com/photo-1560066984-138dadb4c035?w=800&q=80", "Electronics & Phones":"https://images.unsplash.com/photo-1498049794561-7780e7231661?w=800&q=80", "Food":"https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=800&q=80", "Fashion & Clothes":"https://images.unsplash.com/photo-1445205170230-053b83016050?w=800&q=80", "Phones & Accessories":"https://images.unsplash.com/photo-1511707171634-5f897ff02aa9?w=800&q=80", "Grocery & Shops":"https://images.unsplash.com/photo-1578916171728-46686eac8d58?w=800&q=80", "Services":"https://images.unsplash.com/photo-1521791136064-7986c2920216?w=800&q=80", "Other":"https://images.unsplash.com/photo-1441986300917-64674bd600d8?w=800&q=80"}
ALLOWED_IMAGES = {"png", "jpg", "jpeg", "webp"}
ALLOWED_VIDEOS = {"mp4", "webm", "mov"}

# -------- Database --------
def db():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c

def init_db():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS sellers (
        id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL, phone TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS businesses (
        id INTEGER PRIMARY KEY AUTOINCREMENT, seller_id INTEGER,
        name TEXT NOT NULL, category TEXT NOT NULL, district TEXT NOT NULL, town TEXT NOT NULL,
        phone TEXT NOT NULL, whatsapp TEXT NOT NULL, description TEXT NOT NULL, products TEXT DEFAULT '',
        photo TEXT DEFAULT '', video TEXT DEFAULT '', price TEXT DEFAULT '', photos TEXT DEFAULT '[]',
        promoted INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(seller_id) REFERENCES sellers(id) ON DELETE SET NULL
    );
    CREATE TABLE IF NOT EXISTS admins (id INTEGER PRIMARY KEY, password_hash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS promotion_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, business_id INTEGER NOT NULL, seller_id INTEGER NOT NULL, package TEXT NOT NULL, status TEXT DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE, FOREIGN KEY(seller_id) REFERENCES sellers(id) ON DELETE CASCADE);
    CREATE INDEX IF NOT EXISTS idx_business_category ON businesses(category);
    CREATE INDEX IF NOT EXISTS idx_business_district ON businesses(district);
    CREATE INDEX IF NOT EXISTS idx_business_promoted ON businesses(promoted);
    """)
    # Add columns when opening a database created by the older version.
    existing = {r[1] for r in c.execute("PRAGMA table_info(businesses)")}
    additions = {"seller_id":"INTEGER", "created_at":"TEXT", "photos":"TEXT DEFAULT '[]'", "video":"TEXT DEFAULT ''", "price":"TEXT DEFAULT ''", "promoted":"INTEGER DEFAULT 0"}
    for col, decl in additions.items():
        if col not in existing:
            c.execute(f"ALTER TABLE businesses ADD COLUMN {col} {decl}")
    c.commit()
    c.close()
init_db()

# -------- Utilities --------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = uuid.uuid4().hex
    return session["csrf"]

def check_csrf():
    if not request.form.get("csrf") or request.form.get("csrf") != session.get("csrf"):
        abort(400, "Invalid form token. Please refresh and try again.")

def seller_required(fn):
    @wraps(fn)
    def inner(*a, **kw):
        if not session.get("seller_id"):
            return redirect(url_for("seller_login", next=request.path))
        return fn(*a, **kw)
    return inner

def admin_required(fn):
    @wraps(fn)
    def inner(*a, **kw):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return fn(*a, **kw)
    return inner

def to_whatsapp(p):
    p = re.sub(r"[\s+()-]", "", p)
    if p.startswith("0"):
        return "265" + p[1:]
    return p

def save_upload(file, allowed):
    if not file or not file.filename:
        return ""
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in allowed:
        return ""
    filename = secure_filename(file.filename) or "upload"
    newname = uuid.uuid4().hex + "_" + filename
    file.save(UPLOAD_DIR / newname)
    return newname

def remove_upload(name):
    if name:
        try:
            (UPLOAD_DIR / name).unlink(missing_ok=True)
        except OSError:
            pass

def pics_for(row):
    try: pics = json.loads(row["photos"] or "[]")
    except (ValueError, TypeError): pics = []
    if pics: return [url_for("uploads", name=p) for p in pics]
    if row["photo"]: return [url_for("uploads", name=row["photo"])]
    return [PHOTOS.get(row["category"], PHOTOS["Other"])]

def money(value):
    value = str(value or "").strip()
    if not value or len(value) > 30: return ""
    return value

# -------- HTML --------
STYLE = """<style>
*{box-sizing:border-box}body{margin:0;font-family:Arial,sans-serif;background:#f4f6f8;color:#17202a;padding-bottom:75px}a{text-decoration:none;color:inherit}.header{background:#101820;color:white;padding:14px;position:sticky;top:0;z-index:9}.row{display:flex;align-items:center;justify-content:space-between;gap:8px}.logo{font-size:26px;font-weight:900}.logo span{color:#ffb000}.tag{font-size:12px;color:#ffb000;font-weight:bold}.search{display:flex;margin-top:12px;border-radius:12px;overflow:hidden}.search input{flex:1;min-width:0;border:0;padding:13px;font-size:16px}.search button,.button{background:#ffb000;color:#111;border:0;padding:13px 16px;font-weight:800;border-radius:10px}.hero{background:#101820;color:#fff;margin:14px;border-radius:18px;padding:23px;text-align:center;border:2px solid #ffb000}.hero h1{margin:0;font-size:30px}.hero p{color:#ffb000;font-weight:bold}.chips{display:flex;gap:8px;overflow:auto;padding:12px}.chips a{background:white;border:1px solid #ddd;border-radius:12px;padding:12px;min-width:90px;text-align:center;font-weight:bold}.chips b{display:block;font-size:25px}.section{font-size:20px;font-weight:900;padding:12px 14px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;padding:0 12px}.card{background:white;border:1px solid #ddd;border-radius:15px;overflow:hidden}.photo{width:100%;height:180px;object-fit:cover;background:#eee}.cardbody{padding:11px}.small{font-size:12px;color:#667;font-weight:bold}.title{font-weight:900;font-size:16px;margin:5px 0}.price{font-size:21px;font-weight:900;margin:7px 0}.green{color:#087a32;font-weight:bold}.button{display:block;text-align:center;margin-top:9px}.wa{background:#128c51;color:white}.panel{background:white;margin:14px;padding:16px;border:1px solid #ddd;border-radius:16px}input,select,textarea{width:100%;padding:13px;border:1px solid #bbb;border-radius:10px;font-size:16px;margin:6px 0 12px}label{font-weight:bold}.bottom{position:fixed;bottom:0;left:0;right:0;background:white;border-top:1px solid #aaa;display:flex;justify-content:space-around;padding:11px;z-index:10}.bottom a{text-align:center;font-size:12px;font-weight:bold}.bottom b{display:block;font-size:22px}.flash{margin:12px;padding:12px;background:#fff3cd;border-radius:10px}.footer{padding:20px;text-align:center;color:#667;font-size:12px}.listing{display:block}.adminlinks a{display:inline-block;margin:5px;padding:8px;background:#eee;border-radius:8px}
@media(min-width:800px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}.photo{height:220px}}
</style>"""
BASE_HTML = STYLE + """<div class=header><div class=row><a class=logo href=/>bizworld<span>.mw</span></a><span class=tag>🇲🇼 MALAWI MARKETPLACE</span></div><form class=search method=get action=/><input name=q value='{{q|default("")}}' placeholder='Search shops and products...'><button>🔎</button></form></div>{% for message in get_flashed_messages() %}<div class=flash>{{message}}</div>{% endfor %}{% block body %}{% endblock %}<div class=bottom><a href=/>🏠<b>Home</b></a><a href=/add>＋<b>Sell</b></a><a href=/seller/login>👤<b>Seller</b></a><a href=/admin/login>⚙️<b>Admin</b></a></div>"""
HOME = BASE_HTML + """{% block body %}<div class=hero><h1>Shop Malawi 🇲🇼</h1><p>Discover local businesses and order directly.</p><a class=button href=/add>List your business FREE</a></div><div class=chips>{% for c in categories %}<a href='/?category={{c|urlencode}}'><b>{{emoji.get(c,'🛍️')}}</b>{{c}}</a>{% endfor %}</div><div class=panel><form method=get><label>District</label><select name=district><option value=All>All districts</option>{% for d in districts %}<option {% if d==district %}selected{% endif %}>{{d}}</option>{% endfor %}</select><label>Category</label><select name=category><option value=All>All categories</option>{% for c in categories %}<option {% if c==cat %}selected{% endif %}>{{c}}</option>{% endfor %}<button class=button>Apply filters</button></form></div><div class=section>Featured & local businesses</div><div class=grid>{% for b in businesses %}<div class=card><a href='/business/{{b.id}}'><img class=photo src='{{b.pics[0]}}'><div class=cardbody><div class=small>{{b.category}} • {{b.town}}, {{b.district}}</div><div class=title>{{b.name}}</div><div>{{b.description[:95]}}</div><div class=price>MK {{b.price or 'Contact seller'}}</div><div class=green>● Available</div></div></a><div class=cardbody>{% if b.seller_id %}<a class=button href='/promotion/{{b.id}}'>🚀 Promote this listing</a>{% endif %}<a class='button wa' target=_blank href='https://wa.me/{{b.whatsapp}}?text={{("Hello, I found " + b.name + " on Bizworld.")|urlencode}}'>Order on WhatsApp</a></div></div>{% endfor %}</div>{% if not businesses %}<div class=panel>No businesses found. Try a different search or filter.</div>{% endif %}<div class=footer>Bizworld Malawi • Support local businesses</div>{% endblock %}"""
FORM = BASE_HTML + """{% block body %}<div class=panel><h2>{{heading}}</h2><form method=post enctype=multipart/form-data><input type=hidden name=csrf value='{{csrf}}'>{% for key,label,kind,required in fields %}<label>{{label}}</label>{% if kind=='select_category' %}<select name={{key}} required>{% for v in categories %}<option>{{v}}</option>{% endfor %}</select>{% elif kind=='select_district' %}<select name={{key}} required>{% for v in districts %}<option>{{v}}</option>{% endfor %}</select>{% elif kind=='textarea' %}<textarea name={{key}} required></textarea>{% else %}<input name={{key}} {% if required %}required{% endif %} {% if kind %}type={{kind}}{% endif %}>{% endif %}{% endfor %}{% if uploads %}<label>Photos (up to 5)</label><input type=file name=photos multiple accept=image/*><label>Video (optional)</label><input type=file name=video accept=video/*>{% endif %}<button class=button>{{button}}</button></form></div>{% endblock %}"""

@app.context_processor
def inject(): return {"csrf":csrf_token}

# -------- Routes --------
@app.route("/")
def home():
    district=request.args.get("district","All"); cat=request.args.get("category","All"); q=request.args.get("q","").strip()
    sql="SELECT * FROM businesses WHERE 1=1"; args=[]
    if district!="All": sql+=" AND district=?"; args.append(district)
    if cat!="All": sql+=" AND category=?"; args.append(cat)
    if q: sql+=" AND (name LIKE ? OR description LIKE ? OR products LIKE ?)"; args += [f"%{q}%"]*3
    sql+=" ORDER BY promoted DESC, id DESC"
    c=db(); rows=c.execute(sql,args).fetchall(); c.close()
    listings=[]
    for r in rows:
        d=dict(r); d["pics"]=pics_for(r); listings.append(d)
    return render_template_string(HOME,businesses=listings,categories=CATEGORIES,districts=DISTRICTS,district=district,cat=cat,q=q,emoji=EMOJI)

@app.route("/business/<int:bid>")
def business_detail(bid):
    c=db(); r=c.execute("SELECT * FROM businesses WHERE id=?",(bid,)).fetchone(); c.close()
    if not r: abort(404)
    b=dict(r); b["pics"]=pics_for(r)
    template=BASE_HTML+"""{% block body %}<div class=panel><h2>{{b.name}}</h2><div class=small>{{b.category}} • {{b.town}}, {{b.district}}</div>{% for p in b.pics %}<img src={{p}} style='width:100%;max-height:400px;object-fit:contain;margin-top:10px'>{% endfor %}{% if b.video %}<video controls style='width:100%;margin-top:10px' src='/uploads/{{b.video}}'></video>{% endif %}<h2>MK {{b.price or 'Contact seller'}}</h2><p>{{b.description}}</p><p><b>Products/services:</b> {{b.products}}</p><a class='button wa' target=_blank href='https://wa.me/{{b.whatsapp}}?text={{("Hello, I am interested in " + b.name)|urlencode}}'>Contact on WhatsApp</a><a class=button href=/>Back to marketplace</a></div>{% endblock %}"""
    return render_template_string(template,b=b,q="")

@app.route("/add",methods=["GET","POST"])
def add():
    if request.method=="POST":
        check_csrf()
        photos=[]
        for f in request.files.getlist("photos")[:5]:
            saved=save_upload(f,ALLOWED_IMAGES)
            if saved: photos.append(saved)
        video=save_upload(request.files.get("video"),ALLOWED_VIDEOS)
        phone=request.form.get("phone","").strip(); wa=to_whatsapp(phone)
        c=db(); c.execute("INSERT INTO businesses (seller_id,name,category,district,town,phone,whatsapp,description,products,photo,video,photos,price) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",(session.get("seller_id"),request.form["name"].strip(),request.form["category"],request.form["district"],request.form["town"].strip(),phone,wa,request.form["description"].strip(),request.form.get("products","").strip(),photos[0] if photos else "",video,json.dumps(photos),money(request.form.get("price"))))
        c.commit(); c.close(); flash("Listing created! It is now visible in the marketplace."); return redirect("/")
    fields=[("name","Business or product name","text",True),("category","Category","select_category",True),("district","District","select_district",True),("town","Town","text",True),("phone","Phone / WhatsApp","tel",True),("price","Price in MK","text",True),("description","Description","textarea",True),("products","Products or services","text",False)]
    return render_template_string(FORM,heading="List your business",fields=fields,button="Publish listing",uploads=True,categories=CATEGORIES,districts=DISTRICTS,q="")

@app.route("/seller/register",methods=["GET","POST"])
def seller_register():
    if request.method=="POST":
        check_csrf(); username=request.form.get("username","").strip(); password=request.form.get("password",""); phone=request.form.get("phone","").strip()
        if len(username)<3 or len(password)<10 or not phone: flash("Use a username (3+ chars), phone, and password (10+ chars).")
        else:
            c=db()
            try: c.execute("INSERT INTO sellers (username,password_hash,phone) VALUES (?,?,?)",(username,generate_password_hash(password),phone)); c.commit(); flash("Account created. Please sign in."); return redirect(url_for("seller_login"))
            except sqlite3.IntegrityError: flash("That username is already taken.")
            finally: c.close()
    fields=[("username","Username","text",True),("phone","Phone number","tel",True),("password","Password (10+ characters)","password",True)]
    return render_template_string(FORM,heading="Seller registration",fields=fields,button="Create account",uploads=False,categories=[],districts=[],q="")

@app.route("/seller/login",methods=["GET","POST"])
def seller_login():
    if request.method=="POST":
        check_csrf(); u=request.form.get("username","").strip(); p=request.form.get("password","")
        c=db(); r=c.execute("SELECT * FROM sellers WHERE username=?",(u,)).fetchone(); c.close()
        if r and check_password_hash(r["password_hash"],p): session.clear(); session["seller_id"]=r["id"]; session["seller_name"]=r["username"]; flash("Welcome back!"); return redirect(url_for("seller_dashboard"))
        flash("Incorrect username or password.")
    fields=[("username","Username","text",True),("password","Password","password",True)]
    return render_template_string(FORM,heading="Seller login",fields=fields,button="Sign in",uploads=False,categories=[],districts=[],q="") + "<div class=panel><a href=/seller/register>Create seller account</a></div>"

@app.route("/seller/dashboard")
@seller_required
def seller_dashboard():
    c=db(); rows=c.execute("SELECT * FROM businesses WHERE seller_id=? ORDER BY id DESC",(session["seller_id"],)).fetchall(); c.close()
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Seller dashboard</h2><p>Signed in as {{name}}</p><a class=button href=/add>Add a listing</a><a class=button href=/seller/logout>Logout</a></div><div class=grid>{% for b in rows %}<div class=card><img class=photo src='{{pics(b)[0]}}'><div class=cardbody><div class=title>{{b.name}}</div><div>MK {{b.price}}</div><a class=button href='/seller/edit/{{b.id}}'>Edit</a><form method=post action='/seller/delete/{{b.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button>Delete</button></form></div></div>{% endfor %}</div>{% endblock %}"""
    return render_template_string(t,rows=rows,name=session.get("seller_name"),pics=pics_for,q="")

@app.route("/seller/edit/<int:bid>",methods=["GET","POST"])
@seller_required
def seller_edit(bid):
    c=db(); r=c.execute("SELECT * FROM businesses WHERE id=? AND seller_id=?",(bid,session["seller_id"])).fetchone(); c.close()
    if not r: abort(404)
    if request.method=="POST":
        check_csrf(); c=db(); c.execute("UPDATE businesses SET name=?,category=?,district=?,town=?,phone=?,whatsapp=?,description=?,products=?,price=? WHERE id=? AND seller_id=?",(request.form["name"].strip(),request.form["category"],request.form["district"],request.form["town"].strip(),request.form["phone"].strip(),to_whatsapp(request.form["phone"]),request.form["description"].strip(),request.form.get("products","").strip(),money(request.form.get("price")),bid,session["seller_id"])); c.commit(); c.close(); flash("Listing updated."); return redirect(url_for("seller_dashboard"))
    fields=[("name","Business name","text",True),("category","Category","select_category",True),("district","District","select_district",True),("town","Town","text",True),("phone","Phone","tel",True),("price","Price","text",True),("description","Description","textarea",True),("products","Products","text",False)]
    # Use the generic form template with existing-value fields populated via a dedicated template.
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Edit listing</h2><form method=post><input type=hidden name=csrf value='{{csrf}}'><label>Name</label><input name=name value='{{b.name}}' required><label>Category</label><select name=category>{% for x in categories %}<option {% if x==b.category %}selected{% endif %}>{{x}}</option>{% endfor %}</select><label>District</label><select name=district>{% for x in districts %}<option {% if x==b.district %}selected{% endif %}>{{x}}</option>{% endfor %}</select><label>Town</label><input name=town value='{{b.town}}' required><label>Phone</label><input name=phone value='{{b.phone}}' required><label>Price</label><input name=price value='{{b.price}}'><label>Description</label><textarea name=description>{{b.description}}</textarea><label>Products</label><input name=products value='{{b.products}}'><button class=button>Save changes</button></form></div>{% endblock %}"""
    return render_template_string(t,b=dict(r),categories=CATEGORIES,districts=DISTRICTS,q="")

@app.route("/seller/delete/<int:bid>",methods=["POST"])
@seller_required
def seller_delete(bid):
    check_csrf(); c=db(); r=c.execute("SELECT * FROM businesses WHERE id=? AND seller_id=?",(bid,session["seller_id"])).fetchone()
    if r:
        try:
            for p in json.loads(r["photos"] or "[]"): remove_upload(p)
        except (ValueError,TypeError): pass
        remove_upload(r["video"]); remove_upload(r["photo"]); c.execute("DELETE FROM businesses WHERE id=?",(bid,)); c.commit(); flash("Listing removed.")
    c.close(); return redirect(url_for("seller_dashboard"))

@app.route("/seller/logout")
def seller_logout(): session.clear(); return redirect("/")


@app.route("/promotion/<int:bid>",methods=["GET","POST"])
@seller_required
def promotion_request(bid):
    c=db(); b=c.execute("SELECT * FROM businesses WHERE id=? AND seller_id=?",(bid,session["seller_id"])).fetchone(); c.close()
    if not b: abort(404)
    if request.method=="POST":
        check_csrf(); package=request.form.get("package","")
        if package not in PROMOTION_PACKAGES: abort(400)
        c=db(); c.execute("INSERT INTO promotion_requests (business_id,seller_id,package) VALUES (?,?,?)",(bid,session["seller_id"],package)); c.commit(); c.close()
        message=f"Hello Bizworld Admin, I request promotion for {b['name']} (listing #{bid}). Package: {package} - {PROMOTION_PACKAGES[package]}. Please contact me."
        flash("Request saved. Tap WhatsApp below to send the promotion request to the admin.")
        return render_template_string(BASE_HTML+"""{% block body %}<div class=panel><h2>Promotion request saved</h2><p>Send the request to the admin on WhatsApp to discuss payment and approval.</p><a class='button wa' target=_blank href='https://wa.me/{{admin}}?text={{msg|urlencode}}'>Send request on WhatsApp</a><a class=button href=/seller/dashboard>Back to dashboard</a></div>{% endblock %}""",admin=ADMIN_WHATSAPP,msg=message,q="")
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Promote {{b.name}}</h2><p>Choose a promotion package. Prices are example rates and can be changed in the code.</p><form method=post><input type=hidden name=csrf value='{{csrf}}'>{% for package,price in packages.items() %}<label><input style='width:auto' type=radio name=package value='{{package}}' required> {{package}} — {{price}}</label><br>{% endfor %}<button class=button>Request promotion</button></form></div>{% endblock %}"""
    return render_template_string(t,b=b,packages=PROMOTION_PACKAGES,q="")

@app.route("/admin/promotion-requests")
@admin_required
def admin_promotion_requests():
    c=db(); rows=c.execute("SELECT pr.*,b.name business_name,s.username seller_name,s.phone seller_phone FROM promotion_requests pr JOIN businesses b ON b.id=pr.business_id JOIN sellers s ON s.id=pr.seller_id ORDER BY pr.id DESC").fetchall(); c.close()
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Promotion requests</h2><a class=button href=/admin>Admin dashboard</a></div>{% for r in rows %}<div class=panel><h3>{{r.business_name}}</h3><p>Seller: {{r.seller_name}} • {{r.seller_phone}}</p><p>Package: {{r.package}} • Status: <b>{{r.status}}</b></p><p>Requested: {{r.created_at}}</p><form method=post action='/admin/promotion-request/{{r.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button name=status value=approved>Approve</button><button class=button name=status value=rejected>Reject</button></form></div>{% endfor %}{% if not rows %}<div class=panel>No promotion requests yet.</div>{% endif %}{% endblock %}"""
    return render_template_string(t,rows=rows,q="")

@app.route("/admin/promotion-request/<int:rid>",methods=["POST"])
@admin_required
def admin_update_promotion_request(rid):
    check_csrf(); status=request.form.get("status")
    if status not in ("approved","rejected"): abort(400)
    c=db(); r=c.execute("SELECT business_id FROM promotion_requests WHERE id=?",(rid,)).fetchone()
    if r:
        c.execute("UPDATE promotion_requests SET status=? WHERE id=?",(status,rid))
        if status=="approved": c.execute("UPDATE businesses SET promoted=1 WHERE id=?",(r[0],))
        c.commit()
    c.close(); flash("Promotion request updated."); return redirect(url_for("admin_promotion_requests"))

@app.route("/admin/login",methods=["GET","POST"])
def admin_login():
    if request.method=="POST":
        check_csrf(); p=request.form.get("password",""); c=db(); r=c.execute("SELECT password_hash FROM admins WHERE id=1").fetchone(); c.close()
        if r and check_password_hash(r[0],p): session.clear(); session["admin"]=True; flash("Admin access granted."); return redirect(url_for("admin_dashboard"))
        flash("Incorrect admin password. Set one using the setup instructions.")
    fields=[("password","Admin password","password",True)]
    return render_template_string(FORM,heading="Admin sign in",fields=fields,button="Sign in",uploads=False,categories=[],districts=[],q="")

@app.route("/admin/setup",methods=["GET","POST"])
def admin_setup():
    c=db(); exists=c.execute("SELECT 1 FROM admins WHERE id=1").fetchone(); c.close()
    if exists: return "Admin is already configured. Please sign in.",403
    if request.method=="POST":
        check_csrf(); password=request.form.get("password","")
        if len(password)<14: flash("Use a password of at least 14 characters.")
        else:
            c=db(); c.execute("INSERT INTO admins (id,password_hash) VALUES (1,?)",(generate_password_hash(password),)); c.commit(); c.close(); flash("Admin configured. Sign in now."); return redirect(url_for("admin_login"))
    fields=[("password","Create admin password (14+ characters)","password",True)]
    return render_template_string(FORM,heading="One-time admin setup",fields=fields,button="Set admin password",uploads=False,categories=[],districts=[],q="")

@app.route("/admin")
@admin_required
def admin_dashboard():
    c=db(); rows=c.execute("SELECT * FROM businesses ORDER BY promoted DESC,id DESC").fetchall(); c.close()
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Admin panel</h2><p>Manage marketplace listings.</p><a class=button href=/admin/promotion-requests>Promotion requests</a><a class=button href=/admin/logout>Logout</a></div><div class=grid>{% for b in rows %}<div class=card><img class=photo src='{{pics(b)[0]}}'><div class=cardbody><div class=title>{{b.name}}</div><div>{{b.district}} • {{b.category}}</div><div class=small>{% if b.promoted %}Featured{% else %}Standard{% endif %}</div><form method=post action='/admin/promote/{{b.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button>{% if b.promoted %}Unfeature{% else %}Feature{% endif %}</button></form><form method=post action='/admin/delete/{{b.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button>Delete</button></form></div></div>{% endfor %}</div>{% endblock %}"""
    return render_template_string(t,rows=rows,pics=pics_for,q="")

@app.route("/admin/promote/<int:bid>",methods=["POST"])
@admin_required
def admin_promote(bid):
    check_csrf(); c=db(); c.execute("UPDATE businesses SET promoted=CASE WHEN promoted=1 THEN 0 ELSE 1 END WHERE id=?",(bid,)); c.commit(); c.close(); return redirect(url_for("admin_dashboard"))

@app.route("/admin/delete/<int:bid>",methods=["POST"])
@admin_required
def admin_delete(bid):
    check_csrf(); c=db(); r=c.execute("SELECT * FROM businesses WHERE id=?",(bid,)).fetchone()
    if r:
        try:
            for p in json.loads(r["photos"] or "[]"): remove_upload(p)
        except (ValueError,TypeError): pass
        remove_upload(r["video"]); remove_upload(r["photo"]); c.execute("DELETE FROM businesses WHERE id=?",(bid,)); c.commit()
    c.close(); flash("Listing deleted."); return redirect(url_for("admin_dashboard"))

@app.route("/admin/logout")
def admin_logout(): session.clear(); return redirect("/")

@app.route("/uploads/<name>")
def uploads(name):
    return send_from_directory(UPLOAD_DIR,name)

@app.errorhandler(413)
def too_large(e): return "Upload too large. Please choose smaller files (20 MB total).",413

if __name__ == "__main__":
    # For local development only. Use a production WSGI server when deployed.
    app.run(host="127.0.0.1",port=5000,debug=False)
