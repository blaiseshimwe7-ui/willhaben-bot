import json
import unittest
from unittest.mock import Mock,patch
from pathlib import Path
import willhaben_bot as bot
from pricing import settings,calc

NOW=1798026200
RULES=settings({})
CFG=json.loads(Path(__file__).with_name('deals.json').read_text('utf8'))

def ad(i,title='Sony Alpha 6400 Body',cost=340,body='Kamera in sehr gutem Zustand',category='6808;6895;6900',code=8020):
    attrs={'LOCATION':'Graz','POSTCODE':str(code),'HEADING':title,'PRICE/AMOUNT':str(cost),'BODY_DYN':body,
           'PUBLISHED':str(NOW*1000),'ISPRIVATE':'1','categorytreeids':category,'ORG_UUID':'seller'+str(i),
           'SEO_URL':'kaufen-und-verkaufen/d/test-'+str(190000+i)+'/'}
    return bot.parse_ad({'id':str(190000+i),'attributes':{'attribute':[
        dict(name=k,values=[v]) for k,v in attrs.items()]}},NOW)

def offers():
    return [ad(i+1,cost=p) for i,p in enumerate([580,590,600,610,620])]

class Deals(unittest.TestCase):
    def test_furniture_excluded(self):
        for name in ['Esstisch 120 cm','Bücherregal 102x80','Nachtkästchen Eiche 33','Bett 180x200',
                     'Kommode Massivholz 90x45','Ecksofa Modell 33','IKEA Kallax 4x2','Holzhocker 30 cm',
                     'Holzstuhl aus Eiche 80','Waschbeckenunterschrank','Ikea Schreibtisch 120x40 cm']:
            self.assertTrue(bot.FURNITURE.search(bot.norm(name)),name)
            self.assertIsNone(ad(0,name))
    def test_console_false_positives(self):
        self.assertIsNone(ad(0,'Nintendo switch',20,'Nintendo switch ladestation mit kanel und Ringfit.'))
        self.assertIsNone(ad(0,'Nintendo switch',30,'Verkauf ohne Garantie und Rücknahme'))
        self.assertIsNone(ad(0,'Nintendo Switch',40,'Nintendo Switch','2785;2830;2832;7226'))
        self.assertIsNone(ad(0,'Ladegerät für Nintendo Switch 2'))
        self.assertIsNone(ad(0,'Nintendo Switch OLED Ersatzteile',30))
        self.assertIsNotNone(ad(0,'Nintendo Switch OLED',130,'Konsole mit Originalverpackung','2785;2786;2787;5009990'))
    def test_model_matching(self):
        self.assertNotEqual(ad(0,'iPhone 14 Pro 256 GB')['key'],ad(0,'iPhone 14 Pro 128 GB')['key'])
        self.assertIsNone(ad(0,'iPhone 14 Pro'))
        self.assertIsNone(ad(0,'iPhone 14 Pro 256 GB',90,'iCloud gesperrt'))
        self.assertIsNone(ad(0,'iPhone 13 Hülle'))
        self.assertIsNone(ad(0,'Nintendo switch',20,'Switch defekt'))
        self.assertIsNone(ad(0,'LEGO 75313 Anleitung'))
        self.assertEqual(ad(0,'LEGO 75313 Star Wars')['key'],ad(1,'LEGO Star Wars AT AT 75313')['key'])
    def test_budget_and_evidence(self):
        self.assertIsNone(bot.assess(ad(0,cost=401),offers(),RULES))
        self.assertIsNone(bot.assess(ad(0),offers()[:4],RULES))
        self.assertIsNone(bot.assess(ad(0),offers()[:1]*7,RULES))
        self.assertIsNone(bot.assess(ad(0),[ad(8,cost=590,category='other')]+offers()[:4],RULES))
        self.assertIsNone(bot.assess(ad(0,cost=20),offers(),RULES))
        self.assertIsNone(bot.assess(ad(0,cost=70),[ad(i,cost=p) for i,p in enumerate([75,80,82],1)],RULES))
        self.assertTrue(calc(2,29.99,0,0,RULES)['reason'])
        self.assertFalse(calc(2,30,0,0,RULES)['reason'])
        for cost,goal in [(80,15),(200,50),(300,100)]:
            self.assertEqual(calc(cost,600,0,0,RULES)['target'],goal)
        d=bot.assess(ad(0),offers(),RULES)
        self.assertEqual(d['metrics']['sale'],504.9)
        self.assertGreaterEqual(d['metrics']['net'],100)
        self.assertGreaterEqual(d['metrics']['roi'],25)
        self.assertGreaterEqual(d['metrics']['stressNet'],0)
        self.assertIn('Direktlink zum Inserat',bot.format_ad(d))
        self.assertIn('<b>Neuer Deal',bot.format_ad(d))
    def test_repair(self):
        title='Schneidebrett Eiche 50x35 cm'
        r=ad(0,title,5,'Mit leichten Kratzern')
        pool=[ad(i,title,60+i,'Brett in gutem Zustand') for i in range(1,6)]
        deal=bot.assess(r,pool,RULES)
        self.assertEqual(deal['metrics']['labour'],7.5)
        self.assertEqual(deal['metrics']['material'],5)
        self.assertIsNone(ad(0,title,5,'Risse und Schimmel'))
    def test_local_only_no_duplicate(self):
        send=Mock()
        def fetch(area,query,limit,now):
            return ([ad(0),ad(12,code=1100)] if area else offers()),5
        state={}
        bot.run_cycle(CFG,state,fetch,send,NOW)
        bot.run_cycle(CFG,state,fetch,send,NOW+3600)
        self.assertEqual(send.call_count,1)
        self.assertNotIn('Sony',json.dumps(state))
        self.assertNotIn('190000',json.dumps(state))
    def test_telegram_failure_not_sent(self):
        failed=Mock(side_effect=RuntimeError('offline'))
        state={}
        with self.assertRaises(RuntimeError):
            bot.run_cycle(CFG,state,lambda area,*_ : ([ad(0)] if area else offers(),1),failed,NOW)
        self.assertFalse(state.get('sent'))
    def test_rate_limit(self):
        with patch('requests.Session.get') as get:
            get.return_value.status_code=429
            with self.assertRaises(bot.Pause):
                bot.Search(CFG)(601,'',400,NOW)
            get.assert_called_once()
    def test_recipient(self):
        response=Mock(status_code=200)
        response.json.return_value={'ok':True,'result':{'type':'private','id':123}}
        with patch.dict(bot.os.environ,{'WH_TG_TOKEN':'example','WH_TG_CHAT':'123'}),patch('requests.post',return_value=response) as post:
            bot.telegram({},'getChat')
            self.assertTrue(post.call_args.args[0].endswith('/getChat'))
            response.json.return_value={'ok':True,'result':{'type':'group','id':123}}
            with self.assertRaises(RuntimeError):
                bot.telegram({},'getChat')
