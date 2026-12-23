"""A local, evidence-first resale calculator. All prices are EUR, money rounds to cents."""
import re
import math
import hashlib
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlparse, unquote

DEFAULTS = dict(minResale=30, minProfit=15, midProfit=50, highProfit=100, budget=400, roi=30, midRoi=25, highRoi=25, stress=15, trip=5, shipping=0,
                fee=0, reserve=5, wage=15, discount=15, days=14)
MARKET = 'https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz'
DAY = 86400
def money(x):
    return float(Decimal(str(x)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))

def price(x):
    if x is None or isinstance(x, bool):
        return None
    s = re.sub(r'\s|€|eur(?:o)?|\(?\b(?:vb|vhb|fp)\b\)?', '', str(x).lower()).replace('–','-')
    if s in ('zuverschenken','gratis','kostenlos','verschenken','geschenkt'):
        return 0.
    s = re.sub(r'[,.]-+$','',s)
    if re.fullmatch(r'\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?',s):
        s = s.replace('.','')
    elif re.fullmatch(r'\d{1,3}(?:,\d{3})+\.\d{2}',s):
        s = s.replace(',','')
    if re.fullmatch(r'\d{1,8}(?:[.,]\d{1,2})?',s):
        return money(s.replace(',','.'))
    return None

def settings(d):
    result = DEFAULTS.copy()
    for k in result.keys() & d.keys():
        n = price(d[k])
        if n is None or n > (100 if k in ('fee','reserve','discount','stress') else 365 if k=='days' else 1e6):
            raise ValueError('Ungültiger Wert für '+k)
        result[k] = n
    if result['budget'] > 400:
        raise ValueError('Maximaler Einkauf ist 400 €.')
    if result['minResale'] < 30 or not 1 <= result['days'] <= 365:
        raise ValueError('Verkaufswert ab 30 €, Alter 1–365 Tage.')
    if result['reserve']+result['fee']>=100:
        raise ValueError('Gebühr und Puffer müssen zusammen unter 100 % liegen.')
    return result

def clean(s, length=170):
    return ' '.join(str(s or '').split())[:length]

def norm(s):
    s = str(s).lower().replace('ä','ae').replace('ö','oe').replace('ü','ue').replace('ß','ss')
    return ' '.join(re.findall(r'[a-z0-9]+',s))

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()[:20]

def listing_url(url):
    try:
        u=urlparse(str(url).strip())
        if u.scheme in ('http','https') and u.netloc.lower() in ('willhaben.at','www.willhaben.at','m.willhaben.at'):
            if re.fullmatch(r'/iad/[\w/-]*/d/[\w%./~-]*-\d{5,}/?',u.path) and '..' not in unquote(u.path):
                return 'https://www.willhaben.at'+u.path[:500]
            if u.path in ('/iad/object','/iad/objekt') and re.fullmatch('adId=[0-9]{5,}',u.query,re.I):
                return 'https://www.willhaben.at'+u.path+'?'+u.query
    except ValueError:
        pass
    return ''

BLOCK = re.compile(r'\b(?:suche|gesucht|ankauf|kaufe|tausch(?:e|en)?|tausche gegen|vermietung|verleih|zu mieten|pro tag|reserviert|verkauft|vergeben|leerverpackung|nur (?:die )?(?:ovp|verpackung|karton)|attrappe|replika|fake|faelschung|gesperrt|icloud sperre|aktivierungssperre|anzeige geloescht|pro stueck|je stueck|anzahlung|monatlich|rate|pro monat|preis pro|platzhalter|ab preis|lieferdienst|dienstleistung|waffen|pistole|welpen|kaetzchen)\b')
SEVERE = re.compile(r'\b(?:defekt\w*|kaputt|bastler\w*|ungeprueft|ungetestet|schrott|wasserschaden|funktion unbekannt|funktioniert nicht|ersatzteil\w*|gesprungen|gebrochen|riss\w*|gerissen|reparaturbeduerftig|nicht getestet|unvollstaendig|nicht funktionsfaehig|akku aufgeblaeht|schimmel\w*|morsch|wurmbefall|imraegniert|impraegniert|schadstoff\w*|faulig|tief\w* rillen|nicht lebensmittelecht)\b')
WEAR = re.compile(r'\b(?:kratzer\w*|zerkratzt\w*|abgenutzt\w*|abschleifen|aufbereiten|schleifen|renovierungsbeduerftig|flecken|abschliff|lackschaden|aufzuarbeiten|aufarbeitung|schrammen)\b')
NOISE = set('verkaufe verkaufen biete aus wegen mein meine einen eine einer ein eines der die das fuer und oder mit von in auf zu sehr gut guter gutem guten gepflegt gepflegter top topzustand zustand gebraucht gebrauchte gebrauchtes gebrauchter funktionsfaehig voll vollstaendig getestet funktioniert einwandfrei kaum benutzt benutzte schoen schoener kratzer kratzern leichte leichten leicht oberflaechliche oberflaechlich zerkratzt abgenutzt gebrauchsspuren sauber inkl inklusive wie neuwertig neu original ovp versand moeglich abholung selbstabholung vb vhb euro eur gratis verschenken preis fixpreis paylivery'.split())
WEAK = set('weiss schwarz blau rot silber natur holz grau gruen klein gross braun set marke pro mini plus stueck grosse xl modell massiv aus hoch breit niedrig rund metall moebel'.split())
def fingerprint(title):
    t = norm(title)
    t = re.sub(r'(\d+) *(?:x|mal) *(\d+)',r'\1x\2',t)
    t = re.sub(r'(\d+) *(gb|tb|cm|mm|zoll|kg|mah|hz|ml|mb|w|v)\b',r'\1\2',t)
    t = re.sub(r'\b(playstation|ps) *([345])\b',r'ps\2',t)
    t = re.sub(r'\b(iphone|ipad|rtx|gtx) *(\d+)',r'\1\2',t)
    t = re.sub(r'\b(?:keine|ohne) (?:kratzer|gebrauchsspuren)\b','',t)
    tokens = [w for w in t.split() if w not in NOISE]
    key = ' '.join(sorted(tokens))
    strong = set(tokens)-WEAK
    model = any(len(w)>=4 and re.search('[a-z]',w) and re.search('[0-9]',w) for w in strong)
    # Generic single nouns do not identify a tradeable model.
    if not model and (len(strong)<2 or all(w.isdigit() or len(w)<3 for w in strong)):
        return ''
    if re.search(r'\b(schneidebrett|hackbrett|holzbrett|tisch|esstisch)\b',t) and not re.search(r'\d+x\d+|\d+cm|\d+mm',t):
        return ''
    if re.search(r'\b(iphone\d+|galaxy|macbook|pixel|ipad\d*)\b',t) and not re.search(r'\b\d+(gb|tb)\b',t):
        return ''
    return key

def plan(t):
    if re.search(r'\b(schneidebrett|jausenbrett|hackbrett)\b',t):
        if not re.search(r'\b(eiche|buche|ahorn|nussbaum|walnuss|massivholz|kirschholz|akazie)\b', t):
            return None
        return ('Schneidebrett',5,0.5,'Holzart, Herkunft, Risse und Eignung für Lebensmittel prüfen. Bei Unsicherheit aussortieren.')
    if re.search(r'\b(sneaker|stiefel|sportschuhe|lederschuhe)\b',t):
        return ('Reinigung',5,0.5,'Größe, Sohle, Echtheit und Material prüfen.')
    return None

def classify(item):
    t=norm(item['title'])
    extra=norm(item.get('notes',''))
    text=re.sub(r'\b(kein|keine|keinen|ohne) (defekt|kratzer|risse|flecken|schimmel|wasserschaden|schrammen)\b','',t+' '+extra)
    stop=BLOCK.search(t) or re.search(r'\b(?:bereits verkauft|nur tausch|nur die verpackung|nicht zu verkaufen|nur karton|preis pro stueck|pro tag|icloud sperre|nur anzahlung|preis ist platzhalter|pro monat)\b',extra)
    severe=SEVERE.search(text)
    worn=bool(WEAR.search(text))
    risk = ('Kein eindeutiges Kaufangebot · '+stop[0] if stop else
            'Schaden oder ungeprüft · '+severe[0] if severe else
            'Preis fehlt oder ist unklar' if item['price'] is None else '')
    if re.search(r'\b(schneidebrett|hackbrett|jausenbrett)\b',text) and re.search(r'\b(altholz|unbekannte herkunft|lackiert|behandelt|chemisch|tiefe schnitte|verleimt und offen)\b',text):
        risk='Brett mit unklarer Materialeignung'
    if re.search(r'\b(akku fehlt|ohne akku|ohne ladegeraet|ohne objektiv|ohne netzteil|teildefekt|ohne funktion|displaybruch|glasbruch|kein versand nur tausch|sperre aktiv|drift|ladet nicht|laedt nicht|kein bild|nur schachtel|platzt|fehlteile|risse|brandloch|ersatzteilspender|wackelkontakt|nicht mehr verfuegbar)\b',text):
        risk='Fehlteile, Sperre oder Beschädigung prüfen'
    if re.search(r'\b(?:pro stueck|je stueck|ab abholpreis|auf anfrage|nur (?:gegen )?tausch|leasing|pro woche|kaution|geschenkt bei|suche dringend)\b',text):
        risk='Kein eindeutiger Gesamtpreis'
    if re.search(r'\b(?:jausenbrett|schneidebrett|hackbrett)\b',t) and re.search(r'\b(?:tief\w* schnitt\w*|verfaerbt|holzschutz\w*)\b',text):
        risk='Brett mit unklarer Materialeignung'
    key='user:'+item['group'] if item.get('group') else fingerprint(item['title'])
    return key, risk, worn, plan(text)

def quantile(vals,f):
    x=(len(vals)-1)*f
    low=int(x)
    return vals[low]+(vals[min(low+1,len(vals)-1)]-vals[low])*(x-low)

def evidence(item,pool,cfg):
    why='Zu wenige passende Vergleiche'
    for mode in ('sold','ask'):
        rows=[]
        seen=set()
        if item['seller']:
            seen.add(item['seller'])
        for r in pool.get(mode,[]):
            if r['id']==item['id']:
                continue
            seller=r['seller'] or (norm(r['title']),r['price'],norm(r['location']))
            if seller in seen:
                continue
            seen.add(seller)
            rows.append(r)
            if len(rows)>=100:
                break
        if len(rows)<3:
            if mode=='ask' and why.startswith('Zu'):
                why=f'Erst {len(rows)} von 3 passenden Angebotspreisen'
            continue
        prices=sorted(r['price'] for r in rows)
        median=quantile(prices,.5)
        if quantile(prices,.75)>1.65*quantile(prices,.25) or prices[-1]>median*3 or prices[0]<median*.32:
            why='Vergleichspreise streuen zu stark'
            continue
        q=quantile(prices,.35)
        cut=cfg['discount'] if mode=='ask' else 0
        return dict(value=money(q*(1-cut/100)),mode=mode,n=len(prices),base=money(q),cut=cut,
                    samples=[{k:r[k] for k in ('title','price','url','location')} for r in sorted(rows,key=lambda a:a['price'])[:12]])
    return dict(value=None,mode='missing',n=0,why=why,samples=[])

def calc(buy,sale,material,hours,cfg,overrides=None):
    overrides=overrides or {}
    trip=overrides.get('trip',cfg['trip'])
    shipping=overrides.get('shipping',cfg['shipping'])
    labour=money(hours*cfg['wage'])
    fee=money(sale*cfg['fee']/100)
    reserve=money(sale*cfg['reserve']/100)
    expenses=money(trip+shipping+labour+material+fee+reserve)
    net=money(sale-buy-expenses)
    stress_sale=money(sale*(1-cfg['stress']/100))
    stress_cost=money(expenses-fee-reserve+money(stress_sale*cfg['fee']/100)+money(stress_sale*cfg['reserve']/100))
    stress_net=money(stress_sale-buy-stress_cost)
    tiers=[(0,99.99,cfg['minProfit'],cfg['roi']), (100,299.99,cfg['midProfit'],cfg['midRoi']),
           (300,400,cfg['highProfit'],cfg['highRoi'])]
    caps=[]
    target,roi=tiers[-1][2:]
    for lower,upper,profit,rate in tiers:
        if lower<=buy<=upper:
            target,roi=profit,rate
        c=min(upper,cfg['budget'],sale-expenses-max(.01,profit),sale/(1+rate/100)-expenses,stress_sale-stress_cost)
        c=math.floor(c*100+1e-6)/100
        if c>=lower and sale>=cfg['minResale']:
            caps.append(c)
    cap=max(caps,default=None)
    reason=('Verkaufswert unter Mindestwert' if sale<cfg['minResale'] else
            'Über Einkaufsbudget' if cfg['budget']<buy else
            'Kein positiver Gewinn' if net<=0 else
            'Unter Gewinnziel' if net<target else
            'Rendite zu niedrig' if net+1e-8 < roi/100*(buy+expenses) else
            'Verlust im Preistest' if stress_net<0 else '')
    return dict(sale=sale,net=net,stressNet=stress_net,stressSale=stress_sale,target=target,roiTarget=roi,cap=cap,trip=trip,shipping=shipping,labour=labour,hours=hours,
                material=material,fee=fee,reserve=reserve,expenses=expenses,reason=reason,
                roi=round(100*net/(buy+expenses),1) if buy+expenses else None)
