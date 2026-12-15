import http.client, tempfile, threading, unittest
from urllib.parse import urlencode
import app

class MVPTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        app.DB=self.tmp.name+"/test.sqlite3"
        app.init()
        self.server=app.ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.host="127.0.0.1:"+str(self.server.server_port)
    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()
    def req(self,path,fields=None,cookie=None,origin=None):
        c=http.client.HTTPConnection(self.host,timeout=5)
        h={}
        if cookie: h["Cookie"]=cookie
        if fields is not None:
            h.update({"Origin":origin or "http://"+self.host,"Content-Type":"application/x-www-form-urlencoded"})
        c.request("POST" if fields is not None else "GET",path,body=urlencode(fields) if fields is not None else None,headers=h)
        r=c.getresponse()
        out=r.status,dict(r.getheaders()),r.read().decode()
        c.close()
        return out
    def join(self,name):
        s,h,_=self.req("/register",{"name":name,"password":"test-long-secret-123"})
        self.assertEqual(s,303)
        self.assertIn("HttpOnly",h["Set-Cookie"])
        self.assertIn("Secure",h["Set-Cookie"])
        return h["Set-Cookie"].split(";")[0]
    def test_public_feed(self):
        self.assertIn("Curiosity is enough",self.req("/")[2])
        self.assertIn("not verified",self.req("/?kind=earn")[2])
        self.assertEqual(self.req("/health")[2],"ok")
        self.assertEqual(self.req("/style.css")[0],200)
    def test_account_and_access(self):
        token=self.join("alice")
        self.assertEqual(self.req("/publish",{"kind":"create"})[0],401)
        self.assertEqual(self.req("/profile",cookie=token)[0],200)
        self.assertEqual(self.req("/register",{"name":"alice","password":"test-long-secret-123"})[0],409)
        self.assertEqual(self.req("/login",{"name":"alice","password":"incorrect-password"})[0],401)
        self.assertEqual(self.req("/login",{"name":"alice","password":"test-long-secret-123"})[0],303)
        self.assertEqual(self.req("/logout",{},cookie=token)[0],303)
        self.assertEqual(self.req("/profile",cookie=token)[0],303)
    def test_publish_discuss_and_xp(self):
        a=self.join("alice"); b=self.join("bob")
        s,h,_=self.req("/publish",{"kind":"create","title":"My film <script>","body":"First film","url":"https://example.org"},a)
        self.assertEqual(s,303)
        path=h["Location"]; eid=path.split("=")[1]
        self.assertIn("My film &lt;script&gt;",self.req(path)[2])
        self.assertIn("15 XP",self.req("/profile",cookie=a)[2])
        self.assertEqual(self.req("/comment",{"id":eid,"body":"Nice!"},b)[0],303)
        self.assertEqual(self.req("/comment",{"id":eid,"body":"Again"},b)[0],303)
        self.assertIn("Nice!",self.req(path)[2])
        self.assertIn("5 XP",self.req("/profile",cookie=b)[2])
        self.assertNotIn("My film",self.req("/profile",cookie=b)[2])
    def test_dedupe_and_bookmark_persistence(self):
        token=self.join("alice")
        for _ in range(3): self.assertEqual(self.req("/complete",{"id":"2"},token)[0],303)
        self.assertEqual(self.req("/complete",{"id":"5"},token)[0],303)
        app.init()
        profile=self.req("/profile",cookie=token)[2]
        self.assertIn("10 XP",profile)
        self.assertIn("Kaggle competitions",profile)
        with app.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM events").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM bookmarks").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM entries").fetchone()[0],len(app.SEEDS))
    def test_reject_unsafe_inputs(self):
        a=self.join("alice")
        self.assertEqual(self.req("/publish",{"kind":"create","title":"X","body":"X","url":"javascript:alert(1)"},a)[0],400)
        self.assertEqual(self.req("/complete",{"id":"2"},a,origin="https://evil.example")[0],403)
        self.assertEqual(self.req("/complete",{"id":"999999"},a)[0],404)
        self.assertEqual(self.req("/?kind=invalid")[0],404)
    def test_challenge_evidence_is_durable_and_not_xp(self):
        a=self.join("alice")
        self.assertIn("Small challenges",self.req("/challenges")[2])
        self.assertEqual(self.req("/challenge?id=1")[0],303)
        self.assertEqual(self.req("/challenge?id=1",cookie=a)[0],200)
        fields={"id":"1","baseline":"I had never made an image","result":"I made a first original picture","evidence":"Reproduce with this sample prompt","reflection":"I still cannot control composition"}
        self.assertEqual(self.req("/attempt",fields,a)[0],303)
        self.assertEqual(self.req("/attempt",{**fields,"evidence":"short"},a)[0],400)
        self.assertIn("I made a first original picture",self.req("/profile",cookie=a)[2])
        self.assertIn("0 XP",self.req("/profile",cookie=a)[2])
        app.init()
        with app.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM attempts").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT count(*) FROM challenges").fetchone()[0],4)
    def test_earn_no_xp_or_fake_payout(self):
        a=self.join("alice")
        s,h,_=self.req("/publish",{"kind":"earn","title":"Opportunity","body":"External link only"},a)
        self.assertEqual(s,303)
        self.assertIn("not verified",self.req(h["Location"])[2])
        self.assertIn("0 XP",self.req("/profile",cookie=a)[2])

if __name__=="__main__": unittest.main()
