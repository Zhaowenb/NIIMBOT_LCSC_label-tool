"""Transactional project allocations. Held = issued - returned - lost."""
import json
import secrets
from collections import Counter

from inventory import now, encode, next_version


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
 id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, bom_id TEXT, filename TEXT,
 boards INTEGER, created TEXT NOT NULL, updated TEXT NOT NULL, closed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS project_lines(
 project TEXT NOT NULL, code TEXT NOT NULL, required INTEGER NOT NULL CHECK(required>0),
 reserved INTEGER NOT NULL DEFAULT 0 CHECK(reserved>=0),
 issued INTEGER NOT NULL DEFAULT 0, returned INTEGER NOT NULL DEFAULT 0,
 lost INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(project, code),
 CHECK(issued>=returned+lost AND issued-returned-lost+reserved<=required));
CREATE INDEX IF NOT EXISTS allocated ON project_lines(code,reserved);
CREATE TABLE IF NOT EXISTS project_log(
 id INTEGER PRIMARY KEY, project TEXT NOT NULL, action TEXT NOT NULL,
 quantities TEXT NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS project_history ON project_log(project,id);
"""


def positive(value):
    if type(value) is not int or not 1 <= value <= 10**9:
        raise ValueError('数量必须为 1 到 10 亿之间的整数')
    return value


def description(body, required=False):
    note=body.get('note','')
    if not isinstance(note,str) or len(note)>500 or (required and not note.strip()):
        raise ValueError('请填写操作说明，最多 500 字')
    return note.strip()


def new_project(db,name,totals,bom=None,boards=None):
    if not isinstance(name,str) or not 1<=len(name.strip())<=100:
        raise ValueError('请填写项目名称，最多 100 字')
    name=name.strip()
    if db.execute('SELECT 1 FROM projects WHERE name=?',(name,)).fetchone():
        raise ValueError('项目名称已存在，请打开已有项目或使用新的批次名称')
    ident=secrets.token_hex(12)
    stamp=now()
    db.execute('INSERT INTO projects(id,name,bom_id,filename,boards,created,updated) VALUES(?,?,?,?,?,?,?)',
               (ident,name,bom and bom['id'],bom and bom['filename'],boards,stamp,stamp))
    db.executemany('INSERT INTO project_lines(project,code,required) VALUES(?,?,?)',
                   [(ident,code,n) for code,n in totals.items()])
    db.execute('INSERT INTO project_log(project,action,quantities,note,created) VALUES(?,?,?,?,?)',
               (ident,'create',encode(totals),bom['filename'] if bom else '单料出库',stamp))
    return ident


def create(store,body):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        bom=db.execute('SELECT * FROM imports WHERE id=?',(body.get('bom_id'),)).fetchone()
        if not bom or bom['kind']!='bom' or bom['state']!='approved':
            raise ValueError('请先完成人工确认 BOM')
        if body.get('expected_updated')!=bom['updated']:
            raise ValueError('BOM 已变更，请重新打开')
        payload=json.loads(bom['payload'])
        totals=Counter()
        for row in payload['rows']:
            if row['excluded']:
                continue
            if not row.get('approved') or row.get('status') not in ('pass','review'):
                raise ValueError('请确认全部未排除的 BOM 行')
            totals[row['code']]+=positive(row['quantity'])*payload['board_count']
        if not totals:
            raise ValueError('没有可领料的 BOM 行')
        return new_project(db,body.get('name'),totals,bom,payload['board_count'])


def listing(store):
    with store.connect() as db:
        return [dict(r) for r in db.execute('SELECT * FROM projects ORDER BY closed,updated DESC')]


def lines(db,ident):
    rows=db.execute("""
        SELECT l.*,COALESCE(i.quantity,0) stock,COALESCE(i.location,'') location,
        (SELECT sum(reserved) FROM project_lines WHERE code=l.code) allocated
        FROM project_lines l LEFT JOIN items i ON l.code=i.code
        WHERE l.project=? ORDER BY l.code""",(ident,))
    result={}
    for row in rows:
        held=row['issued']-row['returned']-row['lost']
        available=row['stock']-row['allocated']
        result[row['code']]=dict(row,held=held,available=available,
            shortage=max(0,row['required']-held-row['reserved']-available))
    return result


def detail(store,ident):
    with store.connect() as db:
        db.execute('BEGIN')
        row=db.execute('SELECT * FROM projects WHERE id=?',(ident,)).fetchone()
        if not row:
            raise ValueError('项目不存在')
        history=db.execute('SELECT * FROM project_log WHERE project=? ORDER BY id DESC',(ident,))
        return dict(row,lines=list(lines(db,ident).values()),
                    history=[dict(r,quantities=json.loads(r['quantities'])) for r in history])


def ledger(db,code,delta,action,quantity,name,ident,note,stamp):
    item=db.execute('SELECT updated FROM items WHERE code=?',(code,)).fetchone()
    if not item:
        raise ValueError(code+' 尚未入库')
    db.execute('UPDATE items SET quantity=quantity+?,updated=? WHERE code=?',
               (delta,next_version(item['updated']),code))
    details=encode(dict(project=ident,name=name,quantity=quantity,note=note))
    db.execute('INSERT INTO events(code,delta,kind,source_key,details,created) VALUES(?,?,?,?,?,?)',
               (code,delta,action,'move:'+secrets.token_hex(16),details,stamp))


def apply(db,project,action,quantities,note):
    ident=project['id']
    current=lines(db,ident)
    stamp=next_version(project['updated'])
    if action=='close':
        quantities={code:r['reserved'] for code,r in current.items() if r['reserved']}
    elif not isinstance(quantities,dict) or not quantities:
        raise ValueError('请至少填写一种物料的数量')
    for code,n in quantities.items():
        positive(n)
        if code not in current:
            raise ValueError('物料不在该项目中')
        row=current[code]
        reserved=row['reserved']
        issued,returned,lost=row['issued'],row['returned'],row['lost']
        remaining=row['required']-row['held']
        delta=0
        if action=='reserve':
            if n>min(row['available'],remaining-reserved):
                raise ValueError(code+' 超过可用库存或待预留需求')
            reserved+=n
        elif action in ('release','close'):
            if n>reserved:
                raise ValueError(code+' 超过本项目预留量')
            reserved-=n
        elif action=='issue':
            if n>min(row['available']+reserved,remaining):
                raise ValueError(code+' 超过可领库存或剩余需求')
            reserved=max(0,reserved-n)
            issued+=n
            delta=-n
        elif action in ('return','loss'):
            if n>row['held']:
                raise ValueError(code+' 超过项目现持数量')
            if action=='return':
                returned+=n
                delta=n
            else:
                lost+=n
        else:
            raise ValueError('不支持的操作')
        db.execute('UPDATE project_lines SET reserved=?,issued=?,returned=?,lost=? WHERE project=? AND code=?',
                   (reserved,issued,returned,lost,ident,code))
        ledger(db,code,delta,'release' if action=='close' else action,n,
               project['name'],ident,note,stamp)
    db.execute('UPDATE projects SET updated=?,closed=? WHERE id=?',(stamp,int(action=='close'),ident))
    db.execute('INSERT INTO project_log(project,action,quantities,note,created) VALUES(?,?,?,?,?)',
               (ident,action,encode(quantities),note,stamp))


def move(store,ident,body):
    action=body.get('action')
    note=description(body,action in ('loss','close'))
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project=db.execute('SELECT * FROM projects WHERE id=?',(ident,)).fetchone()
        if not project or project['closed']:
            raise ValueError('项目不存在或已经结项')
        if body.get('expected_updated')!=project['updated']:
            raise ValueError('项目已更新，请刷新后核对')
        apply(db,project,action,body.get('quantities'),note)


def direct(store,code,body):
    """Warehouse losses affect on-hand stock. An ad hoc issue creates a returnable project."""
    n=positive(body.get('quantity'))
    note=description(body,True)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        item=db.execute('SELECT * FROM items WHERE code=?',(code,)).fetchone()
        if not item or body.get('expected_updated')!=item['updated']:
            raise ValueError('库存已变更，请刷新后核对')
        if body.get('action')=='issue':
            ident=new_project(db,body.get('name'),{code:n})
            project=db.execute('SELECT * FROM projects WHERE id=?',(ident,)).fetchone()
            apply(db,project,'issue',{code:n},note)
            return ident
        if body.get('action')!='warehouse_loss':
            raise ValueError('不支持的库存操作')
        reserved=db.execute('SELECT coalesce(sum(reserved),0) FROM project_lines WHERE code=?',(code,)).fetchone()[0]
        if n>item['quantity']-reserved:
            raise ValueError('损耗超过未预留库存，请先核对预留')
        ledger(db,code,-n,'warehouse_loss',n,'',None,note,now())
