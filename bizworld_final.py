import os, re, json, uuid, sqlite3
from pathlib import Path
from datetime import timedelta, datetime
from functools import wraps
from urllib.parse import quote
from flask import Flask, request, redirect, url_for, render_template_string, session, flash, abort, send_from_directory, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# BIZWORLD MALAWI - upgraded seller + stock management app
# Render start command: gunicorn bizworld_final:app
# Set BIZWORLD_SECRET_KEY, BIZWORLD_ADMIN_PASSWORD and BIZWORLD_DATA_DIR=/var/data.
# Attach a persistent Render disk mounted at /var/data to preserve database and uploads.
# Free hosting plans may sleep; code cannot override host sleep rules. Use always-on hosting
# for guaranteed 24/7 operation. /health is an uptime-monitoring endpoint.

ROOT=Path(os.environ.get("BIZWORLD_DATA_DIR",Path(__file__).resolve().parent))
ROOT.mkdir(parents=True,exist_ok=True)
UPLOAD=ROOT/"uploads"; UPLOAD.mkdir(exist_ok=True)
DB=Path(os.environ.get("BIZWORLD_DB_PATH",str(ROOT/"bizworld.db")))
app=Flask(__name__)
app.secret_key=os.environ.get("BIZWORLD_SECRET_KEY") or "LOCAL-ONLY-"+uuid.uuid4().hex
app.config.update(MAX_CONTENT_LENGTH=20*1024*1024,SESSION_COOKIE_HTTPONLY=True,
 SESSION_COOKIE_SAMESITE="Lax",PERMANENT_SESSION_LIFETIME=timedelta(days=365))
if os.environ.get("RENDER") or os.environ.get("HTTPS")=="1": app.config["SESSION_COOKIE_SECURE"]=True
DISTRICTS=["Blantyre","Lilongwe","Mzuzu","Zomba","Mzimba","Kasungu","Mangochi","Karonga","Salima","Dedza","Other"]
CATEGORIES=["Salon & Cosmetics","Electronics & Phones","Food","Fashion & Clothes","Phones & Accessories","Grocery & Shops","Services","Other"]
IMAGES={"Salon & Cosmetics":"https://images.unsplash.com/photo-1560066984-138dadb4c035?w=800","Electronics & Phones":"https://images.unsplash.com/photo-1498049794561-7780e7231661?w=800","Food":"https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=800","Fashion & Clothes":"https://images.unsplash.com/photo-1445205170230-053b83016050?w=800","Phones & Accessories":"https://images.unsplash.com/photo-1511707171634-5f897ff02aa9?w=800","Grocery & Shops":"https://images.unsplash.com/photo-1578916171728-46686eac8d58?w=800","Services":"https://images.unsplash.com/photo-1521791136064-7986c2920216?w=800","Other":"https://images.unsplash.com/photo-1441986300917-64674bd600d8?w=800"}
IMG_EXT={"png","jpg","jpeg","webp"}; VID_EXT={"mp4","webm","mov"}

def db():
 c=sqlite3.connect(DB,timeout=30); c.row_factory=sqlite3.Row
 c.execute("PRAGMA foreign_keys=ON"); c.execute("PRAGMA journal_mode=WAL"); return c

def init_db():
 c=db()
 c.executescript("""
 CREATE TABLE IF NOT EXISTS sellers(id INTEGER PRIMARY KEY,username TEXT UNIQUE COLLATE NOCASE,password_hash TEXT NOT NULL,phone TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS businesses(id INTEGER PRIMARY KEY,seller_id INTEGER,name TEXT NOT NULL,category TEXT NOT NULL,district TEXT NOT NULL,town TEXT NOT NULL,phone TEXT NOT NULL,whatsapp TEXT NOT NULL,description TEXT NOT NULL,products TEXT DEFAULT '',price TEXT DEFAULT '',photos TEXT DEFAULT '[]',video TEXT DEFAULT '',views INTEGER DEFAULT 0,wa_clicks INTEGER DEFAULT 0,created_at TEXT DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(seller_id) REFERENCES sellers(id) ON DELETE SET NULL);
 CREATE TABLE IF NOT EXISTS stock_items(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL,seller_id INTEGER NOT NULL,name TEXT NOT NULL,description TEXT DEFAULT '',price TEXT DEFAULT '',quantity INTEGER DEFAULT 0,photo TEXT DEFAULT '',created_at TEXT DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE,FOREIGN KEY(seller_id) REFERENCES sellers(id) ON DELETE CASCADE);
 CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL,seller_id INTEGER,buyer_name TEXT NOT NULL,buyer_phone TEXT NOT NULL,message TEXT DEFAULT '',status TEXT DEFAULT 'pending',created_at TEXT DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE);
 CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY,password_hash TEXT NOT NULL);
 CREATE INDEX IF NOT EXISTS stock_business_idx ON stock_items(business_id);
 """)
 pw=os.environ.get("BIZWORLD_ADMIN_PASSWORD","")
 if pw and len(pw)>=14 and not c.execute("SELECT 1 FROM admins WHERE id=1").fetchone():
  c.execute("INSERT INTO admins VALUES(1,?)",(generate_password_hash(pw),))
 c.commit(); c.close()
init_db()

def csrf():
 if "csrf" not in session: session["csrf"]=uuid.uuid4().hex
 return session["csrf"]
def check_csrf():
 if request.form.get("csrf")!=session.get("csrf"): abort(400,"Form expired. Refresh and try again.")
def seller_only(fn):
 @wraps(fn)
 def w(*a,**k):
  if not session.get("seller_id"): return redirect(url_for("login",next=request.path))
  return fn(*a,**k)
 return w
def admin_only(fn):
 @wraps(fn)
 def w(*a,**k):
  if not session.get("admin"): return redirect(url_for("admin_login"))
  return fn(*a,**k)
 return w
def phone_clean(p):
 d=re.sub(r"\D","",p or "")
 return "265"+d[1:] if d.startswith("0") else d
def upload(f,allowed):
 if not f or not f.filename:return ""
 ext=f.filename.rsplit(".",1)[-1].lower() if "." in f.filename else ""
 if ext not in allowed:return ""
 n=uuid.uuid4().hex+"_"+secure_filename(f.filename); f.save(UPLOAD/n); return n
def remove_file(n):
 if n and "/" not in n and "\\\\" not in n:
  try:(UPLOAD/n).unlink(missing_ok=True)
  except OSError:pass
def photos(b):
 try:p=json.loads(b["photos"] or "[]")
 except Exception:p=[]
 return [url_for("files",name=x) for x in p] or [IMAGES.get(b["category"],IMAGES["Other"])]
def render(body,**kw):
 kw.setdefault("csrf",csrf()); kw.setdefault("q",request.args.get("q",""))
 return render_template_string(BASE+body,**kw)

CSS="""<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f7;color:#17202a;font:16px Arial;line-height:1.5;padding-bottom:75px}a{color:inherit;text-decoration:none}
header{background:#101820;color:white;padding:13px;position:sticky;top:0}.logo{font-size:26px;font-weight:900}.logo span{color:#ffb000}
input,select,textarea{width:100%;padding:13px;border:1px solid #999;border-radius:9px;font-size:16px;margin:6px 0 13px}label{font-weight:bold}
button,.btn{display:block;width:100%;padding:12px;background:#ffb000;color:#111;border:0;border-radius:9px;font-weight:bold;font-size:16px;text-align:center;margin-top:10px;cursor:pointer}
.wa{background:#128c51;color:white}.panel{background:white;margin:12px;padding:16px;border:1px solid #ddd;border-radius:13px}.panel h2{margin:0 0 10px;font-size:24px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;padding:10px}.card,.stock{background:white;border:1px solid #ddd;border-radius:11px;overflow:hidden}.photo{width:100%;height:150px;object-fit:cover}.pad{padding:10px}.title{font-size:18px;font-weight:800}.small{font-size:13px;color:#556}.price{font-size:18px;font-weight:bold}.green{color:#087a32;font-weight:bold}.flash{background:#fff3cd;padding:12px;margin:10px;border-radius:9px}
nav{position:fixed;bottom:0;left:0;right:0;background:white;border-top:1px solid #bbb;display:flex;justify-content:space-around;padding:9px;z-index:5}nav a{text-align:center;font-size:13px;font-weight:bold}
@media(min-width:800px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}.photo{height:210px}.panel{max-width:900px;margin:18px auto}}
</style>"""
BASE="""<!doctype html><html><head><meta name=viewport content="width=device-width,initial-scale=1"><meta name=theme-color content=#101820><link rel=manifest href=/manifest.json>"""+CSS+"""</head><body><header><a class=logo href="/">bizworld<span>.mw</span></a><form method=get action=/ style="display:flex;gap:5px"><input name=q value="{{q}}" placeholder="Search businesses and products" style="margin:8px 0"><button style="width:auto;margin:8px 0">Search</button></form></header>
{% for m in get_flashed_messages() %}<div class=flash>{{m}}</div>{% endfor %}<nav><a href="/">🏠<br>Home</a><a href="/add">＋<br>Sell</a><a href="/seller/dashboard">👤<br>My Shop</a><a href="/seller/orders">📦<br>Orders</a></nav>"""

@app.route("/health")
def health():
 try:
  c=db();c.execute("SELECT 1");c.close();return jsonify(status="ok",app="Bizworld Malawi")
 except Exception:return jsonify(status="error"),500
@app.route("/manifest.json")
def manifest():return jsonify(name="Bizworld Malawi",short_name="Bizworld",start_url="/",display="standalone",theme_color="#101820")
@app.route("/sw.js")
def sw():return "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>self.clients.claim());",200,{"Content-Type":"application/javascript"}

@app.route("/")
def home():
 q=request.args.get("q","").strip(); c=db()
 if q: rows=c.execute("SELECT * FROM businesses WHERE name LIKE ? OR description LIKE ? OR products LIKE ? OR town LIKE ? ORDER BY id DESC",(f"%{q}%",)*4).fetchall()
 else: rows=c.execute("SELECT * FROM businesses ORDER BY id DESC").fetchall()
 c.close(); data=[]
 for b in rows:
  d=dict(b);d["pic"]=photos(b)[0];data.append(d)
 body="""<div class=panel style="background:#101820;color:white;text-align:center"><h1>Shop Malawi 🇲🇼</h1><p>Discover local businesses and their latest stock.</p><a class=btn href=/add>List your business</a></div><div class=grid>
 {% for b in businesses %}<div class=card><a href="/business/{{b.id}}"><img class=photo src="{{b.pic}}"><div class=pad><div class=small>{{b.category}} • {{b.town}}, {{b.district}}</div><div class=title>{{b.name}}</div><p>{{b.description[:90]}}</p><div class=price>{{b.price or 'Contact seller'}}</div></div></a><div class=pad><a class=btn href="/business/{{b.id}}">View shop & stock</a><a class="btn wa" href="/wa/{{b.id}}">WhatsApp</a></div></div>{% endfor %}</div>{% if not businesses %}<div class=panel>No businesses yet. Be the first to list yours.</div>{% endif %}"""
 return render(body,businesses=data,q=q)

@app.route("/business/<int:bid>")
def business(bid):
 c=db();c.execute("UPDATE businesses SET views=views+1 WHERE id=?",(bid,));b=c.execute("SELECT * FROM businesses WHERE id=?",(bid,)).fetchone()
 if not b:c.close();abort(404)
 items=c.execute("SELECT * FROM stock_items WHERE business_id=? ORDER BY id DESC",(bid,)).fetchall();c.close()
 body="""<div class=panel><h2>{{b.name}}</h2><p class=small>{{b.category}} • {{b.town}}, {{b.district}} • 👁 {{b.views}} views</p>{% for p in pics %}<img src="{{p}}" style="width:100%;max-height:400px;object-fit:contain">{% endfor %}
 {% if b.video %}<video controls src="/uploads/{{b.video}}" style="width:100%"></video>{% endif %}<h2>{{b.price or 'Contact seller'}}</h2><p>{{b.description}}</p><p>{{b.products}}</p><a class=btn href="/order/{{b.id}}">Place order</a><a class="btn wa" href="/wa/{{b.id}}">Contact seller</a></div>
 <div class=panel><h2>🛍️ Available stock</h2>{% for x in items %}<div class="stock" style="padding:12px;margin:10px 0">{% if x.photo %}<img src="/uploads/{{x.photo}}" style="width:100%;max-height:180px;object-fit:contain">{% endif %}<b>{{x.name}}</b><p>{{x.description}}</p><div class=price>{{x.price or 'Contact for price'}}</div><div class=green>{% if x.quantity>0 %}In stock: {{x.quantity}}{% else %}Out of stock{% endif %}</div></div>{% else %}<p>No individual stock has been added yet.</p>{% endfor %}</div>"""
 return render(body,b=dict(b),pics=photos(b),items=items)

@app.route("/wa/<int:bid>")
def wa(bid):
 c=db();b=c.execute("SELECT * FROM businesses WHERE id=?",(bid,)).fetchone()
 if not b:c.close();abort(404)
 c.execute("UPDATE businesses SET wa_clicks=wa_clicks+1 WHERE id=?",(bid,));c.commit();c.close()
 return redirect("https://wa.me/"+b["whatsapp"]+"?text="+quote("Hello, I found your business on Bizworld."))

@app.route("/add",methods=["GET","POST"])
def add():
 if request.method=="POST":
  check_csrf();f=request.form
  if any(not f.get(k,"").strip() for k in ["name","town","phone","description"]) or f.get("category") not in CATEGORIES or f.get("district") not in DISTRICTS:flash("Please complete all required fields.")
  else:
   pics=[upload(x,IMG_EXT) for x in request.files.getlist("photos")[:5]];pics=[x for x in pics if x]
   video=upload(request.files.get("video"),VID_EXT);p=f["phone"].strip();c=db()
   c.execute("""INSERT INTO businesses(seller_id,name,category,district,town,phone,whatsapp,description,products,price,photos,video) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
   (session.get("seller_id"),f["name"].strip(),f["category"],f["district"],f["town"].strip(),p,phone_clean(p),f["description"].strip(),f.get("products",""),f.get("price",""),json.dumps(pics),video))
   c.commit();c.close();flash("Business listing published.")
   return redirect("/seller/dashboard" if session.get("seller_id") else "/seller/login")
 body="""<div class=panel><h2>List your business</h2><form method=post enctype=multipart/form-data><input type=hidden name=csrf value="{{csrf}}">
 <label>Business name</label><input name=name required><label>Category</label><select name=category>{% for x in cats %}<option>{{x}}</option>{% endfor %}</select>
 <label>District</label><select name=district>{% for x in districts %}<option>{{x}}</option>{% endfor %}</select><label>Town</label><input name=town required>
 <label>Phone / WhatsApp</label><input name=phone required><label>Price</label><input name=price><label>Description</label><textarea name=description required></textarea>
 <label>Products/services summary</label><input name=products><label>Photos (up to 5)</label><input type=file name=photos multiple accept=".png,.jpg,.jpeg,.webp">
 <label>Video (optional)</label><input type=file name=video accept=".mp4,.webm,.mov"><button>Publish business</button></form></div>"""
 return render(body,cats=CATEGORIES,districts=DISTRICTS)

@app.route("/seller/register",methods=["GET","POST"])
def register():
 if request.method=="POST":
  check_csrf();u=request.form.get("username","").strip();p=request.form.get("password","");ph=request.form.get("phone","").strip()
  if len(u)<3 or len(p)<10 or len(re.sub(r"\D","",ph))<9:flash("Username 3+ characters, password 10+ characters and valid phone are required.")
  else:
   c=db()
   try:c.execute("INSERT INTO sellers(username,password_hash,phone) VALUES(?,?,?)",(u,generate_password_hash(p),ph));c.commit();flash("Account created. Sign in.");return redirect(url_for("login"))
   except sqlite3.IntegrityError:flash("Username already exists.")
   finally:c.close()
 return render("""<div class=panel><h2>Seller registration</h2><form method=post><input type=hidden name=csrf value="{{csrf}}"><label>Username</label><input name=username required><label>Phone</label><input name=phone required><label>Password (10+ characters)</label><input type=password name=password minlength=10 required><button>Create account</button></form><a href=/seller/login>Sign in</a></div>""")

@app.route("/seller/login",methods=["GET","POST"])
def login():
 if request.method=="POST":
  check_csrf();c=db();s=c.execute("SELECT * FROM sellers WHERE username=?",(request.form.get("username","").strip(),)).fetchone();c.close()
  if s and check_password_hash(s["password_hash"],request.form.get("password","")):
   session.clear();session.permanent=True;session["seller_id"]=s["id"];session["seller_name"]=s["username"];session["csrf"]=uuid.uuid4().hex
   return redirect(url_for("dashboard"))
  flash("Incorrect username or password.")
 return render("""<div class=panel><h2>Seller login</h2><form method=post><input type=hidden name=csrf value="{{csrf}}"><label>Username</label><input name=username required><label>Password</label><input type=password name=password required><button>Sign in</button></form><a href=/seller/register>Create seller account</a></div>""")

@app.route("/seller/dashboard")
@seller_only
def dashboard():
 c=db();bs=c.execute("SELECT * FROM businesses WHERE seller_id=? ORDER BY id DESC",(session["seller_id"],)).fetchall()
 count=c.execute("SELECT COUNT(*) n FROM stock_items WHERE seller_id=?",(session["seller_id"],)).fetchone()["n"]
 orders=c.execute("SELECT COUNT(*) n FROM orders WHERE seller_id=? AND status='pending'",(session["seller_id"],)).fetchone()["n"];c.close()
 body="""<div class=panel><h2>My seller dashboard</h2><p>Welcome {{name}}. You have {{bs|length}} business pages, {{count}} stock items and {{orders}} pending orders.</p><a class=btn href=/add>Add another business</a><a class=btn href=/seller/orders>View orders</a><a class=btn href=/seller/logout>Logout</a></div><div class=grid>
 {% for b in bs %}<div class=card><img class=photo src="{{pics(b)[0]}}"><div class=pad><div class=title>{{b.name}}</div><a class=btn href="/business/{{b.id}}">View public page</a><a class=btn href="/seller/stock/{{b.id}}">📦 Add / Manage New Stock</a><a class=btn href="/seller/edit/{{b.id}}">Edit business details</a></div></div>{% endfor %}</div>{% if not bs %}<div class=panel>You have no business pages. Add one to get started.</div>{% endif %}"""
 return render(body,bs=bs,count=count,orders=orders,name=session.get("seller_name"),pics=photos)

@app.route("/seller/stock/<int:bid>",methods=["GET","POST"])
@seller_only
def stock_manage(bid):
 c=db();b=c.execute("SELECT * FROM businesses WHERE id=? AND seller_id=?",(bid,session["seller_id"])).fetchone()
 if not b:c.close();abort(404)
 if request.method=="POST":
  check_csrf();name=request.form.get("name","").strip()
  try:qty=max(0,int(request.form.get("quantity","0")))
  except ValueError:qty=0
  if len(name)<2:flash("Enter the product name.")
  else:
   photo=upload(request.files.get("photo"),IMG_EXT)
   c.execute("INSERT INTO stock_items(business_id,seller_id,name,description,price,quantity,photo) VALUES(?,?,?,?,?,?,?)",
   (bid,session["seller_id"],name,request.form.get("description","").strip(),request.form.get("price","").strip(),qty,photo))
   c.commit();flash("New stock added! It is now shown on your public business page.")
   c.close();return redirect(url_for("stock_manage",bid=bid))
 items=c.execute("SELECT * FROM stock_items WHERE business_id=? AND seller_id=? ORDER BY id DESC",(bid,session["seller_id"])).fetchall();c.close()
 body="""<div class=panel><h2>📦 Add new stock to {{b.name}}</h2><p>Products added here automatically appear on your existing public business page. You can return and add more stock whenever you receive new items.</p>
 <form method=post enctype=multipart/form-data><input type=hidden name=csrf value="{{csrf}}"><label>Product name</label><input name=name required placeholder="e.g. Agham Perfume">
 <label>Description</label><textarea name=description placeholder="Product details"></textarea><label>Price (MK)</label><input name=price placeholder="10000">
 <label>Quantity available</label><input type=number name=quantity min=0 value=1 required><label>Product photo</label><input type=file name=photo accept=".png,.jpg,.jpeg,.webp"><button>＋ Add New Stock</button></form>
 <a class=btn href="/business/{{b.id}}">View my public business page</a><a class=btn href=/seller/dashboard>Back to dashboard</a></div>
 <div class=panel><h2>Current stock ({{items|length}})</h2>{% for x in items %}<div class=stock style="padding:12px;margin:10px 0">{% if x.photo %}<img src="/uploads/{{x.photo}}" style="width:100%;max-height:160px;object-fit:contain">{% endif %}<b>{{x.name}}</b><p>{{x.description}}</p><div class=price>{{x.price}}</div><p>Quantity: {{x.quantity}}</p><form method=post action="/seller/stock/delete/{{x.id}}"><input type=hidden name=csrf value="{{csrf}}"><button>Delete stock item</button></form></div>{% else %}<p>No stock yet. Add your first item above.</p>{% endfor %}</div>"""
 return render(body,b=dict(b),items=items)

@app.route("/seller/stock/delete/<int:item_id>",methods=["POST"])
@seller_only
def stock_delete(item_id):
 check_csrf();c=db();x=c.execute("SELECT * FROM stock_items WHERE id=? AND seller_id=?",(item_id,session["seller_id"])).fetchone()
 if x:remove_file(x["photo"]);c.execute("DELETE FROM stock_items WHERE id=?",(item_id,));c.commit();flash("Stock item deleted.")
 c.close();return redirect(request.referrer or url_for("dashboard"))

@app.route("/seller/edit/<int:bid>",methods=["GET","POST"])
@seller_only
def business_edit(bid):
 c=db();b=c.execute("SELECT * FROM businesses WHERE id=? AND seller_id=?",(bid,session["seller_id"])).fetchone()
 if not b:c.close();abort(404)
 if request.method=="POST":
  check_csrf();f=request.form;p=f["phone"].strip()
  new=[upload(x,IMG_EXT) for x in request.files.getlist("photos")[:5]];new=[x for x in new if x]
  v=upload(request.files.get("video"),VID_EXT)
  if new:
   try:
    for old in json.loads(b["photos"] or "[]"):remove_file(old)
   except Exception:pass
  if v:remove_file(b["video"])
  c.execute("""UPDATE businesses SET name=?,category=?,district=?,town=?,phone=?,whatsapp=?,description=?,products=?,price=?,
  photos=CASE WHEN ?!='[]' THEN ? ELSE photos END,video=CASE WHEN ?!='' THEN ? ELSE video END
  WHERE id=? AND seller_id=?""",(f["name"],f["category"],f["district"],f["town"],p,phone_clean(p),f["description"],f.get("products",""),f.get("price",""),json.dumps(new),json.dumps(new),v,v,bid,session["seller_id"]))
  c.commit();c.close();flash("Business details updated.");return redirect(url_for("dashboard"))
 c.close()
 body="""<div class=panel><h2>Edit business page</h2><form method=post enctype=multipart/form-data><input type=hidden name=csrf value="{{csrf}}">
 <label>Business name</label><input name=name value="{{b.name}}" required><label>Category</label><select name=category>{% for x in cats %}<option {% if x==b.category %}selected{% endif %}>{{x}}</option>{% endfor %}</select>
 <label>District</label><select name=district>{% for x in districts %}<option {% if x==b.district %}selected{% endif %}>{{x}}</option>{% endfor %}</select>
 <label>Town</label><input name=town value="{{b.town}}" required><label>Phone</label><input name=phone value="{{b.phone}}" required><label>Price</label><input name=price value="{{b.price}}">
 <label>Description</label><textarea name=description required>{{b.description}}</textarea><label>Products summary</label><input name=products value="{{b.products}}">
 <label>Replace photos (optional)</label><input type=file name=photos multiple><label>Replace video (optional)</label><input type=file name=video><button>Save changes</button></form><a class=btn href="/seller/stock/{{b.id}}">Add / manage stock</a></div>"""
 return render(body,b=dict(b),cats=CATEGORIES,districts=DISTRICTS)

@app.route("/order/<int:bid>",methods=["GET","POST"])
def order(bid):
 c=db();b=c.execute("SELECT * FROM businesses WHERE id=?",(bid,)).fetchone();c.close()
 if not b:abort(404)
 if request.method=="POST":
  check_csrf();n=request.form.get("name","").strip();p=request.form.get("phone","").strip()
  if len(n)<2 or len(re.sub(r"\D","",p))<9:flash("Enter your name and valid phone number.")
  else:
   c=db();c.execute("INSERT INTO orders(business_id,seller_id,buyer_name,buyer_phone,message) VALUES(?,?,?,?,?)",(bid,b["seller_id"],n,p,request.form.get("message","")));c.commit();c.close();flash("Order sent to seller.");return redirect(url_for("business",bid=bid))
 return render("""<div class=panel><h2>Order from {{b.name}}</h2><form method=post><input type=hidden name=csrf value="{{csrf}}"><label>Your name</label><input name=name required><label>Phone / WhatsApp</label><input name=phone required><label>Order details</label><textarea name=message></textarea><button>Send order</button></form></div>""",b=dict(b))

@app.route("/seller/orders")
@seller_only
def seller_orders():
 c=db();rows=c.execute("SELECT o.*,b.name shop FROM orders o JOIN businesses b ON b.id=o.business_id WHERE o.seller_id=? ORDER BY o.id DESC",(session["seller_id"],)).fetchall();c.close()
 body="""<div class=panel><h2>My orders</h2><a class=btn href=/seller/dashboard>Dashboard</a></div>{% for o in rows %}<div class=panel><b>{{o.shop}} — Order #{{o.id}}</b><p>{{o.buyer_name}} • {{o.buyer_phone}}</p><p>{{o.message}}</p><p>Status: {{o.status}}</p><a class="btn wa" href="https://wa.me/{{phone(o.buyer_phone)}}">Reply on WhatsApp</a></div>{% else %}<div class=panel>No orders yet.</div>{% endfor %}"""
 return render(body,rows=rows,phone=phone_clean)

@app.route("/seller/logout")
def logout():session.clear();return redirect("/")

@app.route("/admin/setup",methods=["GET","POST"])
def admin_setup():
 c=db();exists=c.execute("SELECT 1 FROM admins WHERE id=1").fetchone();c.close()
 if exists:return "Admin already configured.",403
 if request.method=="POST":
  check_csrf();p=request.form.get("password","")
  if len(p)<14:flash("Use at least 14 characters.")
  else:
   c=db();c.execute("INSERT INTO admins VALUES(1,?)",(generate_password_hash(p),));c.commit();c.close();return redirect(url_for("admin_login"))
 return render("""<div class=panel><h2>One-time admin setup</h2><form method=post><input type=hidden name=csrf value="{{csrf}}"><label>Create admin password (14+ characters)</label><input type=password name=password minlength=14 required><button>Set admin password</button></form></div>""")

@app.route("/admin/login",methods=["GET","POST"])
def admin_login():
 if request.method=="POST":
  check_csrf();c=db();a=c.execute("SELECT * FROM admins WHERE id=1").fetchone();c.close()
  if a and check_password_hash(a["password_hash"],request.form.get("password","")):
   session.clear();session.permanent=True;session["admin"]=True;session["csrf"]=uuid.uuid4().hex;return redirect("/admin")
  flash("Incorrect password. First-time setup: visit /admin/setup.")
 return render("""<div class=panel><h2>Admin login</h2><form method=post><input type=hidden name=csrf value="{{csrf}}"><label>Password</label><input type=password name=password required><button>Sign in</button></form></div>""")

@app.route("/admin")
@admin_only
def admin_home():
 c=db();bs=c.execute("SELECT * FROM businesses ORDER BY id DESC").fetchall();s=c.execute("SELECT COUNT(*) n FROM sellers").fetchone()["n"];o=c.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"];c.close()
 body="""<div class=panel><h2>Admin panel</h2><p>{{bs|length}} businesses • {{s}} sellers • {{o}} orders</p><a class=btn href=/admin/logout>Logout</a></div>{% for b in bs %}<div class=panel><b>{{b.name}}</b> — {{b.district}}<form method=post action="/admin/delete/{{b.id}}"><input type=hidden name=csrf value="{{csrf}}"><button>Delete business</button></form></div>{% endfor %}"""
 return render(body,bs=bs,s=s,o=o)

@app.route("/admin/delete/<int:bid>",methods=["POST"])
@admin_only
def admin_delete(bid):
 check_csrf();c=db();items=c.execute("SELECT photo FROM stock_items WHERE business_id=?",(bid,)).fetchall()
 for x in items:remove_file(x["photo"])
 b=c.execute("SELECT * FROM businesses WHERE id=?",(bid,)).fetchone()
 if b:
  try:
   for x in json.loads(b["photos"] or "[]"):remove_file(x)
  except Exception:pass
  remove_file(b["video"]);c.execute("DELETE FROM businesses WHERE id=?",(bid,));c.commit()
 c.close();flash("Business deleted.");return redirect("/admin")
@app.route("/admin/logout")
def admin_logout():session.clear();return redirect("/")
@app.route("/uploads/<name>")
def files(name):
 if "/" in name or "\\\\" in name or ".." in name:abort(404)
 return send_from_directory(UPLOAD,name)
@app.errorhandler(413)
def too_large(e):return "Upload too large (20 MB maximum).",413
@app.errorhandler(404)
def missing(e):return render("<div class=panel><h2>Page not found</h2><a class=btn href=/>Home</a></div>"),404

if __name__=="__main__":
 app.run(host="0.0.0.0",port=int(os.environ.get("PORT",5000)),debug=False)
