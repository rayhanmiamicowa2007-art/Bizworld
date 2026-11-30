"""Bizworld Malawi - seller marketplace.

Run locally:
  pip install -r requirements.txt
  export BIZWORLD_SECRET_KEY='replace-with-a-long-random-secret'
  export BIZWORLD_ADMIN_PASSWORD='replace-with-a-strong-admin-password'
  python bizworld_final.py

Render: use the included Procfile. Free Render web services sleep after inactivity;
application code cannot disable that platform policy. A paid always-on instance avoids it.
"""
import os, sqlite3, uuid
from pathlib import Path
from functools import wraps
from datetime import datetime
from flask import Flask, request, redirect, url_for, render_template_string, session, flash, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('BIZWORLD_DATA_DIR', BASE / 'data'))
UPLOADS = DATA / 'uploads'
DATA.mkdir(parents=True, exist_ok=True)
UPLOADS.mkdir(parents=True, exist_ok=True)
DB = DATA / 'bizworld.sqlite3'
app = Flask(__name__)
app.secret_key = os.environ.get('BIZWORLD_SECRET_KEY') or 'dev-only-change-this-secret-before-deployment'
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.environ.get('HTTPS_ONLY','').lower() in ('1','true','yes'), PERMANENT_SESSION_LIFETIME=__import__('datetime').timedelta(days=30), MAX_CONTENT_LENGTH=5*1024*1024)
ADMIN_USER='admin'
ADMIN_PASSWORD=os.environ.get('BIZWORLD_ADMIN_PASSWORD','')
ADMIN_WHATSAPP=os.environ.get('BIZWORLD_ADMIN_WHATSAPP','')
ALLOWED={'png','jpg','jpeg','webp','gif'}

def db():
    con=sqlite3.connect(DB); con.row_factory=sqlite3.Row; return con

def init_db():
    with db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS businesses(id INTEGER PRIMARY KEY, user_id INTEGER UNIQUE NOT NULL, name TEXT NOT NULL, description TEXT DEFAULT '', whatsapp TEXT DEFAULT '', location TEXT DEFAULT '', created_at TEXT NOT NULL, FOREIGN KEY(user_id) REFERENCES users(id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, business_id INTEGER NOT NULL, title TEXT NOT NULL, description TEXT DEFAULT '', price TEXT DEFAULT '', image TEXT DEFAULT '', created_at TEXT NOT NULL, FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(business_id) REFERENCES businesses(id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS clicks(id INTEGER PRIMARY KEY, post_id INTEGER, created_at TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS promotions(id INTEGER PRIMARY KEY, user_id INTEGER, title TEXT, details TEXT, expiry TEXT, created_at TEXT NOT NULL)''')
init_db()

def now(): return datetime.now().strftime('%Y-%m-%d %H:%M')
def current_user():
    if session.get('admin'): return {'id':-1,'username':'admin','admin':True}
    if session.get('user_id'):
        with db() as c: return c.execute('SELECT id,username FROM users WHERE id=?',(session['user_id'],)).fetchone()
    return None

def login_required(f):
    @wraps(f)
    def inner(*a,**kw):
        if not current_user(): flash('Please log in first.'); return redirect(url_for('login'))
        return f(*a,**kw)
    return inner

def seller_required(f):
    @wraps(f)
    def inner(*a,**kw):
        u=current_user()
        if not u or u.get('admin') if isinstance(u,dict) else False: pass
        if not u or session.get('admin'): flash('Please log in as a seller.'); return redirect(url_for('login'))
        return f(*a,**kw)
    return inner

def allowed_image(name): return '.' in name and name.rsplit('.',1)[1].lower() in ALLOWED

def image_upload(field='image'):
    f=request.files.get(field)
    if not f or not f.filename: return ''
    if not allowed_image(f.filename): return None
    ext=f.filename.rsplit('.',1)[1].lower(); name=f'{uuid.uuid4().hex}.{ext}'
    f.save(UPLOADS/name); return name

STYLE='''<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f9;color:#182230;font:16px/1.5 Arial,sans-serif}header{background:#102b46;color:#fff;padding:14px 18px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}header a{color:white;text-decoration:none}.brand{font-size:21px;font-weight:800}.nav{display:flex;gap:12px;flex-wrap:wrap}.wrap{max-width:1100px;margin:22px auto;padding:0 14px}.card{background:white;border-radius:14px;padding:18px;margin:12px 0;box-shadow:0 3px 12px #0000000a}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}.product img{width:100%;height:210px;object-fit:cover;border-radius:10px;background:#e8edf2}.btn,button{background:#1769aa;color:white;padding:10px 14px;border:0;border-radius:9px;display:inline-block;text-decoration:none;font-size:15px;cursor:pointer}.secondary{background:#52677b}.danger{background:#b72c38}input,textarea{width:100%;padding:11px;border:1px solid #ccd4dc;border-radius:9px;margin:5px 0 12px;font:inherit}label{font-weight:600}h1,h2,h3{line-height:1.25}h1{font-size:27px}h2{font-size:22px}.muted{color:#627080}.price{font-weight:bold;color:#12623a;font-size:18px}.row{display:flex;gap:10px;flex-wrap:wrap}.row>*{flex:1}.notice{padding:12px;background:#fff1c8;border-radius:10px}.post{white-space:pre-wrap}.small{font-size:14px}footer{text-align:center;color:#667;padding:20px}@media(max-width:480px){body{font-size:15px}.wrap{margin:12px auto}header{padding:12px}.brand{font-size:19px}}
</style>'''
BASE_HTML='''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#102b46"><title>{{title}} - Bizworld Malawi</title>'''+STYLE+'''</head><body><header><a class="brand" href="{{url_for('home')}}">🌍 Bizworld Malawi</a><nav class="nav"><a href="{{url_for('home')}}">Home</a>{% if user %}<a href="{{url_for('dashboard')}}">Dashboard</a>{% endif %}{% if user %}<a href="{{url_for('logout')}}">Logout</a>{% else %}<a href="{{url_for('login')}}">Login</a><a href="{{url_for('register')}}">Register</a>{% endif %}<button id="installBtn" style="display:none">Install App</button></nav></header><main class="wrap">{% for m in get_flashed_messages() %}<div class="notice">{{m}}</div>{% endfor %}{{body|safe}}</main><footer>Bizworld Malawi · Buy and sell locally</footer><script>let installPrompt;const ib=document.getElementById('installBtn');window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();installPrompt=e;ib.style.display='inline-block'});ib?.addEventListener('click',async()=>{if(installPrompt){installPrompt.prompt();installPrompt=null;ib.style.display='none'}});if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js').catch(()=>{})}</script></body></html>'''

def page(title,body): return render_template_string(BASE_HTML,title=title,body=body,user=current_user())

@app.route('/')
def home():
    with db() as c:
        posts=c.execute('SELECT p.*,b.name business_name,b.whatsapp,b.location,u.username FROM posts p JOIN businesses b ON b.id=p.business_id JOIN users u ON u.id=p.user_id ORDER BY p.id DESC').fetchall()
        businesses=c.execute('SELECT b.*,u.username FROM businesses b JOIN users u ON u.id=b.user_id ORDER BY b.id DESC').fetchall()
    html='<h1>Discover businesses and new stock</h1><p class="muted">Shop from local sellers in Malawi. New posts appear first.</p><h2>Latest products</h2><div class="grid">'
    for p in posts:
        pic=f'<img src="/uploads/{p["image"]}" alt="product">' if p['image'] else '<div style="height:210px;background:#edf1f5;border-radius:10px;display:grid;place-items:center">No image</div>'
        wa=''.join(ch for ch in (p['whatsapp'] or '') if ch.isdigit() or ch=='+')
        contact=f'https://wa.me/{wa.replace("+","")}?text='+__import__('urllib.parse').parse.quote('Hello, I am interested in '+p['title']) if wa else '#'
        html+=f'''<article class="card product">{pic}<h3>{p['title']}</h3><p>{p['description'] or ''}</p><p class="price">{p['price'] or 'Price not listed'}</p><p class="small">Seller: <a href="/business/{p['business_id']}">{p['business_name']}</a></p><p class="muted small">{p['location'] or ''} · {p['created_at']}</p><a class="btn" href="{contact}" target="_blank" rel="noopener">WhatsApp Seller</a></article>'''
    html+='</div><h2>Businesses</h2><div class="grid">'
    for b in businesses: html+=f'<div class="card"><h3><a href="/business/{b["id"]}">{b["name"]}</a></h3><p>{b["description"] or ""}</p><p class="muted">{b["location"] or ""}</p></div>'
    html+='</div>'
    if not posts: html+='<div class="card">No products yet. Register and add the first product.</div>'
    return page('Home',html)

@app.route('/register',methods=['GET','POST'])
def register():
    if request.method=='POST':
        username=request.form.get('username','').strip(); password=request.form.get('password',''); name=request.form.get('business','').strip(); wa=request.form.get('whatsapp','').strip(); loc=request.form.get('location','').strip(); desc=request.form.get('description','').strip()
        if len(username)<3 or len(password)<8 or not name: flash('Username must be 3+ characters, password 8+ characters, and business name required.')
        else:
            try:
                with db() as c:
                    cur=c.execute('INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)',(username,generate_password_hash(password),now())); uid=cur.lastrowid
                    c.execute('INSERT INTO businesses(user_id,name,description,whatsapp,location,created_at) VALUES(?,?,?,?,?,?)',(uid,name,desc,wa,loc,now()))
                session.clear();session['user_id']=uid;session.permanent=True;flash('Account created. Welcome!');return redirect(url_for('dashboard'))
            except sqlite3.IntegrityError: flash('That username is already taken.')
    body='''<div class="card"><h1>Create seller account</h1><form method="post"><label>Username</label><input name="username" required minlength="3"><label>Password (at least 8 characters)</label><input type="password" name="password" required minlength="8"><label>Business name</label><input name="business" required><label>WhatsApp number (with country code, e.g. 265...)</label><input name="whatsapp"><label>Location</label><input name="location"><label>Business description</label><textarea name="description"></textarea><button>Create Account</button></form></div>'''
    return page('Register',body)

@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        username=request.form.get('username','').strip();password=request.form.get('password','')
        if username==ADMIN_USER and ADMIN_PASSWORD and check_password_hash(generate_password_hash(ADMIN_PASSWORD),password):
            session.clear();session['admin']=True;session.permanent=True;return redirect(url_for('admin'))
        with db() as c: u=c.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
        if u and check_password_hash(u['password_hash'],password): session.clear();session['user_id']=u['id'];session.permanent=True;return redirect(url_for('dashboard'))
        flash('Incorrect username or password.')
    body='''<div class="card"><h1>Login</h1><form method="post"><label>Username</label><input name="username" required><label>Password</label><input type="password" name="password" required><button>Login</button></form><p class="muted">Your session can remain active for up to 30 days.</p></div>'''
    return page('Login',body)

@app.route('/logout')
def logout(): session.clear();flash('You have logged out.');return redirect(url_for('home'))

@app.route('/dashboard')
@login_required
def dashboard():
    u=current_user()
    if session.get('admin'): return redirect(url_for('admin'))
    with db() as c:
        b=c.execute('SELECT * FROM businesses WHERE user_id=?',(u['id'],)).fetchone(); posts=c.execute('SELECT * FROM posts WHERE user_id=? ORDER BY id DESC',(u['id'],)).fetchall()
    html=f'''<h1>Seller Dashboard</h1><div class="card"><h2>{b['name']}</h2><p>{b['description'] or ''}</p><p>{b['location'] or ''}</p><a class="btn" href="/business/{b['id']}">View my public page</a></div><div class="row"><a class="btn" href="/business-edit">Edit Business</a><a class="btn" href="/add-post">Post Product / New Stock</a></div><h2>My posts</h2><div class="grid">'''
    for p in posts:
        pic=f'<img src="/uploads/{p["image"]}" alt="">' if p['image'] else ''
        html+=f'<div class="card product">{pic}<h3>{p["title"]}</h3><p>{p["description"]}</p><p class="price">{p["price"]}</p><a class="btn danger" href="/delete-post/{p["id"]}" onclick="return confirm(\'Delete this post?\')">Delete post</a></div>'
    html+='</div>'
    return page('Dashboard',html)

@app.route('/business-edit',methods=['GET','POST'])
@seller_required
def business_edit():
    u=current_user()
    with db() as c: b=c.execute('SELECT * FROM businesses WHERE user_id=?',(u['id'],)).fetchone()
    if request.method=='POST':
        with db() as c: c.execute('UPDATE businesses SET name=?,description=?,whatsapp=?,location=? WHERE user_id=?',(request.form.get('name','').strip(),request.form.get('description','').strip(),request.form.get('whatsapp','').strip(),request.form.get('location','').strip(),u['id']))
        flash('Business details updated.');return redirect(url_for('dashboard'))
    body=f'''<div class="card"><h1>Edit my business</h1><form method="post"><label>Business name</label><input name="name" value="{b['name']}" required><label>Description</label><textarea name="description">{b['description'] or ''}</textarea><label>WhatsApp</label><input name="whatsapp" value="{b['whatsapp'] or ''}"><label>Location</label><input name="location" value="{b['location'] or ''}"><button>Save</button></form></div>'''
    return page('Edit Business',body)

@app.route('/add-post',methods=['GET','POST'])
@seller_required
def add_post():
    u=current_user()
    with db() as c: b=c.execute('SELECT * FROM businesses WHERE user_id=?',(u['id'],)).fetchone()
    if request.method=='POST':
        title=request.form.get('title','').strip();desc=request.form.get('description','').strip();price=request.form.get('price','').strip();img=image_upload()
        if img is None: flash('Image must be JPG, PNG, WEBP or GIF.');return redirect(url_for('add_post'))
        if not title: flash('Please enter a product title.');return redirect(url_for('add_post'))
        with db() as c: c.execute('INSERT INTO posts(user_id,business_id,title,description,price,image,created_at) VALUES(?,?,?,?,?,?,?)',(u['id'],b['id'],title,desc,price,img,now()))
        flash('Product/new-stock post published! It is now on the homepage.');return redirect(url_for('dashboard'))
    body='''<div class="card"><h1>Post product / new stock</h1><form method="post" enctype="multipart/form-data"><label>Product or new-stock title</label><input name="title" required><label>Description</label><textarea name="description" placeholder="Details, sizes, colours, stock availability..."></textarea><label>Price (MWK or other)</label><input name="price"><label>Product photo (optional, max 5MB)</label><input type="file" name="image" accept="image/*"><button>Publish Post</button></form></div>'''
    return page('Add Stock',body)

@app.route('/delete-post/<int:pid>')
@seller_required
def delete_post(pid):
    u=current_user()
    with db() as c:
        p=c.execute('SELECT * FROM posts WHERE id=? AND user_id=?',(pid,u['id'])).fetchone()
        if p:
            c.execute('DELETE FROM posts WHERE id=?',(pid,))
            if p['image']:
                try:(UPLOADS/p['image']).unlink()
                except OSError: pass
            flash('Post deleted.')
        else: flash('Post not found or you do not own it.')
    return redirect(url_for('dashboard'))

@app.route('/business/<int:bid>')
def business_page(bid):
    with db() as c:
        b=c.execute('SELECT b.*,u.username FROM businesses b JOIN users u ON u.id=b.user_id WHERE b.id=?',(bid,)).fetchone();posts=c.execute('SELECT * FROM posts WHERE business_id=? ORDER BY id DESC',(bid,)).fetchall()
    if not b:return page('Not found','<div class="card">Business not found.</div>'),404
    wa=''.join(ch for ch in (b['whatsapp'] or '') if ch.isdigit())
    contact=f'https://wa.me/{wa}' if wa else '#'
    html=f'<div class="card"><h1>{b["name"]}</h1><p>{b["description"] or ""}</p><p>{b["location"] or ""}</p><a class="btn" target="_blank" rel="noopener" href="{contact}">Contact Business on WhatsApp</a></div><h2>Products and new stock</h2><div class="grid">'
    for p in posts:
        pic=f'<img src="/uploads/{p["image"]}" alt="">' if p['image'] else ''
        html+=f'<div class="card product">{pic}<h3>{p["title"]}</h3><p>{p["description"] or ""}</p><p class="price">{p["price"] or "Price not listed"}</p><p class="muted small">{p["created_at"]}</p></div>'
    html+='</div>'
    return page(b['name'],html)

@app.route('/admin')
@login_required
def admin():
    if not session.get('admin'):return redirect(url_for('dashboard'))
    with db() as c: bs=c.execute('SELECT b.*,u.username FROM businesses b JOIN users u ON u.id=b.user_id ORDER BY b.id DESC').fetchall();ps=c.execute('SELECT p.*,b.name business_name FROM posts p JOIN businesses b ON b.id=p.business_id ORDER BY p.id DESC').fetchall();clicks=c.execute('SELECT COUNT(*) n FROM clicks').fetchone()['n']
    html=f'<h1>Admin dashboard</h1><div class="card"><p>Businesses: {len(bs)} · WhatsApp click tracking: {clicks}</p></div><h2>Businesses</h2>'
    for b in bs: html+=f'<div class="card"><h3>{b["name"]} ({b["username"]})</h3><p>{b["description"] or ""}</p><a class="btn danger" href="/admin-delete-business/{b["id"]}" onclick="return confirm(\'Delete this business and its posts?\')">Delete Business</a></div>'
    html+='<h2>All product posts</h2>'
    for p in ps: html+=f'<div class="card"><strong>{p["title"]}</strong> · {p["business_name"]} <a class="btn danger" href="/admin-delete-post/{p["id"]}">Delete</a></div>'
    return page('Admin',html)

@app.route('/admin-delete-post/<int:pid>')
@login_required
def admin_delete_post(pid):
    if not session.get('admin'):return redirect(url_for('dashboard'))
    with db() as c:
        p=c.execute('SELECT * FROM posts WHERE id=?',(pid,)).fetchone()
        if p:c.execute('DELETE FROM posts WHERE id=?',(pid,));flash('Post removed.')
    return redirect(url_for('admin'))

@app.route('/admin-delete-business/<int:bid>')
@login_required
def admin_delete_business(bid):
    if not session.get('admin'):return redirect(url_for('dashboard'))
    with db() as c:
        b=c.execute('SELECT * FROM businesses WHERE id=?',(bid,)).fetchone()
        if b:
            c.execute('DELETE FROM posts WHERE business_id=?',(bid,));c.execute('DELETE FROM businesses WHERE id=?',(bid,));c.execute('DELETE FROM users WHERE id=?',(b['user_id'],));flash('Business and its posts removed.')
    return redirect(url_for('admin'))

@app.route('/uploads/<path:filename>')
def uploaded(filename):return send_from_directory(UPLOADS,filename)

@app.route('/sw.js')
def sw():
    return '''self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));self.addEventListener('fetch',e=>{});''',200,{'Content-Type':'application/javascript'}

@app.route('/health')
def health():return {'status':'ok','app':'Bizworld Malawi'},200

if __name__=='__main__':
    app.run(host='0.0.0.0',port=int(os.environ.get('PORT',5000)),debug=False)
