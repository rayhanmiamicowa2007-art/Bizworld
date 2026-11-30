"""Bizworld Malawi marketplace.
Install: pip install flask gunicorn
Run: python bizworld_final.py
For deployment, set BIZWORLD_SECRET_KEY and BIZWORLD_ADMIN_WHATSAPP.
Set BIZWORLD_ADMIN_PASSWORD before first run to create the initial admin account.
"""
import os, sqlite3, uuid, json, re
from pathlib import Path
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import quote
from flask import Flask, request, redirect, url_for, render_template_string, session, flash, abort, send_from_directory, jsonify, Response
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

BASE = Path(__file__).resolve().parent
UPLOAD_DIR = BASE / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
DB_PATH = Path(os.environ.get("BIZWORLD_DB_PATH", str(BASE / "bizworld.db")))
ADMIN_WHATSAPP = os.environ.get("BIZWORLD_ADMIN_WHATSAPP", "265986765421")
PACKAGES = {"7 days": ("MK 5,000", 7), "14 days": ("MK 9,000", 14), "30 days": ("MK 15,000", 30)}
app = Flask(__name__)
app.secret_key = os.environ.get("BIZWORLD_SECRET_KEY", "")
if not app.secret_key:
    # Local development fallback only. Set a stable secret in deployment.
    app.secret_key = "local-only-" + uuid.uuid4().hex
app.config.update(UPLOAD_FOLDER=str(UPLOAD_DIR), MAX_CONTENT_LENGTH=20*1024*1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

DISTRICTS = ["Blantyre", "Lilongwe", "Mzuzu", "Zomba", "Mzimba", "Kasungu", "Mangochi", "Karonga", "Salima", "Dedza", "Other"]
CATEGORIES = ["Salon & Cosmetics", "Electronics & Phones", "Food", "Fashion & Clothes", "Phones & Accessories", "Grocery & Shops", "Services", "Other"]
EMOJI = {"Salon & Cosmetics":"💇‍♀️", "Electronics & Phones":"💻", "Food":"🍔", "Fashion & Clothes":"👗", "Phones & Accessories":"📱", "Grocery & Shops":"🛒", "Services":"🔧", "Other":"🛍️"}
PHOTOS = {"Salon & Cosmetics":"https://images.unsplash.com/photo-1560066984-138dadb4c035?w=800&q=80", "Electronics & Phones":"https://images.unsplash.com/photo-1498049794561-7780e7231661?w=800&q=80", "Food":"https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=800&q=80", "Fashion & Clothes":"https://images.unsplash.com/photo-1445205170230-053b83016050?w=800&q=80", "Phones & Accessories":"https://images.unsplash.com/photo-1511707171634-5f897ff02aa9?w=800&q=80", "Grocery & Shops":"https://images.unsplash.com/photo-1578916171728-46686eac8d58?w=800&q=80", "Services":"https://images.unsplash.com/photo-1521791136064-7986c2920216?w=800&q=80", "Other":"https://images.unsplash.com/photo-1441986300917-64674bd600d8?w=800&q=80"}
ALLOWED_IMAGES = {"png", "jpg", "jpeg", "webp"}; ALLOWED_VIDEOS = {"mp4", "webm", "mov"}; PER_PAGE=20

def db():
    c=sqlite3.connect(DB_PATH, timeout=30); c.row_factory=sqlite3.Row; c.execute("PRAGMA foreign_keys=ON"); c.execute("PRAGMA journal_mode=WAL"); return c

def init_db():
    c=db(); c.executescript("""
    CREATE TABLE IF NOT EXISTS sellers (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL, phone TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS businesses (id INTEGER PRIMARY KEY AUTOINCREMENT, seller_id INTEGER, name TEXT NOT NULL, category TEXT NOT NULL, district TEXT NOT NULL, town TEXT NOT NULL, phone TEXT NOT NULL, whatsapp TEXT NOT NULL, description TEXT NOT NULL, products TEXT DEFAULT '', photo TEXT DEFAULT '', video TEXT DEFAULT '', price TEXT DEFAULT '', photos TEXT DEFAULT '[]', promoted INTEGER DEFAULT 0, promoted_until TEXT DEFAULT '', views INTEGER DEFAULT 0, wa_clicks INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(seller_id) REFERENCES sellers(id) ON DELETE SET NULL);
    CREATE TABLE IF NOT EXISTS admins (id INTEGER PRIMARY KEY, password_hash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS promotion_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, business_id INTEGER NOT NULL, seller_id INTEGER NOT NULL, package TEXT NOT NULL, status TEXT DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE, FOREIGN KEY(seller_id) REFERENCES sellers(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY AUTOINCREMENT, business_id INTEGER NOT NULL, seller_id INTEGER, buyer_name TEXT NOT NULL, buyer_phone TEXT NOT NULL, message TEXT DEFAULT '', status TEXT DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(business_id) REFERENCES businesses(id) ON DELETE CASCADE);
    CREATE INDEX IF NOT EXISTS idx_business_category ON businesses(category); CREATE INDEX IF NOT EXISTS idx_business_district ON businesses(district); CREATE INDEX IF NOT EXISTS idx_orders_seller ON orders(seller_id);
    """)
    cols={r[1] for r in c.execute("PRAGMA table_info(businesses)")}
    for col,decl in {"seller_id":"INTEGER","photos":"TEXT DEFAULT '[]'","video":"TEXT DEFAULT ''","price":"TEXT DEFAULT ''","promoted":"INTEGER DEFAULT 0","promoted_until":"TEXT DEFAULT ''","views":"INTEGER DEFAULT 0","wa_clicks":"INTEGER DEFAULT 0"}.items():
        if col not in cols: c.execute(f"ALTER TABLE businesses ADD COLUMN {col} {decl}")
    # Optional first-run admin provisioning from environment; remove the env var after setup.
    admin_pw=os.environ.get("BIZWORLD_ADMIN_PASSWORD", "")
    if admin_pw and len(admin_pw)>=14 and not c.execute("SELECT 1 FROM admins WHERE id=1").fetchone():
        c.execute("INSERT INTO admins (id,password_hash) VALUES (1,?)", (generate_password_hash(admin_pw),))
    c.execute("UPDATE businesses SET promoted=0 WHERE promoted=1 AND promoted_until!='' AND promoted_until < ?",(datetime.utcnow().isoformat(),))
    c.commit(); c.close()
init_db()

def csrf_token():
    if "csrf" not in session: session["csrf"]=uuid.uuid4().hex
    return session["csrf"]
def check_csrf():
    if not request.form.get("csrf") or request.form.get("csrf") != session.get("csrf"): abort(400,"Invalid form token. Refresh and try again.")
def seller_required(fn):
    @wraps(fn)
    def inner(*a,**kw):
        if not session.get("seller_id"): return redirect(url_for("seller_login", next=request.path))
        return fn(*a,**kw)
    return inner
def admin_required(fn):
    @wraps(fn)
    def inner(*a,**kw):
        if not session.get("admin"): return redirect(url_for("admin_login"))
        return fn(*a,**kw)
    return inner
def to_whatsapp(p):
    p=re.sub(r"[\s+()-]", "", str(p or "")); return "265"+p[1:] if p.startswith("0") else p
def save_upload(file,allowed):
    if not file or not file.filename: return ""
    ext=file.filename.rsplit(".",1)[-1].lower() if "." in file.filename else ""
    if ext not in allowed: return ""
    name=uuid.uuid4().hex+"_"+(secure_filename(file.filename) or "file")
    file.save(UPLOAD_DIR/name); return name
def remove_upload(name):
    if name and "/" not in name and "\\" not in name:
        try: (UPLOAD_DIR/name).unlink(missing_ok=True)
        except OSError: pass
def pics_for(row):
    try: pics=json.loads(row["photos"] or "[]")
    except Exception: pics=[]
    if pics: return [url_for("uploads",name=p) for p in pics]
    if row["photo"]: return [url_for("uploads",name=row["photo"])]
    return [PHOTOS.get(row["category"],PHOTOS["Other"])]
def money(v):
    v=str(v or "").strip(); return v if v and len(v)<=30 else ""
def is_promoted(row):
    if not row["promoted"]: return False
    u=row["promoted_until"] if "promoted_until" in row.keys() else ""
    return not (u and u<datetime.utcnow().isoformat())

MANIFEST={"name":"Bizworld Malawi","short_name":"Bizworld","description":"Shop Malawi - local businesses marketplace","start_url":"/","display":"standalone","background_color":"#101820","theme_color":"#101820","icons":[{"src":"/icon.svg","sizes":"any","type":"image/svg+xml"}]}
SW_JS="""const CACHE='bizworld-v4'; self.addEventListener('install',e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(['/','/manifest.json'])));self.skipWaiting()}); self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.map(x=>x!==CACHE?caches.delete(x):Promise.resolve()))));self.clients.claim()}); self.addEventListener('fetch',e=>{if(e.request.method==='GET'){e.respondWith(caches.match(e.request).then(r=>r||fetch(e.request).catch(()=>caches.match('/'))))}});"""
ICON='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="90" fill="#101820"/><text x="256" y="360" font-family="Arial" font-size="280" font-weight="900" fill="#ffb000" text-anchor="middle">B</text></svg>'
@app.route('/manifest.json')
def manifest(): return jsonify(MANIFEST)
@app.route('/sw.js')
def sw(): return Response(SW_JS,mimetype='application/javascript')
@app.route('/icon.svg')
def icon(): return Response(ICON,mimetype='image/svg+xml')

STYLE="""<style>
*{box-sizing:border-box}body{margin:0;font-family:Arial,Helvetica,sans-serif;background:#f4f6f8;color:#17202a;padding-bottom:96px;font-size:20px;line-height:1.6}.header{background:#101820;color:white;padding:16px;position:sticky;top:0;z-index:9}.row{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}.logo{font-size:34px;font-weight:900}.logo span{color:#ffb000}.tag{font-size:16px;color:#ffb000;font-weight:bold}.search{display:flex;margin-top:12px;border-radius:12px;overflow:hidden}.search input{flex:1;min-width:0;border:0;padding:16px;font-size:20px}.search button,.button{background:#ffb000;color:#111;border:0;padding:16px 20px;font-weight:800;border-radius:12px;cursor:pointer;font-size:20px;line-height:1.4}.hero{background:#101820;color:#fff;margin:14px;border-radius:18px;padding:26px;text-align:center;border:2px solid #ffb000}.hero h1{margin:0;font-size:38px;line-height:1.25}.hero p{color:#ffb000;font-weight:bold;font-size:23px}.chips{display:flex;gap:10px;overflow:auto;padding:12px}.chips a{background:white;border:1px solid #ddd;border-radius:12px;padding:14px;min-width:120px;text-align:center;font-weight:bold;font-size:18px}.chips b{display:block;font-size:32px}.section{font-size:28px;font-weight:900;padding:14px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;padding:0 12px}.card{background:white;border:1px solid #ddd;border-radius:15px;overflow:hidden;position:relative}.photo{width:100%;height:190px;object-fit:cover;background:#eee}.cardbody{padding:14px}.small{font-size:17px;color:#445;font-weight:bold;line-height:1.5}.title{font-weight:900;font-size:23px;margin:6px 0;line-height:1.35}.price{font-size:26px;font-weight:900;margin:8px 0}.green{color:#087a32;font-weight:bold;font-size:19px}.button{display:block;text-align:center;margin-top:12px}.wa{background:#128c51;color:white}.badge{position:absolute;top:10px;left:10px;background:#ffb000;color:#111;font-size:16px;font-weight:900;padding:6px 10px;border-radius:20px}.panel{background:white;margin:14px;padding:20px;border:1px solid #ddd;border-radius:16px;font-size:20px}.panel h2{font-size:30px;line-height:1.3;margin:0 0 10px}.panel p{font-size:20px;line-height:1.6}input,select,textarea{width:100%;padding:17px;border:1px solid #999;border-radius:10px;font-size:20px;margin:8px 0 16px;line-height:1.5;color:#111;background:white}label{font-weight:bold;font-size:20px}.bottom{position:fixed;bottom:0;left:0;right:0;background:white;border-top:1px solid #aaa;display:flex;justify-content:space-around;padding:12px 6px;z-index:10}.bottom a{text-align:center;font-size:17px;font-weight:bold;min-width:20%}.bottom b{display:block;font-size:25px}.flash{margin:12px;padding:16px;background:#fff3cd;border-radius:10px;font-size:20px}.footer{padding:20px;text-align:center;color:#667;font-size:17px}.pager{display:flex;gap:8px;justify-content:center;padding:16px;font-size:20px}.pager a{background:white;border:1px solid #ddd;padding:12px 16px;border-radius:10px;font-weight:bold}.order{border-left:5px solid #ffb000}.install{background:#e8f5e9;border:1px solid #128c51}.muted{color:#667;font-size:17px}
@media(min-width:800px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}.photo{height:230px}body{font-size:21px}.panel{max-width:1100px;margin:20px auto}}
</style>"""
PWA_HEAD="""<link rel="manifest" href="/manifest.json"><meta name="theme-color" content="#101820"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes"><link rel="apple-touch-icon" href="/icon.svg"><script>if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js');}</script>"""
BASE_HTML=PWA_HEAD+STYLE+"""<div class=header><div class=row><a class=logo href=/>bizworld<span>.mw</span></a><span class=tag>🇲🇼 MALAWI MARKETPLACE</span></div><form class=search method=get action=/><input name=q value='{{q|default("")}}' placeholder='Search shops, products, town...'><button>🔎</button></form></div>{% for message in get_flashed_messages() %}<div class=flash>{{message}}</div>{% endfor %}<div class=bottom><a href=/>🏠<b>Home</b></a><a href=/add>＋<b>Sell</b></a><a href=/seller/dashboard>👤<b>My Shop</b></a><a href=/seller/orders>📦<b>Orders</b></a></div>"""
HOME=BASE_HTML+"""{% block body %}<div class=hero><h1>Shop Malawi 🇲🇼</h1><p>Discover local businesses and order directly.</p><a class=button href=/add>List your business FREE</a></div><div class='panel install' id=installBox style='display:none'><b>📱 Install Bizworld App</b><p>Use your browser menu to add Bizworld to your home screen.</p></div><script>window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();document.getElementById('installBox').style.display='block';});</script><div class=chips>{% for c in categories %}<a href='/?category={{c|urlencode}}'><b>{{emoji.get(c,'🛍️')}}</b>{{c}}</a>{% endfor %}</div><div class=panel><form method=get><label>District</label><select name=district><option value=All>All districts</option>{% for d in districts %}<option value='{{d}}' {% if d==district %}selected{% endif %}>{{d}}</option>{% endfor %}</select><label>Category</label><select name=category><option value=All>All categories</option>{% for c in categories %}<option value='{{c}}' {% if c==cat %}selected{% endif %}>{{c}}</option>{% endfor %}</select><label>Sort</label><select name=sort><option value=newest {% if sort=='newest' %}selected{% endif %}>Newest</option><option value=price_low {% if sort=='price_low' %}selected{% endif %}>Price Low-High</option><option value=price_high {% if sort=='price_high' %}selected{% endif %}>Price High-Low</option><option value=views {% if sort=='views' %}selected{% endif %}>Most viewed</option></select><input type=hidden name=q value='{{q}}'><button class=button>Apply filters</button></form></div>{% if featured %}<div class=section>⭐ Featured businesses</div><div class=grid>{% for b in featured %}<div class=card><span class=badge>⭐ FEATURED</span><a href='/business/{{b.id}}'><img class=photo src='{{b.pics[0]}}'><div class=cardbody><div class=small>{{b.category}} • {{b.town}}, {{b.district}}</div><div class=title>{{b.name}}</div><div>{{b.description[:95]}}</div><div class=price>{{b.price or 'Contact seller'}}</div><div class=green>● Available • 👁️ {{b.views}}</div></div></a><div class=cardbody><a class=button href='/order/{{b.id}}'>🛒 Order Now</a><a class='button wa' href='/wa/{{b.id}}'>Order on WhatsApp</a></div></div>{% endfor %}</div>{% endif %}<div class=section>All businesses</div><div class=grid>{% for b in businesses %}<div class=card>{% if b.is_promoted %}<span class=badge>⭐ FEATURED</span>{% endif %}<a href='/business/{{b.id}}'><img class=photo src='{{b.pics[0]}}'><div class=cardbody><div class=small>{{b.category}} • {{b.town}}, {{b.district}}</div><div class=title>{{b.name}}</div><div>{{b.description[:95]}}</div><div class=price>{{b.price or 'Contact seller'}}</div><div class=green>● Available • 👁️ {{b.views}}</div></div></a><div class=cardbody><a class=button href='/order/{{b.id}}'>🛒 Order Now</a><a class='button wa' href='/wa/{{b.id}}'>WhatsApp</a></div></div>{% endfor %}</div>{% if not businesses %}<div class=panel>No businesses found.</div>{% endif %}<div class=pager>{% if page>1 %}<a href='/?page={{page-1}}&q={{q|urlencode}}&district={{district|urlencode}}&category={{cat|urlencode}}&sort={{sort}}'>← Previous</a>{% endif %}<span style='padding:10px'>Page {{page}}</span>{% if has_next %}<a href='/?page={{page+1}}&q={{q|urlencode}}&district={{district|urlencode}}&category={{cat|urlencode}}&sort={{sort}}'>Next →</a>{% endif %}</div><div class=footer>Bizworld Malawi • Support local businesses • <a href=/admin/login>Admin</a></div>{% endblock %}"""
FORM=BASE_HTML+"""{% block body %}<div class=panel><h2>{{heading}}</h2><form method=post enctype=multipart/form-data><input type=hidden name=csrf value='{{csrf}}'>{% for key,label,kind,required in fields %}<label>{{label}}</label>{% if kind=='select_category' %}<select name={{key}} required>{% for v in categories %}<option>{{v}}</option>{% endfor %}</select>{% elif kind=='select_district' %}<select name={{key}} required>{% for v in districts %}<option>{{v}}</option>{% endfor %}</select>{% elif kind=='textarea' %}<textarea name={{key}} required></textarea>{% else %}<input name={{key}} {% if required %}required{% endif %} {% if kind %}type={{kind}}{% endif %}>{% endif %}{% endfor %}{% if uploads %}<label>Photos (up to 5)</label><input type=file name=photos multiple accept='.png,.jpg,.jpeg,.webp'><label>Video (optional)</label><input type=file name=video accept='.mp4,.webm,.mov'>{% endif %}<button class=button>{{button}}</button></form></div>{% endblock %}"""
@app.context_processor
def inject(): return {"csrf":csrf_token()}

@app.route('/')
def home():
    district=request.args.get('district','All'); cat=request.args.get('category','All'); q=request.args.get('q','').strip(); sort=request.args.get('sort','newest')
    if district not in DISTRICTS+['All']: district='All'
    if cat not in CATEGORIES+['All']: cat='All'
    if sort not in ('newest','price_low','price_high','views'): sort='newest'
    try: page=max(1,int(request.args.get('page','1')))
    except ValueError: page=1
    sql='SELECT * FROM businesses WHERE 1=1'; args=[]
    if district!='All': sql+=' AND district=?'; args.append(district)
    if cat!='All': sql+=' AND category=?'; args.append(cat)
    if q: sql+=' AND (name LIKE ? OR description LIKE ? OR products LIKE ? OR town LIKE ?)'; args += [f'%{q}%']*4
    c=db(); featured=[]
    for r in c.execute("SELECT * FROM businesses WHERE promoted=1 AND (promoted_until='' OR promoted_until>=?) ORDER BY id DESC LIMIT 4",(datetime.utcnow().isoformat(),)).fetchall():
        d=dict(r); d['pics']=pics_for(r); d['is_promoted']=True; featured.append(d)
    order={'price_low':" ORDER BY promoted DESC, CAST(REPLACE(REPLACE(price,',',''),'MK','') AS NUMERIC) ASC, id DESC",'price_high':" ORDER BY promoted DESC, CAST(REPLACE(REPLACE(price,',',''),'MK','') AS NUMERIC) DESC, id DESC",'views':" ORDER BY promoted DESC, views DESC, id DESC"}.get(sort," ORDER BY promoted DESC, id DESC")
    rows=c.execute(sql+order+' LIMIT ? OFFSET ?',args+[PER_PAGE+1,(page-1)*PER_PAGE]).fetchall(); c.close()
    has_next=len(rows)>PER_PAGE; rows=rows[:PER_PAGE]; listings=[]
    for r in rows: d=dict(r); d['pics']=pics_for(r); d['is_promoted']=is_promoted(r); listings.append(d)
    return render_template_string(HOME,businesses=listings,featured=featured,categories=CATEGORIES,districts=DISTRICTS,district=district,cat=cat,q=q,emoji=EMOJI,sort=sort,page=page,has_next=has_next)

@app.route('/business/<int:bid>')
def business_detail(bid):
    c=db(); c.execute('UPDATE businesses SET views=views+1 WHERE id=?',(bid,)); c.commit(); r=c.execute('SELECT * FROM businesses WHERE id=?',(bid,)).fetchone(); c.close()
    if not r: abort(404)
    b=dict(r); b['pics']=pics_for(r); b['is_promoted']=is_promoted(r)
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>{{b.name}} {% if b.is_promoted %}⭐{% endif %}</h2><div class=small>{{b.category}} • {{b.town}}, {{b.district}} • 👁️ {{b.views}} views • 💬 {{b.wa_clicks}} WhatsApp clicks</div>{% for p in b.pics %}<img src='{{p}}' style='width:100%;max-height:450px;object-fit:contain;margin-top:10px'>{% endfor %}{% if b.video %}<video controls style='width:100%;margin-top:10px' src='/uploads/{{b.video}}'></video>{% endif %}<h2>{{b.price or 'Contact seller'}}</h2><p>{{b.description}}</p><p><b>Products/services:</b> {{b.products}}</p><a class=button href='/order/{{b.id}}'>🛒 Place Order</a><a class='button wa' href='/wa/{{b.id}}'>Contact on WhatsApp</a><a class=button href=/>Back to shops</a></div>{% endblock %}"""
    return render_template_string(t,b=b,q='')
@app.route('/wa/<int:bid>')
def wa_click(bid):
    c=db(); r=c.execute('SELECT whatsapp,name FROM businesses WHERE id=?',(bid,)).fetchone()
    if not r: c.close(); abort(404)
    c.execute('UPDATE businesses SET wa_clicks=wa_clicks+1 WHERE id=?',(bid,)); c.commit(); c.close()
    return redirect('https://wa.me/'+r['whatsapp']+'?text='+quote(f"Hello, I found {r['name']} on Bizworld. I want to order."))

@app.route('/order/<int:bid>',methods=['GET','POST'])
def create_order(bid):
    c=db(); b=c.execute('SELECT * FROM businesses WHERE id=?',(bid,)).fetchone(); c.close()
    if not b: abort(404)
    if request.method=='POST':
        check_csrf(); name=request.form.get('buyer_name','').strip(); phone=request.form.get('buyer_phone','').strip(); msg=request.form.get('message','').strip()
        if len(name)<2 or len(re.sub(r'\D','',phone))<9: flash('Please enter your name and valid phone number.')
        else:
            c=db(); c.execute('INSERT INTO orders (business_id,seller_id,buyer_name,buyer_phone,message) VALUES (?,?,?,?,?)',(bid,b['seller_id'],name,phone,msg)); c.commit(); c.close(); flash('Order sent! The seller will contact you.'); return redirect('/order-success/'+str(bid))
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Order from {{b.name}}</h2><p>{{b.price}} • {{b.town}}, {{b.district}}</p><form method=post><input type=hidden name=csrf value='{{csrf}}'><label>Your name</label><input name=buyer_name required placeholder='Your name'><label>Your phone / WhatsApp</label><input name=buyer_phone required placeholder='0999 123 456'><label>Order details (quantity, size, delivery)</label><textarea name=message placeholder='What would you like?'></textarea><button class=button>Send Order</button></form><a class='button wa' href='/wa/{{b.id}}'>Or order on WhatsApp</a></div>{% endblock %}"""
    return render_template_string(t,b=b,q='')
@app.route('/order-success/<int:bid>')
def order_success(bid):
    c=db(); b=c.execute('SELECT id FROM businesses WHERE id=?',(bid,)).fetchone(); c.close()
    if not b: abort(404)
    return render_template_string(BASE_HTML+"""{% block body %}<div class=panel><h2>✅ Order Sent!</h2><p>Seller will contact you soon. You can also contact them directly.</p><a class='button wa' href='/wa/{{bid}}'>Chat on WhatsApp</a><a class=button href=/>Continue shopping</a></div>{% endblock %}""",bid=bid,q='')
@app.route('/seller/orders')
@seller_required
def seller_orders():
    c=db(); rows=c.execute('SELECT o.*,b.name business_name FROM orders o JOIN businesses b ON b.id=o.business_id WHERE o.seller_id=? ORDER BY o.id DESC',(session['seller_id'],)).fetchall(); c.close()
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>📦 My Orders ({{rows|length}})</h2><a class=button href=/seller/dashboard>Dashboard</a></div>{% for o in rows %}<div class='panel order'><h3>{{o.business_name}} — Order #{{o.id}}</h3><p><b>Buyer:</b> {{o.buyer_name}} • {{o.buyer_phone}}</p><p><b>Message:</b> {{o.message or 'No message'}}</p><p><b>Status:</b> {{o.status}} • {{o.created_at}}</p><a class='button wa' target=_blank href='https://wa.me/{{phone(o.buyer_phone)}}?text={{('Hello '+o.buyer_name+', this is about your Bizworld order')|urlencode}}'>Reply on WhatsApp</a><form method=post action='/seller/order/{{o.id}}/status'><input type=hidden name=csrf value='{{csrf}}'><select name=status><option value=pending {% if o.status=='pending' %}selected{% endif %}>Pending</option><option value=confirmed {% if o.status=='confirmed' %}selected{% endif %}>Confirmed</option><option value=done {% if o.status=='done' %}selected{% endif %}>Done</option><option value=cancelled {% if o.status=='cancelled' %}selected{% endif %}>Cancelled</option></select><button class=button>Update status</button></form></div>{% endfor %}{% if not rows %}<div class=panel>No orders yet. Share your listing!</div>{% endif %}{% endblock %}"""
    return render_template_string(t,rows=rows,q='',phone=to_whatsapp)
@app.route('/seller/order/<int:oid>/status',methods=['POST'])
@seller_required
def order_status(oid):
    check_csrf(); status=request.form.get('status')
    if status not in ('pending','confirmed','done','cancelled'): abort(400)
    c=db(); c.execute('UPDATE orders SET status=? WHERE id=? AND seller_id=?',(status,oid,session['seller_id'])); c.commit(); c.close(); flash('Order updated.'); return redirect(url_for('seller_orders'))

@app.route('/add',methods=['GET','POST'])
def add():
    if request.method=='POST':
        check_csrf(); photos=[]
        for f in request.files.getlist('photos')[:5]:
            name=save_upload(f,ALLOWED_IMAGES)
            if name: photos.append(name)
        video=save_upload(request.files.get('video'),ALLOWED_VIDEOS); phone=request.form.get('phone','').strip()
        required=['name','category','district','town','phone','price','description']
        if any(not request.form.get(x,'').strip() for x in required): flash('Please complete all required fields.')
        elif request.form['category'] not in CATEGORIES or request.form['district'] not in DISTRICTS: flash('Invalid category or district.')
        else:
            c=db(); c.execute('INSERT INTO businesses (seller_id,name,category,district,town,phone,whatsapp,description,products,photo,video,photos,price) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(session.get('seller_id'),request.form['name'].strip(),request.form['category'],request.form['district'],request.form['town'].strip(),phone,to_whatsapp(phone),request.form['description'].strip(),request.form.get('products','').strip(),photos[0] if photos else '',video,json.dumps(photos),money(request.form.get('price')))); c.commit(); c.close(); flash('Listing created!'); return redirect('/')
    fields=[('name','Business or product name','text',True),('category','Category','select_category',True),('district','District','select_district',True),('town','Town','text',True),('phone','Phone / WhatsApp','tel',True),('price','Price (MK)','text',True),('description','Description','textarea',True),('products','Products or services','text',False)]
    return render_template_string(FORM,heading='List your business',fields=fields,button='Publish listing',uploads=True,categories=CATEGORIES,districts=DISTRICTS,q='')
@app.route('/seller/register',methods=['GET','POST'])
def seller_register():
    if request.method=='POST':
        check_csrf(); u=request.form.get('username','').strip(); p=request.form.get('password',''); ph=request.form.get('phone','').strip()
        if len(u)<3 or len(p)<10 or not ph: flash('Username must be 3+, phone required, password must be 10+ characters.')
        else:
            c=db()
            try: c.execute('INSERT INTO sellers (username,password_hash,phone) VALUES (?,?,?)',(u,generate_password_hash(p),ph)); c.commit(); flash('Account created. Sign in.'); return redirect(url_for('seller_login'))
            except sqlite3.IntegrityError: flash('Username already taken.')
            finally: c.close()
    fields=[('username','Username','text',True),('phone','Phone number','tel',True),('password','Password (10+ characters)','password',True)]
    return render_template_string(FORM,heading='Seller registration',fields=fields,button='Create account',uploads=False,categories=[],districts=[],q='')
@app.route('/seller/login',methods=['GET','POST'])
def seller_login():
    if request.method=='POST':
        check_csrf(); u=request.form.get('username','').strip(); p=request.form.get('password',''); c=db(); r=c.execute('SELECT * FROM sellers WHERE username=?',(u,)).fetchone(); c.close()
        if r and check_password_hash(r['password_hash'],p): session.clear(); session['seller_id']=r['id']; session['seller_name']=r['username']; session['csrf']=uuid.uuid4().hex; flash('Welcome back!'); return redirect(url_for('seller_dashboard'))
        flash('Incorrect username or password.')
    fields=[('username','Username','text',True),('password','Password','password',True)]
    return render_template_string(FORM,heading='Seller login',fields=fields,button='Sign in',uploads=False,categories=[],districts=[],q='')+"<div class=panel><a href=/seller/register>Create seller account</a></div>"
@app.route('/seller/dashboard')
@seller_required
def seller_dashboard():
    c=db(); rows=c.execute('SELECT * FROM businesses WHERE seller_id=? ORDER BY id DESC',(session['seller_id'],)).fetchall(); pending=c.execute("SELECT COUNT(*) n FROM orders WHERE seller_id=? AND status='pending'",(session['seller_id'],)).fetchone()['n']; c.close()
    total=sum((r['views'] or 0) for r in rows); wa=sum((r['wa_clicks'] or 0) for r in rows)
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Seller dashboard</h2><p>{{name}} • {{rows|length}} listings • 👁️ {{total}} views • 💬 {{wa}} WhatsApp clicks • 📦 {{pending}} pending orders</p><a class=button href=/seller/orders>📦 View orders ({{pending}})</a><a class=button href=/add>Add a listing</a><a class=button href=/seller/logout>Logout</a></div><div class=grid>{% for b in rows %}<div class=card><img class=photo src='{{pics(b)[0]}}'><div class=cardbody><div class=title>{{b.name}} {% if b.promoted %}⭐{% endif %}</div><div>{{b.price}} • 👁️ {{b.views}} • 💬 {{b.wa_clicks}}</div><a class=button href='/seller/edit/{{b.id}}'>Edit</a><a class=button href='/promotion/{{b.id}}'>🚀 Promote</a><form method=post action='/seller/delete/{{b.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button>Delete listing</button></form></div></div>{% endfor %}</div>{% endblock %}"""
    return render_template_string(t,rows=rows,name=session.get('seller_name'),pics=pics_for,total=total,wa=wa,pending=pending,q='')
@app.route('/seller/edit/<int:bid>',methods=['GET','POST'])
@seller_required
def seller_edit(bid):
    c=db(); r=c.execute('SELECT * FROM businesses WHERE id=? AND seller_id=?',(bid,session['seller_id'])).fetchone(); c.close()
    if not r: abort(404)
    if request.method=='POST':
        check_csrf(); old=json.loads(r['photos'] or '[]'); new=[]
        for f in request.files.getlist('photos')[:5]:
            x=save_upload(f,ALLOWED_IMAGES)
            if x: new.append(x)
        nv=save_upload(request.files.get('video'),ALLOWED_VIDEOS); c=db()
        if new:
            for p in old: remove_upload(p)
            c.execute('UPDATE businesses SET photos=?,photo=? WHERE id=?',(json.dumps(new),new[0],bid))
        if nv: remove_upload(r['video']); c.execute('UPDATE businesses SET video=? WHERE id=?',(nv,bid))
        phone=request.form['phone'].strip()
        c.execute('UPDATE businesses SET name=?,category=?,district=?,town=?,phone=?,whatsapp=?,description=?,products=?,price=? WHERE id=? AND seller_id=?',(request.form['name'].strip(),request.form['category'],request.form['district'],request.form['town'].strip(),phone,to_whatsapp(phone),request.form['description'].strip(),request.form.get('products','').strip(),money(request.form.get('price')),bid,session['seller_id'])); c.commit(); c.close(); flash('Listing updated.'); return redirect(url_for('seller_dashboard'))
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Edit listing</h2><p class=muted>Leave photo/video fields empty to keep existing files.</p><form method=post enctype=multipart/form-data><input type=hidden name=csrf value='{{csrf}}'><label>Name</label><input name=name value='{{b.name}}' required><label>Category</label><select name=category>{% for x in categories %}<option {% if x==b.category %}selected{% endif %}>{{x}}</option>{% endfor %}</select><label>District</label><select name=district>{% for x in districts %}<option {% if x==b.district %}selected{% endif %}>{{x}}</option>{% endfor %}</select><label>Town</label><input name=town value='{{b.town}}' required><label>Phone</label><input name=phone value='{{b.phone}}' required><label>Price</label><input name=price value='{{b.price}}'><label>Description</label><textarea name=description required>{{b.description}}</textarea><label>Products/services</label><input name=products value='{{b.products}}'><label>Replace photos (optional)</label><input type=file name=photos multiple accept='.png,.jpg,.jpeg,.webp'><label>Replace video (optional)</label><input type=file name=video accept='.mp4,.webm,.mov'><button class=button>Save changes</button></form></div>{% endblock %}"""
    return render_template_string(t,b=dict(r),categories=CATEGORIES,districts=DISTRICTS,q='')
@app.route('/seller/delete/<int:bid>',methods=['POST'])
@seller_required
def seller_delete(bid):
    check_csrf(); c=db(); r=c.execute('SELECT * FROM businesses WHERE id=? AND seller_id=?',(bid,session['seller_id'])).fetchone()
    if r:
        try:
            for p in json.loads(r['photos'] or '[]'): remove_upload(p)
        except Exception: pass
        remove_upload(r['video']); remove_upload(r['photo']); c.execute('DELETE FROM businesses WHERE id=?',(bid,)); c.commit(); flash('Listing removed.')
    c.close(); return redirect(url_for('seller_dashboard'))
@app.route('/seller/logout')
def seller_logout(): session.clear(); return redirect('/')

@app.route('/promotion/<int:bid>',methods=['GET','POST'])
@seller_required
def promotion_request(bid):
    c=db(); b=c.execute('SELECT * FROM businesses WHERE id=? AND seller_id=?',(bid,session['seller_id'])).fetchone(); c.close()
    if not b: abort(404)
    if request.method=='POST':
        check_csrf(); package=request.form.get('package','')
        if package not in PACKAGES: abort(400)
        c=db(); c.execute('INSERT INTO promotion_requests (business_id,seller_id,package) VALUES (?,?,?)',(bid,session['seller_id'],package)); c.commit(); c.close(); price=PACKAGES[package][0]; msg=f'Hello Bizworld Admin, I request promotion for {b["name"]} (#{bid}). Package: {package} - {price}.'; flash('Request saved. Send it to the admin on WhatsApp.')
        return render_template_string(BASE_HTML+"""{% block body %}<div class=panel><h2>Promotion request saved</h2><a class='button wa' target=_blank href='https://wa.me/{{admin}}?text={{msg|urlencode}}'>Send to admin on WhatsApp</a><a class=button href=/seller/dashboard>Back</a></div>{% endblock %}""",admin=ADMIN_WHATSAPP,msg=msg,q='')
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Promote {{b.name}}</h2><form method=post><input type=hidden name=csrf value='{{csrf}}'>{% for package,info in packages.items() %}<label><input style='width:auto' type=radio name=package value='{{package}}' required> {{package}} — {{info[0]}}</label><br>{% endfor %}<button class=button>Request promotion</button></form></div>{% endblock %}"""
    return render_template_string(t,b=b,packages=PACKAGES,q='')
@app.route('/admin/promotion-requests')
@admin_required
def admin_promotion_requests():
    c=db(); rows=c.execute('SELECT pr.*,b.name business_name,s.username seller_name,s.phone seller_phone FROM promotion_requests pr JOIN businesses b ON b.id=pr.business_id JOIN sellers s ON s.id=pr.seller_id ORDER BY pr.id DESC').fetchall(); c.close()
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Promotion requests</h2><a class=button href=/admin>Admin dashboard</a></div>{% for r in rows %}<div class=panel><h3>{{r.business_name}}</h3><p>Seller: {{r.seller_name}} • {{r.seller_phone}}</p><p>Package: {{r.package}} • {{r.status}}</p><form method=post action='/admin/promotion-request/{{r.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button name=status value=approved>Approve</button><button class=button name=status value=rejected>Reject</button></form></div>{% endfor %}{% if not rows %}<div class=panel>No requests.</div>{% endif %}{% endblock %}"""
    return render_template_string(t,rows=rows,q='')
@app.route('/admin/promotion-request/<int:rid>',methods=['POST'])
@admin_required
def admin_update_promotion_request(rid):
    check_csrf(); status=request.form.get('status')
    if status not in ('approved','rejected'): abort(400)
    c=db(); r=c.execute('SELECT business_id,package,status FROM promotion_requests WHERE id=?',(rid,)).fetchone()
    if r and r['status']=='pending':
        c.execute('UPDATE promotion_requests SET status=? WHERE id=?',(status,rid))
        if status=='approved': days=PACKAGES.get(r['package'],('MK 0',7))[1]; until=(datetime.utcnow()+timedelta(days=days)).isoformat(); c.execute('UPDATE businesses SET promoted=1,promoted_until=? WHERE id=?',(until,r['business_id']))
        c.commit()
    c.close(); flash('Updated.'); return redirect(url_for('admin_promotion_requests'))
@app.route('/admin/login',methods=['GET','POST'])
def admin_login():
    if request.method=='POST':
        check_csrf(); p=request.form.get('password',''); c=db(); r=c.execute('SELECT password_hash FROM admins WHERE id=1').fetchone(); c.close()
        if r and check_password_hash(r[0],p): session.clear(); session['admin']=True; session['csrf']=uuid.uuid4().hex; return redirect(url_for('admin_dashboard'))
        flash('Incorrect admin password. If not set, configure BIZWORLD_ADMIN_PASSWORD before startup.')
    fields=[('password','Admin password','password',True)]
    return render_template_string(FORM,heading='Admin sign in',fields=fields,button='Sign in',uploads=False,categories=[],districts=[],q='')
@app.route('/admin/setup',methods=['GET','POST'])
def admin_setup():
    c=db(); exists=c.execute('SELECT 1 FROM admins WHERE id=1').fetchone(); c.close()
    if exists: return 'Admin already configured.',403
    if request.method=='POST':
        check_csrf(); pw=request.form.get('password','')
        if len(pw)<14: flash('Use a password of 14+ characters.')
        else: c=db(); c.execute('INSERT INTO admins (id,password_hash) VALUES (1,?)',(generate_password_hash(pw),)); c.commit(); c.close(); flash('Admin configured.'); return redirect(url_for('admin_login'))
    fields=[('password','Create admin password (14+ characters)','password',True)]
    return render_template_string(FORM,heading='One-time admin setup',fields=fields,button='Set admin password',uploads=False,categories=[],districts=[],q='')
@app.route('/admin')
@admin_required
def admin_dashboard():
    c=db(); rows=c.execute('SELECT * FROM businesses ORDER BY promoted DESC,id DESC').fetchall(); orders=c.execute('SELECT COUNT(*) n FROM orders').fetchone()['n']; sellers=c.execute('SELECT COUNT(*) n FROM sellers').fetchone()['n']; c.close()
    t=BASE_HTML+"""{% block body %}<div class=panel><h2>Admin panel</h2><p>{{rows|length}} listings • {{sellers}} sellers • {{orders}} orders</p><a class=button href=/admin/promotion-requests>Promotion requests</a><a class=button href=/admin/logout>Logout</a></div><div class=grid>{% for b in rows %}<div class=card><img class=photo src='{{pics(b)[0]}}'><div class=cardbody><div class=title>{{b.name}}</div><div>{{b.district}} • {{b.category}} • 👁️ {{b.views}} • 💬 {{b.wa_clicks}}</div><div class=small>{% if b.promoted %}⭐ Featured{% else %}Standard{% endif %}</div><form method=post action='/admin/promote/{{b.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button>{% if b.promoted %}Unfeature{% else %}Feature for 7 days{% endif %}</button></form><form method=post action='/admin/delete/{{b.id}}'><input type=hidden name=csrf value='{{csrf}}'><button class=button>Delete listing</button></form></div></div>{% endfor %}</div>{% endblock %}"""
    return render_template_string(t,rows=rows,pics=pics_for,sellers=sellers,orders=orders,q='')
@app.route('/admin/promote/<int:bid>',methods=['POST'])
@admin_required
def admin_promote(bid):
    check_csrf(); c=db(); r=c.execute('SELECT promoted FROM businesses WHERE id=?',(bid,)).fetchone()
    if r:
        if r[0]: c.execute("UPDATE businesses SET promoted=0,promoted_until='' WHERE id=?",(bid,))
        else: c.execute('UPDATE businesses SET promoted=1,promoted_until=? WHERE id=?',((datetime.utcnow()+timedelta(days=7)).isoformat(),bid))
    c.commit(); c.close(); return redirect(url_for('admin_dashboard'))
@app.route('/admin/delete/<int:bid>',methods=['POST'])
@admin_required
def admin_delete(bid):
    check_csrf(); c=db(); r=c.execute('SELECT * FROM businesses WHERE id=?',(bid,)).fetchone()
    if r:
        try:
            for p in json.loads(r['photos'] or '[]'): remove_upload(p)
        except Exception: pass
        remove_upload(r['video']); remove_upload(r['photo']); c.execute('DELETE FROM businesses WHERE id=?',(bid,)); c.commit()
    c.close(); flash('Listing deleted.'); return redirect(url_for('admin_dashboard'))
@app.route('/admin/logout')
def admin_logout(): session.clear(); return redirect('/')
@app.route('/uploads/<name>')
def uploads(name):
    if '/' in name or '\\' in name or '..' in name: abort(404)
    return send_from_directory(UPLOAD_DIR,name)
@app.errorhandler(413)
def too_large(e): return 'Upload too large (20 MB maximum).',413
@app.errorhandler(404)
def not_found(e): return render_template_string(BASE_HTML+"""{% block body %}<div class=panel><h2>Page not found</h2><a class=button href=/>Back home</a></div>{% endblock %}""",q=''),404

if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.environ.get('PORT',5000)),debug=False)
