"""Participation: dependency-free, private-beta web application."""
import hashlib, hmac, html, os, re, secrets, sqlite3, time
from contextlib import closing, contextmanager
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

DB = os.environ.get("PARTICIPATION_DB", "participation.sqlite3")
PORT = int(os.environ.get("PORT", "18826"))
KINDS = {"discover":"Discover","learn":"Learn","create":"Create","community":"Community","earn":"Earn","build":"Build"}
POINTS = {"discover":5,"learn":10,"create":15,"community":5,"build":10}
SEEDS = [
("discover","Explore Hugging Face Spaces","Try community-built AI applications.","https://huggingface.co/spaces"),
("learn","Hugging Face Learn","Free learning resources for AI and machine learning.","https://huggingface.co/learn"),
("learn","Runway Academy","Explore creative AI workflows.","https://academy.runwayml.com/"),
("create","itch.io","Publish and explore independent games and experiments.","https://itch.io/"),
("earn","Kaggle competitions","External competition directory. Check eligibility, deadlines and actual prizes at source.","https://www.kaggle.com/competitions"),
("earn","Devpost hackathons","External challenge directory. Not every event offers payment.","https://devpost.com/hackathons"),
("earn","Gumroad","External storefront for digital products. Sales are not guaranteed.","https://gumroad.com/"),
("earn","Contra","External freelance marketplace. No verified jobs or income promised by Participation.","https://contra.com/"),
("build","Build Participation","Suggest a feature, report a bug or contribute code and documentation.","https://github.com/rrglab/participation"),
]
def esc(s): return html.escape(str(s), quote=True)
def valid_url(s):
    try:
        u=urlsplit(s)
        return u.scheme in ("https","http") and bool(u.hostname) and not u.username and not u.password and not any(c.isspace() or ord(c)<32 for c in s)
    except ValueError: return False
@contextmanager
def db():
    with closing(sqlite3.connect(DB, timeout=10)) as c:
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        with c: yield c
def init():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, salt TEXT NOT NULL, password TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id), expiry INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, uid INTEGER REFERENCES users(id), kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (unixepoch()));
        CREATE TABLE IF NOT EXISTS events(uid INTEGER REFERENCES users(id), entry INTEGER REFERENCES entries(id), action TEXT, kind TEXT, points INTEGER, PRIMARY KEY(uid,entry,action));
        CREATE TABLE IF NOT EXISTS comments(id INTEGER PRIMARY KEY, uid INTEGER REFERENCES users(id), entry INTEGER REFERENCES entries(id), body TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (unixepoch()));
        CREATE TABLE IF NOT EXISTS bookmarks(uid INTEGER REFERENCES users(id), entry INTEGER REFERENCES entries(id), PRIMARY KEY(uid,entry));
        CREATE TABLE IF NOT EXISTS challenges(id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL, category TEXT NOT NULL, evidence_prompt TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (unixepoch()));
        CREATE TABLE IF NOT EXISTS attempts(id INTEGER PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id), challenge INTEGER NOT NULL REFERENCES challenges(id), baseline TEXT NOT NULL, result TEXT NOT NULL, evidence TEXT NOT NULL, reflection TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (unixepoch()));
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY);
        """)
        if not c.execute("SELECT 1 FROM settings WHERE key='seed-v1'").fetchone():
            c.executemany("INSERT INTO entries(uid,kind,title,body,url) VALUES(NULL,?,?,?,?)",SEEDS)
            c.execute("INSERT INTO settings VALUES('seed-v1')")
        if not c.execute("SELECT 1 FROM settings WHERE key='challenge-v1'").fetchone():
            c.executemany("INSERT INTO challenges(title,description,category,evidence_prompt) VALUES(?,?,?,?)",[
                ("Build your first AI creation","Create a small original work with any tool and explain what you changed.","create","Link to your creation or describe an independently reproducible artifact."),
                ("Compare two AI answers","Test the same question with two methods, record a baseline and explain differences.","learn","Provide inputs, outputs and evaluation criteria."),
                ("Improve Participation","Find a real usability issue, propose a solution and provide a reproducible example.","build","Link an issue or provide reproducible steps."),
                ("Teach one discovery","Explain something you discovered so another participant can repeat it.","community","Provide a reproducible explanation and a learning check.")
            ])
            c.execute("INSERT INTO settings VALUES('challenge-v1')")
def digest(p,s): return hashlib.scrypt(p.encode(),salt=bytes.fromhex(s),n=16384,r=8,p=1).hex()
def xp(c,uid,e,action,k,n):
    c.execute("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?)",(uid,e,action,k,n))
def form(action,content,button):
    return f'<form method="post" action="{action}">{content}<button>{esc(button)}</button></form>'
def page(title,content,user=None):
    links='<a href="/challenges">Challenges</a>'+ "".join(f'<a href="/?kind={k}">{v}</a>' for k,v in KINDS.items())
    auth=('<a href="/profile">My progress</a>'+form("/logout","","Sign out")) if user else '<a href="/login">Sign in</a><a class="primary" href="/register">Join free</a>'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(title)} · Participation</title><link rel="stylesheet" href="/style.css"></head><body><header><a class="brand" href="/">participation<span>.</span></a><nav>{links}</nav><div class="auth">{auth}</div></header><main>{content}</main><footer>Open source · Free participation · No promised earnings · <a href="https://github.com/rrglab/participation">Build with us</a></footer></body></html>"""
def entry_card(e,user):
    author=esc(e["name"] or "Curated resource")
    kind=e["kind"]
    label={"discover":"Mark explored","learn":"Mark practised","create":"Save inspiration","community":"Save contribution","build":"Mark explored","earn":"Save opportunity"}[kind]
    link=f'<a class="out" href="{esc(e["url"])}" rel="nofollow noopener noreferrer">Open source link ↗</a>' if e["url"] else ""
    done=form("/complete",f'<input type="hidden" name="id" value="{e["id"]}">',label) if user else ""
    note='<p class="notice">External or member-posted opportunity. Funding, eligibility and payout are not verified here.</p>' if kind=="earn" else ""
    return f'<article><div class="tag">{KINDS[kind]} · {author}</div><h3><a href="/entry?id={e["id"]}">{esc(e["title"])}</a></h3><p>{esc(e["body"])}</p>{note}<div class="actions">{link}{done}</div></article>'
class Handler(BaseHTTPRequestHandler):
    server_version="Participation"
    def send(self,status,body="",headers=None,ctype="text/html; charset=utf-8"):
        b=body.encode()
        self.send_response(status)
        self.send_header("Content-Type",ctype)
        self.send_header("Content-Length",str(len(b)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers()
        self.wfile.write(b)
    def redirect(self,path="/",cookie=None):
        h={"Location":path}
        if cookie: h["Set-Cookie"]=cookie
        self.send(303,headers=h)
    def user(self,c):
        try:
            j=cookies.SimpleCookie(self.headers.get("Cookie","")); t=j["session"].value
            return c.execute("SELECT users.* FROM users JOIN sessions ON users.id=sessions.uid WHERE token=? AND expiry>?",(t,int(time.time()))).fetchone()
        except (KeyError,cookies.CookieError): return None
    def error_page(self,msg,status=400):
        self.send(status,page("Notice",f'<h1>{esc(msg)}</h1><a href="/">Return home</a>'))
    def do_GET(self):
        p=urlsplit(self.path); q=parse_qs(p.query)
        if p.path=="/health": return self.send(200,"ok",ctype="text/plain")
        if p.path=="/style.css":
            with open(os.path.join(os.path.dirname(__file__),"style.css")) as f: return self.send(200,f.read(),ctype="text/css")
        with db() as c:
            u=self.user(c)
            if p.path in ("/login","/register"):
                name="Join free" if p.path=="/register" else "Sign in"
                body='<label>Username<input name="name" required minlength="3" maxlength="32" autocomplete="username"></label><label>Password<input name="password" type="password" required minlength="12" maxlength="128" autocomplete="'+("new-password" if p.path=="/register" else "current-password")+'"></label>'
                return self.send(200,page(name,f'<section class="narrow"><h1>{name}</h1><p>Private beta. Use a unique password of at least 12 characters.</p>{form(p.path,body,name)}</section>',u))
            if p.path=="/challenges":
                cards="".join(f'<article><div class="tag">{esc(r["category"])}</div><h3>{esc(r["title"])}</h3><p>{esc(r["description"])}</p><p><strong>Evidence:</strong> {esc(r["evidence_prompt"])}</p><a href="/challenge?id={r["id"]}">Start challenge</a></article>' for r in c.execute("SELECT * FROM challenges ORDER BY id"))
                return self.send(200,page("Challenges",'<section class="hero"><h1>Small challenges. Real progress.</h1><p>Document a baseline, an outcome, and evidence. Submissions are self-reported and not certified.</p></section><div class="feed">'+cards+'</div>',u))
            if p.path=="/challenge":
                r=c.execute("SELECT * FROM challenges WHERE id=?",(q.get("id",[""])[0],)).fetchone()
                if not r: return self.error_page("Not found",404)
                if not u: return self.redirect("/login")
                body=f'<input type="hidden" name="id" value="{r["id"]}">'
                for field,label in [("baseline","What could you do before?"),("result","What did you produce or learn?"),("evidence","Evidence or reproducible steps"),("reflection","What changed, failed or remains uncertain?")]:
                    body+=f'<label>{label}<textarea name="{field}" required minlength="10" maxlength="2000"></textarea></label>'
                return self.send(200,page(r["title"],f'<section class="narrow"><h1>{esc(r["title"])}</h1><p>{esc(r["description"])}</p><p>{esc(r["evidence_prompt"])}</p>{form("/attempt",body,"Record attempt")}</section>',u))
            if p.path=="/profile":
                if not u: return self.redirect("/login")
                counts={r["kind"]:r["n"] for r in c.execute("SELECT kind,SUM(points) n FROM events WHERE uid=? GROUP BY kind",(u["id"],))}
                total=sum(counts.values())
                bars="".join(f'<div class="metric"><strong>{v}</strong><span>{counts.get(k,0)} XP · Level {1+counts.get(k,0)//50}</span><progress max="50" value="{counts.get(k,0)%50}"></progress></div>' for k,v in KINDS.items() if k!="earn")
                n=c.execute("SELECT count(*) FROM entries WHERE uid=?",(u["id"],)).fetchone()[0]
                attempts=list(c.execute("SELECT a.*,ch.title FROM attempts a JOIN challenges ch ON ch.id=a.challenge WHERE a.uid=? ORDER BY a.id DESC",(u["id"],)))
                history="".join(f'<article><strong>{esc(a["title"])}</strong><p>Baseline: {esc(a["baseline"])}</p><p>Result: {esc(a["result"])}</p><p>Evidence: {esc(a["evidence"])}</p><p>Reflection: {esc(a["reflection"])}</p><div class="tag">Self-reported · not independently assessed</div></article>' for a in attempts)
                saved="".join(f'<p><a href="/entry?id={r["id"]}">{esc(r["title"])}</a></p>' for r in c.execute("SELECT e.id,e.title FROM entries e JOIN bookmarks b ON b.entry=e.id WHERE b.uid=? ORDER BY e.id DESC",(u["id"],)))
                return self.send(200,page("Progress",f'<section class="hero"><div class="tag">PERSONAL PROGRESS</div><h1>{esc(u["name"])}</h1><p>Level {1+total//50} · {total} XP · {n} published contributions</p></section><section class="panel">{bars}<p>XP records participation, not certified skill or income. No payments are processed in this beta.</p><h2>Challenge attempts ({len(attempts)})</h2>{history or "No attempts yet."}<h2>Saved resources and opportunities</h2>{saved or "Nothing saved yet."}</section>',u))
            if p.path=="/entry":
                e=c.execute("SELECT e.*,u.name FROM entries e LEFT JOIN users u ON e.uid=u.id WHERE e.id=?",(q.get("id",[""])[0],)).fetchone()
                if not e: return self.error_page("Not found",404)
                comments="".join(f'<article><strong>{esc(a["name"])}</strong><p>{esc(a["body"])}</p></article>' for a in c.execute("SELECT c.body,u.name FROM comments c JOIN users u ON c.uid=u.id WHERE entry=? ORDER BY c.id DESC",(e["id"],)))
                reply=form("/comment",f'<input type="hidden" name="id" value="{e["id"]}"><label>Response<textarea name="body" required maxlength="2000"></textarea></label>',"Post response") if u else '<a href="/login">Sign in to respond</a>'
                return self.send(200,page(e["title"],entry_card(e,u)+'<h2>Discussion</h2>'+reply+comments,u))
            if p.path!="/": return self.error_page("Not found",404)
            k=q.get("kind",[""])[0]
            if k and k not in KINDS: return self.error_page("Unknown category",404)
            query="SELECT e.*,u.name FROM entries e LEFT JOIN users u ON e.uid=u.id"
            rows=c.execute(query+(" WHERE e.kind=?" if k else "")+" ORDER BY e.id DESC LIMIT 100",(k,) if k else ()).fetchall()
            hero='<section class="hero"><div class="tag">THE OPEN AI PARTICIPATION PLATFORM · PRIVATE BETA</div><h1>Curiosity is enough.</h1><p>Discover, learn, create, share, collaborate and build. Explore opportunities to earn without paying for the promise of work.</p><a class="primary" href="'+("/profile" if u else "/register")+'">'+("View my progress" if u else "Start exploring — free")+'</a></section>'
            tabs='<div class="tabs"><a href="/">All</a>'+''.join(f'<a href="/?kind={i}">{v}</a>' for i,v in KINDS.items())+'</div>'
            compose=""
            if u:
                options="".join(f'<option value="{i}"'+(' selected' if i==k else '')+f'>{v}</option>' for i,v in KINDS.items())
                compose='<details class="panel"><summary>Share a resource, creation, discussion, opportunity or contribution</summary>'+form("/publish",f'<label>Category<select name="kind">{options}</select></label><label>Title<input name="title" required maxlength="120"></label><label>Description<textarea name="body" required maxlength="2000"></textarea></label><label>External link (optional)<input name="url" type="url" maxlength="1000"></label>',"Publish")+'</details>'
            return self.send(200,page(KINDS.get(k,"Home"),hero+tabs+compose+'<h2>'+KINDS.get(k,"Explore together")+'</h2><div class="feed">'+''.join(entry_card(e,u) for e in rows)+'</div>',u))
    def do_POST(self):
        # All mutations require same-origin browser requests, including sign-in.
        origin=urlsplit(self.headers.get("Origin",""))
        if origin.scheme not in ("https","http") or origin.netloc!=self.headers.get("Host"): return self.error_page("Origin rejected",403)
        try: n=int(self.headers.get("Content-Length","0"))
        except ValueError: return self.error_page("Invalid request")
        if not 0<=n<=16384: return self.error_page("Request too large",413)
        if self.headers.get_content_type()!="application/x-www-form-urlencoded": return self.error_page("Unsupported form",415)
        try: data=parse_qs(self.rfile.read(n).decode(),keep_blank_values=True,max_num_fields=20)
        except (UnicodeError,ValueError): return self.error_page("Invalid form")
        get=lambda k:data.get(k,[""])[0].strip()
        p=urlsplit(self.path).path
        with db() as c:
            u=self.user(c)
            if p in ("/register","/login"):
                name,pw=get("name"),data.get("password",[""])[0]
                if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}",name) or not 12<=len(pw)<=128: return self.error_page("Username or password format invalid")
                if p=="/register":
                    salt=secrets.token_hex(16)
                    try: uid=c.execute("INSERT INTO users(name,salt,password) VALUES(?,?,?)",(name,salt,digest(pw,salt))).lastrowid
                    except sqlite3.IntegrityError: return self.error_page("Username unavailable",409)
                else:
                    account=c.execute("SELECT * FROM users WHERE name=?",(name,)).fetchone()
                    actual=digest(pw,account["salt"] if account else "00"*16)
                    if not account or not hmac.compare_digest(actual,account["password"]): return self.error_page("Invalid credentials",401)
                    uid=account["id"]
                token=secrets.token_urlsafe(32)
                c.execute("DELETE FROM sessions WHERE expiry<=?",(int(time.time()),))
                c.execute("INSERT INTO sessions VALUES(?,?,?)",(token,uid,int(time.time())+86400*7))
                c.commit()
                return self.redirect("/","session="+token+"; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=604800")
            if not u: return self.error_page("Sign in required",401)
            uid=u["id"]
            if p=="/logout":
                j=cookies.SimpleCookie(self.headers.get("Cookie",""))
                c.execute("DELETE FROM sessions WHERE token=?",(j["session"].value,))
                c.commit()
                return self.redirect("/","session=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0")
            if p=="/attempt":
                challenge=c.execute("SELECT id FROM challenges WHERE id=?",(get("id"),)).fetchone()
                fields=[get(x) for x in ("baseline","result","evidence","reflection")]
                if not challenge or any(not 10<=len(x)<=2000 for x in fields): return self.error_page("Invalid challenge evidence")
                c.execute("INSERT INTO attempts(uid,challenge,baseline,result,evidence,reflection) VALUES(?,?,?,?,?,?)",(uid,challenge["id"],*fields))
                c.commit()
                return self.redirect("/profile")
            if p=="/publish":
                k,t,b,url=get("kind"),get("title"),get("body"),get("url")
                if k not in KINDS or not 1<=len(t)<=120 or not 1<=len(b)<=2000 or len(url)>1000 or (url and not valid_url(url)): return self.error_page("Invalid entry")
                eid=c.execute("INSERT INTO entries(uid,kind,title,body,url) VALUES(?,?,?,?,?)",(uid,k,t,b,url)).lastrowid
                if k in POINTS: xp(c,uid,eid,"publish",k,POINTS[k])
                c.commit()
                return self.redirect(f"/entry?id={eid}")
            if p in ("/complete","/comment"):
                e=c.execute("SELECT * FROM entries WHERE id=?",(get("id"),)).fetchone()
                if not e: return self.error_page("Not found",404)
                if p=="/complete":
                    # Only discovery and self-reported practice earn completion XP.
                    c.execute("INSERT OR IGNORE INTO bookmarks VALUES(?,?)",(uid,e["id"]))
                    if e["uid"]!=uid and e["kind"] in ("discover","learn","build"): xp(c,uid,e["id"],"complete",e["kind"],POINTS[e["kind"]])
                    c.commit()
                    return self.redirect(f'/entry?id={e["id"]}')
                b=get("body")
                if not 1<=len(b)<=2000: return self.error_page("Invalid response")
                c.execute("INSERT INTO comments(uid,entry,body) VALUES(?,?,?)",(uid,e["id"],b))
                if e["uid"]!=uid: xp(c,uid,e["id"],"comment","community",5)
                c.commit()
                return self.redirect(f'/entry?id={e["id"]}')
            return self.error_page("Not found",404)

if __name__=="__main__":
    init()
    ThreadingHTTPServer(("127.0.0.1",PORT),Handler).serve_forever()
