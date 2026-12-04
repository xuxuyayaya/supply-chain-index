import hashlib
import importlib.util
import secrets
import tempfile
import unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location('demo_app',Path(__file__).with_name('app.py'))
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class DemoTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.key=secrets.token_urlsafe(32)
        self.app=module.create_app(dict(TESTING=True,SECRET_KEY=secrets.token_urlsafe(40),ADMIN_PASSWORD=secrets.token_urlsafe(20),DATA_DIR=self.temp.name,DATABASE_URL='',SESSION_COOKIE_SECURE=False,DEMO_ADMIN_DIGEST=hashlib.sha256(self.key.encode()).hexdigest()))
        self.c=self.app.test_client();self.auth={'Authorization':'Bearer '+self.key}
    def tearDown(self):self.temp.cleanup()
    def control(self,b,auth=True):return self.c.post('/demo-vote/api/control',json=dict(session='demo',question=1,**b),headers=self.auth if auth else {})
    def vote(self,choices=None,other='中文补充',generation=1):return self.c.post('/demo-vote/api/vote',json={'session':'demo','question':1,'generation':generation,'participant':'sample-device-000001','choices':choices or ['B','G'],'other':other})
    def test_generic_assets(self):
        self.assertEqual(self.c.get('/demo-vote/').status_code,200)
        q=self.c.get('/demo-vote/questions.json').json
        self.assertEqual(len(q),1);self.assertEqual(q[0]['title'],'你更喜欢哪种学习方式？')
        self.assertNotIn('物流',self.c.get('/demo-vote/').text)
        self.assertNotIn('1219',self.c.get('/demo-vote/phone.js').text)
    def test_unicode_vote_upsert(self):
        self.assertEqual(self.vote().status_code,200)
        r=self.c.get('/demo-vote/api/snapshot').json
        self.assertEqual(r['session'],'demo');self.assertEqual(r['questions'][0]['counts'],[0,1,0,0,0,0,1]);self.assertEqual(r['questions'][0]['responses'],['中文补充'])
        self.assertEqual(self.vote(['A'],'').status_code,200)
        self.assertEqual(self.c.get('/demo-vote/api/snapshot').json['questions'][0]['total'],1)
    def test_g_required_and_limit(self):
        self.assertEqual(self.vote(['G'],'').status_code,400)
        self.assertEqual(self.vote(['A','B','C','D'],'').status_code,400)
    def test_reset_auth_backup_and_generation(self):
        self.vote()
        export=self.control({'action':'export-question'})
        self.assertIn('中文补充',export.text)
        self.assertEqual(self.control({'action':'reset-question','confirm':'确认重置示例'},False).status_code,401)
        self.assertEqual(self.control({'action':'reset-question','confirm':'确认重置示例'}).status_code,200)
        self.assertEqual(self.c.get('/demo-vote/api/snapshot').json['questions'][0]['total'],0)
        self.assertEqual(self.vote().status_code,409)
        self.assertEqual(self.vote(generation=2).status_code,200)
    def test_initiative_rows_preserved(self):
        self.c.post('/api/responses',json={'company':'示例保留公司','response_id':'retain-initiative-001','confirmed':'已阅读并确认响应'})
        self.vote();self.control({'action':'reset-question','confirm':'确认重置示例'})
        import sqlite3
        con=sqlite3.connect(Path(self.temp.name)/'responses.sqlite3')
        self.assertEqual(con.execute('SELECT COUNT(*) FROM responses').fetchone()[0],1);con.close()

if __name__=='__main__':unittest.main()
