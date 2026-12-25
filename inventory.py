"""SQLite inventory and immutable receipt ledger shared by phone and PC."""
import sqlite3
import json
import re
import hashlib
from datetime import datetime,timezone,timedelta
from import_review import quantity as parse_quantity
from pathlib import Path
from contextlib import contextmanager

def now(): return datetime.now(timezone.utc).isoformat()
def next_version(previous):
    # Windows can return the same timestamp for consecutive writes.
    return max(datetime.now(timezone.utc), datetime.fromisoformat(previous)+timedelta(microseconds=1)).isoformat()

def encode(value): return json.dumps(value,ensure_ascii=False,sort_keys=True)

def batch_fields(source):
    return {key:str(source.get(key) or '').strip().upper() for key in ('order','pdi','bag')}

def match_batch(db,code,source,qty,scanning=False):
    """Match historical ledger entries even after a count adjustment or restart."""
    incoming=batch_fields(source)
    if incoming['order'] in ('','-','--','N/A','0','无'):
        return None
    matches=[]
    for event in db.execute("SELECT id,kind,delta,details FROM events WHERE code=? AND kind IN ('scan','import')",(code,)):
        prior=batch_fields(json.loads(event['details']))
        if prior['order']!=incoming['order']:
            continue
        # A known different line or bag is an independent physical delivery.
        if any(prior[k] and incoming[k] and prior[k]!=incoming[k] for k in ('pdi','bag')):
            continue
        if scanning and event['kind']=='scan':
            # Existing QR fingerprinting handles exact repeats. Distinct bags
            # without a shared line and bag identifier must not be merged.
            if not all(prior[k] and incoming[k] for k in ('pdi','bag')):
                continue
        matches.append(event)
    if not matches:
        return None
    unknown=any(e['delta'] is None for e in matches)
    total=sum(e['delta'] or 0 for e in matches)
    conflict=unknown or qty is None or total!=qty
    desc='同订单同料号已有记录（'+('含未知数量' if unknown else str(total)+' 个')+'）'
    message=desc+('，数量或分袋不明确，未新增库存。请核对订单明细、袋号或实物盘点' if conflict
                  else '，按同批处理，不重复增加。若为不同批次请先核对明细号和袋号')
    return {'conflict':conflict,'message':message,'event_ids':[e['id'] for e in matches]}

class Store:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            from projects import SCHEMA
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS items(code TEXT PRIMARY KEY,product TEXT,quantity INTEGER NOT NULL DEFAULT 0 CHECK(quantity>=0),location TEXT NOT NULL DEFAULT '',updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,code TEXT NOT NULL,delta INTEGER,kind TEXT NOT NULL,source_key TEXT UNIQUE NOT NULL,details TEXT NOT NULL,created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS event_code ON events(code);
            CREATE TABLE IF NOT EXISTS imports(id TEXT PRIMARY KEY,filename TEXT NOT NULL,digest TEXT NOT NULL,kind TEXT NOT NULL,state TEXT NOT NULL,payload TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS import_digest ON imports(digest,kind);
            CREATE UNIQUE INDEX IF NOT EXISTS import_digest_unique ON imports(digest,kind);
            '''+SCHEMA)
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=15)
        db.row_factory=sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:db.close()
    def put_product(self,product):
        with self.connect() as db:
            db.execute('UPDATE items SET product=?,updated=? WHERE code=?',(encode(product),now(),product['code']))
    def check_receipt(self,row):
        with self.connect() as db:
            return match_batch(db,row['code'],row['source'],row['quantity'])

    def scan(self,raw,code,origin='扫码'):
        fields={m.group(1).lower():m.group(2).strip().strip('"\'') for m in re.finditer(r'''(?:^|[,{])\s*["']?(\w+)["']?\s*:\s*([^,}]*)(?=[,}])''',raw)}
        qty=None
        value=fields.get('qty','')
        if re.fullmatch(r'\d+',value) and 0<int(value)<=1000000000:qty=int(value)
        identity={k:v for k,v in fields.items() if k!='qty'}
        if not identity:identity={'unidentified':code}
        fingerprint='scan:'+hashlib.sha256(encode(identity).encode()).hexdigest()
        details={'code':code,'order':fields.get('on',''),'pdi':fields.get('pdi',''),'bag':fields.get('cc',''),'model':fields.get('pm',''),'quantity':qty,'origin':origin}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO items(code,updated) VALUES(?,?)',(code,now()))
            old=db.execute('SELECT delta FROM events WHERE source_key=?',(fingerprint,)).fetchone()
            if old:
                return {'registered':True,'duplicate':True,'quantity_added':0,'quantity_conflict':old['delta']!=qty,'code':code}
            match=match_batch(db,code,details,qty,scanning=True)
            if match:
                return {'registered':not match['conflict'],'duplicate':not match['conflict'],
                        'quantity_added':0,'quantity_conflict':match['conflict'],
                        'code':code,'batch_message':match['message']}
            db.execute('INSERT INTO events(code,delta,kind,source_key,details,created) VALUES(?,?,?,?,?,?)',(code,qty,'scan',fingerprint,encode(details),now()))
            if qty is not None:db.execute('UPDATE items SET quantity=quantity+?,updated=? WHERE code=?',(qty,now(),code))
            return {'registered':True,'duplicate':False,'quantity_added':qty,'quantity_conflict':False,'code':code}
    def list_items(self,search='',limit=500):
        with self.connect() as db:
            rows=db.execute("SELECT i.*,(SELECT coalesce(sum(reserved),0) FROM project_lines WHERE code=i.code) reserved,(SELECT count(*) FROM events e WHERE e.code=i.code AND e.delta IS NULL AND e.id>COALESCE((SELECT max(a.id) FROM events a WHERE a.code=i.code AND a.kind='adjust'),0)) pending FROM items i WHERE code LIKE ? OR product LIKE ? OR location LIKE ? ORDER BY updated DESC LIMIT ?",('%'+search+'%','%'+search+'%','%'+search+'%',limit)).fetchall()
            return [self.item_dict(r) for r in rows]
    def item_dict(self,row):
        d=dict(row);d['product']=json.loads(d['product']) if d.get('product') else None
        d['available']=d['quantity']-d['reserved']
        return d
    def item(self,code):
        with self.connect() as db:
            r=db.execute("SELECT i.*,(SELECT coalesce(sum(reserved),0) FROM project_lines WHERE code=i.code) reserved,(SELECT count(*) FROM events e WHERE e.code=i.code AND e.delta IS NULL AND e.id>COALESCE((SELECT max(a.id) FROM events a WHERE a.code=i.code AND a.kind='adjust'),0)) pending FROM items i WHERE code=?",(code,)).fetchone()
            return self.item_dict(r) if r else None
    def events(self,code):
        with self.connect() as db:
            return [{**dict(r),'details':json.loads(r['details'])} for r in db.execute('SELECT * FROM events WHERE code=? ORDER BY id DESC LIMIT 200',(code,))]
    def adjust(self,code,quantity,location,note,expected):
        if isinstance(quantity,bool) or not isinstance(quantity,int) or not 0<=quantity<=1000000000:raise ValueError('盘点数量必须是非负整数')
        if not str(note).strip():raise ValueError('请填写盘点或调整原因')
        import secrets
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT quantity,updated FROM items WHERE code=?',(code,)).fetchone()
            if not row:raise ValueError('物料不存在')
            if expected!=row['updated']:raise ValueError('库存已在其他页面更新，请刷新后再盘点')
            reserved=db.execute('SELECT coalesce(sum(reserved),0) FROM project_lines WHERE code=?',(code,)).fetchone()[0]
            if quantity<reserved:raise ValueError('盘点数量低于项目预留，请先释放预留')
            delta=quantity-row['quantity']
            db.execute('UPDATE items SET quantity=?,location=?,updated=? WHERE code=?',(quantity,str(location)[:100],now(),code))
            db.execute('INSERT INTO events(code,delta,kind,source_key,details,created) VALUES(?,?,?,?,?,?)',(code,delta,'adjust','adjust:'+secrets.token_hex(16),encode({'note':str(note)[:500],'before':row['quantity'],'after':quantity}),now()))
        return self.item(code)
    def save_import(self,ident,filename,digest,kind,payload):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT id FROM imports WHERE digest=? AND kind=? ORDER BY created LIMIT 1',(digest,kind)).fetchone()
            if existing:return existing['id'],True
            db.execute('INSERT INTO imports VALUES(?,?,?,?,?,?,?,?)',(ident,filename,digest,kind,'parsed',encode(payload),now(),now()))
        return ident,False
    def get_import(self,ident):
        with self.connect() as db:
            row=db.execute('SELECT * FROM imports WHERE id=?',(ident,)).fetchone()
            if not row:raise ValueError('导入记录不存在')
            result=dict(row);result['payload']=json.loads(result['payload']);return result
    def list_imports(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT id,filename,kind,state,created,updated FROM imports ORDER BY created DESC LIMIT 50')]
    def update_import(self,ident,payload,state,expected):
        with self.connect() as db:
            updated=next_version(expected)
            changed=db.execute('UPDATE imports SET payload=?,state=?,updated=? WHERE id=? AND updated=?',
                               (encode(payload),state,updated,ident,expected))
            if changed.rowcount!=1:
                raise ValueError('清单版本已变化，请重新打开后再操作')
            return updated

    def receive_import(self,ident,selected,note,confirmed,expected):
        if not confirmed:raise ValueError('请确认选中的物料已经实际到货')
        if not selected or not isinstance(selected,list):raise ValueError('请至少选择一行已审核物料')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            record=db.execute('SELECT * FROM imports WHERE id=?',(ident,)).fetchone()
            if not record:raise ValueError('导入记录不存在')
            if expected!=record['updated']:
                raise ValueError('清单版本已变化，请重新打开后再入库')
            if record['kind']!='lcsc':raise ValueError('BOM 是需求清单，请通过扫码或到货清单登记现货')
            if record['state'] not in ('reviewed','approved','received'):raise ValueError('请先完成资料审核')
            payload=json.loads(record['payload']);rows={r['id']:r for r in payload['rows']}
            chosen=[]
            for row_id in set(selected):
                if row_id not in rows:raise ValueError('选择了不存在的行')
                row=rows[row_id]
                if row.get('excluded') or not row.get('product') or any(x['level']=='error' for x in row.get('issues',[])):
                    raise ValueError('存在未解决错误，不能入库：'+str(row.get('source_row')))
                if not row.get('approved'):raise ValueError('请先对选中行进行人工审核确认')
                if any(x['level'] in ('warning','manual') for x in row.get('issues',[])) and not str(note or row.get('approval_note','')).strip():raise ValueError('选中行仍有提示，请填写人工审核说明')
                qty=row.get('quantity')
                if not isinstance(qty,int) or qty<=0:raise ValueError('入库数量无效')
                if not row.get('received') and parse_quantity(row['source'].get('quantity'))!=qty:
                    raise ValueError('原始数量格式异常，请修正并重新审核')
                chosen.append(row)
            added=0;duplicates=0;matched=0
            for row in chosen:
                key='import:'+record['digest']+':'+row['id']
                if row.get('received') or db.execute('SELECT 1 FROM events WHERE source_key=?',(key,)).fetchone():duplicates+=1;continue
                product=row['product'];code=product['code'];qty=row['quantity']
                match=match_batch(db,code,row['source'],qty)
                if match:
                    if match['conflict']:
                        raise ValueError(code+' '+match['message'])
                    row['matched_events']=match['event_ids']
                    row['received']=True
                    matched+=1
                    duplicates+=1
                    continue
                db.execute('INSERT INTO items(code,product,quantity,updated) VALUES(?,?,?,?) ON CONFLICT(code) DO UPDATE SET product=excluded.product,quantity=items.quantity+excluded.quantity,updated=excluded.updated',(code,encode(product),qty,now()))
                db.execute('INSERT INTO events(code,delta,kind,source_key,details,created) VALUES(?,?,?,?,?,?)',(code,qty,'import',key,encode({'file':record['filename'],'row':row['source_row'],**batch_fields(row['source']),'note':note or row.get('approval_note','')}),now()))
                row['received']=True;added+=1
            db.execute('UPDATE imports SET state=?,payload=?,updated=? WHERE id=?',('received',encode(payload),next_version(expected),ident))
            return {'added_rows':added,'duplicate_rows':duplicates,'matched_rows':matched}
