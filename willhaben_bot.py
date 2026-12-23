"""Willhaben-Bot: lokale Kaufangebote mit passenden österreichischen Angeboten vergleichen."""
import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests
from pricing import (DAY, MARKET, NOISE, calc, classify, clean, evidence,
                     fingerprint, listing_url, norm, price, settings)

HERE=Path(__file__).resolve().parent
CONFIG_PATH=Path(os.environ.get("WH_CONFIG",HERE/"config.json"))
STATE_PATH=Path(os.environ.get("WH_STATE",HERE/"state.json"))
DATA=re.compile(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',re.S|re.I)
FURNITURE=re.compile(r'\b(?:\w*(?:moebel\w*|kommode\w*|schraenke|schrank\w*|regal\w*|tisch|tische|sessel\w*|stuhl\w*|stuehle|hocker\w*|sofa\w*|couch\w*|bett|betten|matratze\w*|garnitur\w*|sideboard\w*|wohnwand|vitrine\w*|anrichte|sitzbank|nachtkaestchen|nachtkasten|polsterbank|kleiderstaender|schuhablage|schuhbank|wandschrank|schlafzimmer|garderobe|einbaukueche|buecherwand|fernsehbank|lowboard|highboard|buerostuehle|servierwagen|holzbank|bettgestell)|lattenrost|esstisch\w*|wohnzimmer\w*|bankerl|kuechenzeile|fauteuil|ottomane|schreibtisch\w*|kallax|billy|pax)\b')
UNSUITABLE=re.compile(r'\b(?:attrappe|verpackung|leerkarton|schachtel|nur ovp|karton ohne|leere box|nachbau|kopie|fake|ersatz\w*|demo geraet|teiletraeger|tausch\w*|dummy|miete|reparatur\w*|ticket\w*|gutschein\w*|ankauf|abbo|abo|verleih|ratenzahlung|gesucht|preisvorschlag|bestausgebot|bestgebot|angebot machen|abloese|auf anfrage|versandkosten|medikamente|munitio\w*|gewehr\w*|hund|katze|kater|tiervermittlung|vogel|pferd|lebend\w*|zigarette\w*|gebrauchte reifen|wahlweise)\b')
DAMAGE=re.compile(r'\b(?:ohne (?:akku|funktion|zubehoer|controller|display|netzteil|ladegeraet)|nur (?:controller|das spiel|die box|die anleitung|das gehaeuse|als ersatzteil)|simlock|icloud gesperrt|nicht (?:mehr )?(?:funktions\w+|einsatzbereit|komplett|intakt)|funktionsstoerung|beschaedigt\w*|beschadigt|sprung|bruch|bastler\w*|fehlt|fehlen|modchip|banned|akku schwach|schaden|schaden am|bricht|sturz|totalausfall|pro stueck|einzelpreis|preis je|ab preis|je teil|mehrere zur auswahl|gesperrt|keine garantie auf funktion)\b')
ACCESSORY=re.compile(r'\b(?:fuer|kompatibel|huelle\w*|panzer\w*|tasche\w*|schutz\w*|cover|case|dock|staender|ladegeraet|kabel|ersatz\w*|display|zubehoer|etui|adapter|silikon\w*|folie|ovp ohne|leer\w*|controller\w*|joycon\w*|joy con|spiel\w*|game\w*|halter\w*|teil\w*|konvolut|bundle|pack|sammlung|ohne)\b')
COLOURS=set('schwarz weiss black white rot red blau blue gold gruen silber silver pink rose midnight grey grau graphite space gray purple gelb green violett'.split())

def stamp(key):
    return hashlib.blake2b(str(key).encode(),digest_size=12).hexdigest()

def compact_key(title,body):
    """Produce a strict comparison key, a public search phrase and a priority."""
    t=norm(title)
    t=re.sub(r'(\d+) *(gb|tb|cm|mm)\b',r'\1\2',t)
    t=re.sub(r'\bplay *station *([345])\b',r'ps\1',t)
    t=re.sub(r'\bps ([345])\b',r'ps\1',t)
    t=re.sub(r'\biphone(\d+)',r'iphone \1',t)
    words=[w for w in t.split() if w not in NOISE|COLOURS]
    s=' '.join(words)
    if re.search(r'\b(?:pfandhaus|ankauf verkauf|keine funktion|kann nicht|nicht einschaltbar|akku defekt|preis je|nicht dabei|teilweise defekt|nachbau|reserviert|wird als defekt|nur noch zubehoer|sperre|nicht mehr laden|nur noch als)\b',body):
        return None
    if ACCESSORY.search(t):
        return None
    if re.search(r'\b(?:iphone|galaxy|smartphone|handy)\b',t):
        if re.search(r'\b(?:handyvertrag|icloud sperre|akku unter|face id geht nicht|face id defekt)\b',body):
            return None
        m=re.fullmatch(r'(?:apple )?iphone (1[1-7]|[678])(?: (pro max|pro|plus|mini|e))?(?: (\d+(?:gb|tb)))?',s)
        if m:
            variant='iphone '+m[1]+(' '+m[2] if m[2] else '')
            caps=set(re.findall(r'\b(\d+) *(gb|tb)\b',body+' '+t))
            if not m[3] and len(caps)!=1:
                return None
            memory=m[3] or ''.join(next(iter(caps)))
            return variant+' '+memory,variant,7
        if 'iphone' in t:
            return None
    if 'switch' in words:
        s=' '.join(w for w in words if w not in ('konsole','nintendo','32gb','64gb','256gb','modell'))
        if not re.fullmatch(r'switch(?: (?:lite|oled|2|v1|v2))?',s):
            return None
        if re.search(r'\b(?:nur tablet|nur bildschirm|ohne station|ohne joy|ohne dock|kein dock|ohne ladekabel|ohne kabel|drift|nur konsole|ohne spiel|ohne ovp und zubehoer)\b',body):
            return None
        if (re.search(r'\b(?:ladestation|ladekabel|dock|konsole|switch) (?:allein|einzeln|separat)|\b(?:switch )?(?:ladestation|ersatzakku|ladekabel|ringfit|datentraeger|spielepaket|transporttasche|schutzhülle|halterung)\b',body)
                or re.search(r'\b(?:\d+ spiele|spielesammlung|kein netzteil|sticks (?:kann|funktionieren nicht)|akku haelt nicht|ohne station|display defekt)\b',body)):
            return None
        if not re.search(r'\b(?:switch|konsole|nintendo|joycons?|joy cons?|oled)\b',body):
            return None
        if s=='switch' and re.search(r'\bswitch (?:oled|lite|2)\b',body):
            return None
        return s,'Nintendo '+s,7
    if re.search(r'\bps[345]\b',t):
        s=' '.join(w for w in words if w not in ('konsole','edition','sony','version'))
        if not re.fullmatch(r'ps[345](?: (?:pro|slim|digital|disc|laufwerk|[0-9]+gb|[0-9]+tb|fat)){0,4}',s):
            return None
        if s=='ps5' and re.search(r'\b(?:digital|disc|slim|pro|laufwerk)\b',body):
            return None
        return ' '.join(sorted(s.split())),s,6
    if 'lego' in words:
        ids=re.findall(r'\b\d{4,6}\b',t)
        if len(ids)!=1 or re.search(r'\b(?:minifigur\w*|anleitung|ohne figuren|ohne minifiguren|nur box|ersatzteil\w*|fehlend\w*|fanmodell|moc)\b',body+' '+t):
            return None
        return 'lego '+ids[0],'LEGO '+ids[0],6
    if 'sony' in words and re.search(r'\b(?:alpha *|a *)6[0-9]{3}\b',t):
        m=re.fullmatch(r'sony (?:alpha *|a *)(6[0-9]{3})(?: (?:body|gehaeuse|kamera))?',s)
        if not m or re.search(r'\b(?:objektiv dabei|mit objektiv|kit objektiv|inkl objektiv|inklusive objektiv|inkl linse)\b',body):
            return None
        return 'sony a'+m[1]+' body','Sony '+m[1],6
    if re.search(r'\b(?:airpods|rolex|louis vuitton|gucci|moncler|supreme)\b',s):
        return None
    key=fingerprint(title)
    if not key or not 1<=len(words)<=12:
        return None
    model=bool(re.search(r'\b(?:[a-z]{1,9}\d{2,}[a-z0-9]*|\d{2,}[a-z]{1,3}\d{1,})\b',s))
    rated=bool(re.search(r'\b(?:jbl|sonos|garmin|bose|nintendo|steam deck|xbox|festool|makita|kitchenaid|gopro|nikon|canon|sony|lego|thermomix|dyson|samsung|thinkpad|weber|bosch|apple|ipad|lenovo|dji|nvidia|fuji\w*|olympus|pioneer|korg|yamaha|sennheiser|kindle|jura|delonghi|schneidebrett|staub|zwilling|wacom|smeg|stihl|wii|yamaha|deuter)\b',s))
    if not model and not rated and not re.search(r'\d',s):
        return None
    if len(words)==1 and not model:
        return None
    if rated and not model and not re.search(r'\d',s) and len(words)<3 and s not in ('nintendo wii','steam deck','xbox one','xbox series'):
        return None
    phrase=' '.join(words[:5])
    return key,phrase,5 if model and rated else 4 if rated else 3 if model else 1

def parse_ad(raw,now):
    if str((raw.get('advertStatus') or {}).get('id','active'))!='active':
        return None
    attrs={e['name']:e['values'][0] for e in raw.get('attributes',{}).get('attribute',[]) if e.get('values') and e.get('name')}
    aid=str(raw.get('id',''))
    if not aid.isdigit() or str(attrs.get('DISPOSED','0'))!='0' or str(attrs.get('ISPRIVATE','1'))!='1':
        return None
    title=clean(attrs.get('HEADING') or raw.get('description'))
    text=clean(attrs.get('BODY_DYN'),1000)
    notes=norm(text)
    if not title or FURNITURE.search(norm(title)) or UNSUITABLE.search(norm(title)) or DAMAGE.search(notes):
        return None
    cost=price(attrs.get('PRICE/AMOUNT'))
    if cost is None:
        cost=price(attrs.get('PRICE'))
    if cost is None:
        cost=price(attrs.get('PRICE_FOR_DISPLAY'))
    if cost is None or 0<cost<=1:
        return None
    if cost==0 and not re.search('verschenk|gratis|kostenlos',norm(str(attrs.get('PRICE_FOR_DISPLAY',''))+' '+title)):
        return None
    url=listing_url(urljoin('https://www.willhaben.at/iad/',str(attrs.get('SEO_URL',''))))
    if not url or not url.rstrip('/').endswith('-'+aid):
        url='https://www.willhaben.at/iad/object?adId='+aid
    code=clean(attrs.get('POSTCODE'),5)
    loc=clean(' '.join([code,str(attrs.get('LOCATION') or attrs.get('DISTRICT') or '')]),65)
    try:
        posted=float(attrs.get('PUBLISHED',0))/1000
        if not 0<posted<=now+86400:
            return None
    except (ValueError,TypeError):
        return None
    row=dict(id=aid,price=cost,title=title,location=loc,notes=text,stamp=posted,url=url,postcode=code,
             category=str(attrs.get('categorytreeids','')).split(';')[-1],
             seller=str(attrs.get('ORG_UUID') or attrs.get('ORGID') or ''))
    _,risk,worn,recipe=classify(row)
    if risk or (worn and not recipe):
        return None
    match=compact_key(title,notes)
    if not match:
        return None
    key,query,priority=match
    if not row['category']:
        return None
    if key.startswith(('switch','ps4','ps5','ps3')) and str(attrs.get('categorytreeids','')).startswith('2785;2830;'):
        return None
    condition='sealed' if re.search(r'\b(?:ungeoeffnet|versiegelt|sealed|ovp neu|neu ovp|unbenutzt|originalverpackt)\b',norm(title)+' '+notes) else 'used'
    row.update(key=(row['category'],key,condition),query=query,priority=priority,repair=recipe if worn else None)
    return row

def extract_ads(body,now):
    match=DATA.search(body)
    if not match:
        raise RuntimeError('Kein lesbares Suchergebnis')
    data=json.loads(match[1])['props']['pageProps']['searchResult']
    ads=data['advertSummaryList']['advertSummary']
    rows={}
    for raw in ads:
        try:
            row=parse_ad(raw,now)
            if row:
                rows[row['id']]=row
        except (KeyError,AttributeError,TypeError,ValueError,IndexError):
            continue
    return list(rows.values()),len(ads)

class Pause(Exception):
    pass

class Search:
    def __init__(self,cfg):
        self.session=requests.Session()
        self.session.headers.update({'User-Agent':'Fundwert/1.1 (private marketplace search)'})
        self.wait=cfg.get('pause_seconds',10)
        self.last=0

    def __call__(self,area,query,budget,now):
        params={'sort':1,'rows':200}
        if area:
            params.update(areaId=area,PRICE_TO=int(budget))
        if query:
            params['keyword']=query
        if self.last:
            time.sleep(max(0,self.wait-(time.monotonic()-self.last)))
        self.last=time.monotonic()
        r=self.session.get(MARKET,params=params,timeout=22,allow_redirects=False)
        if r.status_code in (403,429,503):
            raise Pause('HTTP '+str(r.status_code))
        r.raise_for_status()
        return extract_ads(r.text,now)

def assess(item,pool,rules):
    if item['price']>rules['budget']:
        return None
    comparisons=[x for x in pool if x['id']!=item['id'] and not x['repair'] and x['price']>=5 and x['key']==item['key']]
    if len(comparisons)<3:
        return None
    # Limit the effect of unrelated or intentionally inflated asking prices.
    comparisons=sorted(comparisons,key=lambda x:x['price'])
    mid=comparisons[len(comparisons)//2]['price']
    comparisons=[x for x in comparisons if mid*.55<=x['price']<=mid*1.6]
    base=evidence(item,{'ask':comparisons},rules)
    if base['value'] is None or base['n']<(5 if item['price']>=300 else 3):
        return None
    if item['price']>=300 and not re.search(r'\d',item['key'][1]):
        return None
    if item['price']>=100 and base['value']>=2*item['price']:
        return None
    if (base['value']>=100 or (item['priority']>=4 and not item['repair'])) and item['price']<base['value']*.4:
        return None
    material,hours=item['repair'][1:3] if item['repair'] else (0,0)
    result=calc(item['price'],base['value'],material,hours,rules)
    if result['reason']:
        return None
    if base['n']<5 and result['cap']>=300:
        result['cap']=calc(item['price'],base['value'],material,hours,{**rules,'budget':299.99})['cap']
    return dict(item=item,metrics=result,n=base['n'])

def eur(v):
    return f'{v:.2f}'.replace('.',',').removesuffix(',00')+' €'

def format_ad(deal):
    r,b=deal['item'],deal['metrics']
    text=['🟢 <b>Neuer Deal – '+html.escape(r['title'])+'</b>',
          '📍 '+html.escape(r['location'] or 'Graz'),
          '💰 Einkauf '+eur(r['price']),
          '📈 Geschätzter Verkauf '+eur(b['sale']),
          '🔥 Geschätzter Gewinn <b>'+eur(b['net'])+'</b>',
          'Maximales Gebot '+eur(b['cap'])]
    if r['repair']:
        text.append('Aufbereitung · '+eur(b['material']+b['labour'])+' inklusive Arbeit')
    text.extend(['<i>'+str(deal['n'])+' Vergleichsangebote · '+eur(b['expenses'])+' Kosten und Puffer berücksichtigt · vor Steuern</i>',
                 '🔗 <a href="'+html.escape(r['url'],quote=True)+'">Direktlink zum Inserat</a>'])
    return '\n'.join(text)

def telegram(cfg,method,**payload):
    token=(os.environ.get('WH_TG_TOKEN') or cfg.get('telegram_bot_token') or '').strip()
    chat=str(os.environ.get('WH_TG_CHAT') or cfg.get('telegram_chat_id') or '').strip()
    if not token or not chat:
        raise RuntimeError('Telegram nicht konfiguriert')
    try:
        response=requests.post('https://api.telegram.org/bot'+token+'/'+method,
            json={'chat_id':chat,**payload},timeout=18,allow_redirects=False)
        data=response.json()
        if response.status_code==200 and data.get('ok'):
            target=data['result'] if method=='getChat' else data['result']['chat']
            if target['type']=='private' and str(target['id'])==chat:
                return
    except Exception:
        pass
    raise RuntimeError('Telegram konnte den privaten Zielchat nicht bestätigen')

def send(cfg,deal):
    telegram(cfg,'sendMessage',text=format_ad(deal),parse_mode='HTML',link_preview_options={'is_disabled':True})

def run_cycle(cfg,state,fetch,deliver,now,verbose=False):
    rules=settings(cfg['rules'])
    seen=state.setdefault('sent',{})
    checked=state.setdefault('checked',{})
    slot=int(state.get('round',0))
    if state.get('pause_to',0)>now:
        print('Abrufpause aktiv')
        return
    area=cfg['area']
    topics=cfg['topics']
    local={}
    pool={}
    groups=defaultdict(list)
    def collect(region,term):
        ads,count=fetch(region,term,rules['budget'],now)
        print(('Region' if region else 'Vergleich')+f' · {count} Inserate, {len(ads)} erkennbare Produkte',flush=True)
        for ad in ads:
            if now-ad['stamp']>45*DAY:
                continue
            pool[ad['id']]=ad
            if (region and ad['price']<=rules['budget'] and now-ad['stamp']<=rules['days']*DAY
                and re.fullmatch(cfg['postcode_regex'],ad['postcode']) and stamp(ad['id']) not in seen):
                local[ad['id']]=ad
    collect(area,'')
    collect(area,topics[slot%len(topics)])
    state['round']=slot+1
    for ad in local.values():
        groups[ad['query']].append(ad)
    choices=[q for q in groups if now-checked.get(stamp(q),0)>6*3600]
    def rank(q):
        g=groups[q]
        return (max(i['priority'] for i in g)+min(3,len(g)-1),
                max(i['stamp'] for i in g))
    choices.sort(key=rank,reverse=True)
    if verbose:
        print('Auswahl',[(q[:45],len(groups[q])) for q in choices[:12]])
    for q in choices[:cfg['comparisons_per_round']]:
        collect(None,q)
        checked[stamp(q)]=int(now)
    by_key=defaultdict(list)
    for ad in pool.values():
        by_key[ad['key']].append(ad)
    deals=[]
    evaluated=0
    for r in local.values():
        comps=by_key[r['key']]
        if len(comps)>=4:
            evaluated+=1
        d=assess(r,comps,rules)
        if d:
            deals.append(d)
    deals.sort(key=lambda d:-d['metrics']['net'])
    sent=0
    for d in deals[:cfg['max_messages_per_cycle']]:
        if sent and deliver:
            time.sleep(1.2)
        if verbose:
            print(format_ad(d))
        if deliver:
            deliver(cfg,d)
            seen[stamp(d['item']['id'])]=int(now)
            sent+=1
    state['sent']={k:v for k,v in seen.items() if v>=now-45*DAY}
    state['checked']={k:v for k,v in checked.items() if v>=now-DAY}
    print(f'Kandidaten {len(local)} · mit Vergleichsgruppe {evaluated} · Treffer {len(deals)} · zugestellt {sent}',flush=True)
    return deals

def main():
    p=argparse.ArgumentParser(description='Willhaben-Deals für Telegram')
    p.add_argument('--once',action='store_true')
    p.add_argument('--dry-run',action='store_true',help='Ein Testlauf ohne Nachricht oder gespeicherten Zustand')
    p.add_argument('--status',action='store_true')
    p.add_argument('-v','--verbose',action='store_true')
    args=p.parse_args()
    # Reuse the existing destination. Legacy furniture searches and limits are never loaded.
    cfg=json.loads((HERE/'deals.json').read_text('utf-8-sig'))
    if CONFIG_PATH.is_file():
        legacy=json.loads(CONFIG_PATH.read_text('utf-8-sig'))
        for k in ('telegram_chat_id','telegram_bot_token'):
            cfg[k]=legacy.get(k,'')
    state=json.loads(STATE_PATH.read_text('utf-8-sig')) if STATE_PATH.is_file() else {}
    state={k:state[k] for k in ('sent','checked','round','pause_to') if k in state}
    if args.status:
        print('Gemeldete Deals',len(state.get('sent',{})))
        return
    if not args.dry_run and not (os.environ.get('WH_TG_TOKEN') or cfg.get('telegram_bot_token')):
        raise SystemExit('Bot-Zugang fehlt')
    if not args.dry_run:
        try:
            telegram(cfg,'getChat')
            print('Telegram · privater Zielchat bestätigt',flush=True)
        except RuntimeError as err:
            raise SystemExit(str(err)) from None
    fetch=Search(cfg)
    while True:
        now=time.time()
        if not args.dry_run and cfg['quiet_hours'][0]<=datetime.now().hour<cfg['quiet_hours'][1]:
            if args.once:
                return
            time.sleep(600)
            continue
        try:
            run_cycle(cfg,state,fetch,None if args.dry_run else send,now,args.verbose)
        except Pause:
            state['pause_to']=int(now+3600)
            print('Suchdienst pausiert · eine Stunde Wartezeit')
        except Exception as exc:
            print('Fehler im Durchlauf · '+type(exc).__name__,file=sys.stderr)
            if isinstance(exc,RuntimeError):
                print(str(exc)[:80],file=sys.stderr)
            if args.once or args.dry_run:
                raise SystemExit(1) from None
        finally:
            if not args.dry_run:
                temp=STATE_PATH.with_suffix('.tmp')
                temp.write_text(json.dumps(state,sort_keys=True,indent=2)+'\n','utf8')
                temp.replace(STATE_PATH)
        if args.once or args.dry_run:
            return
        time.sleep(cfg['check_interval_minutes']*60)

if __name__=='__main__':
    main()
