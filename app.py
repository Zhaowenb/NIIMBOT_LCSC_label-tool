import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'vendor'))
sys.path.insert(0, str(ROOT / 'vendor-wechat'))
import base64
import io
import json
import re
import secrets
import socket
import threading
import time
import urllib.request
import hashlib
import os
from inventory import Store, now
import import_review
import projects
import backup
from flask import Flask, request, jsonify, send_from_directory, abort
import qrcode
from printing import preview_page, print_raster, print_sheet, probe, ports
from label_format import normalize, SCHEMA

app = Flask(__name__, static_folder='static')
app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024
DATA = Path(os.environ.get('B1_DATA_DIR',str(ROOT/'data'))); DATA.mkdir(parents=True,exist_ok=True)
if sys.stdout is None: sys.stdout=open(DATA/'server.log','a',encoding='utf-8',buffering=1)
if sys.stderr is None: sys.stderr=open(DATA/'server-error.log','a',encoding='utf-8',buffering=1)
TOKEN_FILE = DATA/'pairing.key'
if not TOKEN_FILE.exists(): TOKEN_FILE.write_text(secrets.token_urlsafe(24), encoding='ascii')
TOKEN = TOKEN_FILE.read_text(encoding='ascii').strip()
BACKUP_ERROR=''
if __name__=='__main__':
    try:
        backup.startup(DATA)
    except Exception as exc:
        BACKUP_ERROR='自动备份失败：'+str(exc)
        print(BACKUP_ERROR,file=sys.stderr)
STORE=Store(DATA/'inventory.sqlite3')
AUDIT_JOBS={}
AUDIT_LOCK=threading.Lock()
SETTINGS = {'density': 3, 'font': 22, 'offset_x': 0, 'offset_y': 0, 'port': ''}
if (DATA/'settings.json').exists(): SETTINGS.update(json.loads((DATA/'settings.json').read_text(encoding='utf-8')))
LOCK = threading.Lock()
JOBS = {}; LAST_PRINT = {'signature': '', 'time': 0}
NETWORK_CACHE = {'time':0, 'items':[]}

def lan_addresses():
    if time.monotonic()-NETWORK_CACHE['time'] < 20: return NETWORK_CACHE['items']
    import subprocess, ipaddress
    items=[]
    if sys.platform=='win32':
        try:
            script='[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-NetIPAddress -AddressFamily IPv4 | Select-Object IPAddress,InterfaceAlias | ConvertTo-Json -Compress'
            r=subprocess.run(['powershell.exe','-NoProfile','-Command',script],capture_output=True,encoding='utf-8',timeout=8,creationflags=0x08000000)
            rows=json.loads(r.stdout)
            if isinstance(rows,dict): rows=[rows]
            for row in rows:
                addr=row['IPAddress'];ip=ipaddress.ip_address(addr)
                if any(ip in ipaddress.ip_network(net) for net in ('192.168.0.0/16','10.0.0.0/8','172.16.0.0/12')):
                    items.append({'address':addr,'interface':row['InterfaceAlias']})
            items.sort(key=lambda x: 0 if any(k in x['interface'].lower() for k in ('wlan','wi-fi','无线')) else 1)
        except (OSError,ValueError,subprocess.TimeoutExpired): pass
    if not items:
        for addr in socket.gethostbyname_ex(socket.gethostname())[2]:
            if addr.startswith(('192.168.','10.')):items.append({'address':addr,'interface':'局域网'})
    NETWORK_CACHE.update(time=time.monotonic(),items=items)
    return items

def local_ip():
    lan=lan_addresses()
    if lan: return lan[0]['address']
    # Prefer real RFC1918 LAN addresses over VPN benchmark adapters (198.18/15).
    import ipaddress
    candidates = socket.gethostbyname_ex(socket.gethostname())[2]
    for addr in candidates:
        if any(ipaddress.ip_address(addr) in ipaddress.ip_network(net) for net in ('192.168.0.0/16','10.0.0.0/8','172.16.0.0/12')):
            return addr
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80)); return s.getsockname()[0]
    except OSError: return socket.gethostbyname(socket.gethostname())
    finally: s.close()

def parse_code(raw):
    raw = str(raw).strip()
    if re.fullmatch(r'C\d+', raw, re.I): return raw.upper()
    m = re.search(r'(?:^|[,{])\s*[\"\']?pc[\"\']?\s*:\s*[\"\']?(C\d+)[\"\']?\s*(?=[,}])', raw, re.I)
    if not m: raise ValueError('二维码内没有有效的立创 pc 料号；也可直接输入 C 编号')
    return m.group(1).upper()

def lookup(code):
    if not re.fullmatch(r'C\d+',code):raise ValueError('无效的立创编号')
    cache = DATA/(code+'.json')
    if cache.exists():
        cached=json.loads(cache.read_text(encoding='utf-8'))
        if cached.get('schema') == SCHEMA:
            STORE.put_product(cached)
            return cached
    url = 'https://wmsc.lcsc.com/ftps/wm/product/detail?productCode='+code
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'}), timeout=7) as r:
        data = json.load(r)
    p = data.get('result') or {}
    if data.get('code') != 200 or p.get('productCode') != code:
        raise ValueError('没有查到该料号，请核对或手动填写三行标签')
    result = normalize(p)
    # Only the requested normalized label fields are retained.
    cache.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
    STORE.put_product(result)
    return result

@app.before_request
def auth():
    if request.path.startswith('/api/'):
        if not secrets.compare_digest(request.headers.get('X-Pairing-Key', ''), TOKEN): abort(403)
        photo=request.path=='/api/decode' and request.mimetype=='application/octet-stream'
        if request.method == 'POST' and not request.is_json and not photo: abort(415)

@app.errorhandler(Exception)
def error(e):
    from werkzeug.exceptions import HTTPException
    return jsonify(error=str(e)), e.code if isinstance(e, HTTPException) else 400

@app.after_request
def no_stale_frontend(response):
    if request.path=='/' or request.path.endswith(('app.js','manage.js','projects.js','manage.css')):
        response.headers['Cache-Control']='no-store'
    return response

@app.get('/')
def index(): return send_from_directory(ROOT/'static','index.html')

@app.get('/api/status')
def status():
    port=request.environ.get('SERVER_PORT','8765')
    url=f'http://{local_ip()}:{port}/?key={TOKEN}'
    b=io.BytesIO();qrcode.make(url).save(b,format='PNG')
    links=[{'url':f'http://{x["address"]}:{port}/?key={TOKEN}', 'interface':x['interface']} for x in lan_addresses()]
    return jsonify(ports=ports(),settings=SETTINGS,paper='T25×15/2L2R-920',phone_url=url,phone_links=links,pair_qr=base64.b64encode(b.getvalue()).decode())

@app.post('/api/probe')
def printer_probe():
    if not LOCK.acquire(blocking=False): raise ValueError('打印机正在使用')
    try: return jsonify(probe(SETTINGS.get('port') or None))
    finally: LOCK.release()

@app.post('/api/lookup')
def lookup_api():
    raw=str(request.json.get('raw',''))
    code=parse_code(raw)
    receipt=STORE.scan(raw,code) if re.search(r'\bpc[\"\']?\s*:',raw,re.I) else None
    result=lookup(code)
    return jsonify({**result,'receipt':receipt})

@app.post('/api/scan')
def scan_api():
    raw=str(request.json.get('raw',''))
    code=parse_code(raw)
    receipt=STORE.scan(raw,code)
    # Scans are durable even if supplier lookup is temporarily unavailable.
    return jsonify(receipt)

@app.post('/api/decode')
def decode_photo():
    from photo_decode import decode
    if request.mimetype=='application/octet-stream':
        data=request.get_data(cache=False)
    else:
        raw=request.json.get('image','')
        if not isinstance(raw,str): raise ValueError('图片格式错误')
        data=base64.b64decode(raw.split(',',1)[-1],validate=True)
    def supported(text):
        try:
            parse_code(text)
            return True
        except ValueError:
            return False
    started=time.monotonic()
    results=decode(data,accept=supported)
    elapsed=round((time.monotonic()-started)*1000)
    valid=[]
    for text in results:
        try:
            code=parse_code(text)
            if text not in [x['raw'] for x in valid]: valid.append({'code':code,'raw':text})
        except ValueError: pass
    if not valid:
        # Keep only the most recent failed sample on this PC for diagnosis.
        # Never sent to a third party, and never treated as product data.
        (DATA/'last-failed-scan.image').write_bytes(data)
        diagnostic={'time':time.time(),'decoded_count':len(results),'reason':'unrecognized_payload' if results else 'no_code','text_prefixes':[s[:120] for s in results]}
        (DATA/'last-failed-scan.json').write_text(json.dumps(diagnostic,ensure_ascii=False),encoding='utf-8')
        if results: raise ValueError('已识别到二维码，但内容不是支持的立创料号格式，请换成器件袋上的商品二维码')
        raise ValueError('照片中的二维码未解出。已尝试原图、局部定位和增强；请让二维码占画面约一半，并避开反光。')
    if len(valid)>1: raise ValueError('照片中有多个不同的立创二维码，请一次拍一袋')
    valid[0]['decode_ms']=elapsed
    valid[0]['receipt']=STORE.scan(valid[0]['raw'],valid[0]['code'])
    return jsonify(valid[0])

@app.get('/api/inventory')
def inventory_list():
    items=STORE.list_items(str(request.args.get('search',''))[:200])
    return jsonify(items=items)

@app.get('/api/inventory/<code>')
def inventory_detail(code):
    item=STORE.item(parse_code(code))
    if item is None:abort(404)
    return jsonify(item=item,events=STORE.events(code))

@app.post('/api/inventory/<code>/adjust')
def inventory_adjust(code):
    b=request.json
    return jsonify(STORE.adjust(parse_code(code),b.get('quantity'),b.get('location',''),b.get('note',''),b.get('expected_updated')))

@app.get('/api/backups')
def backup_list():
    files=sorted((DATA/'backups').glob('b1-*.zip'),key=lambda f:f.stat().st_mtime,reverse=True)
    return jsonify(files=[f.name for f in files[:10]],warning=BACKUP_ERROR)

@app.post('/api/backups')
def backup_create():
    global BACKUP_ERROR
    path=backup.create(DATA)
    BACKUP_ERROR=''
    return jsonify(filename=path.name)

@app.get('/api/projects')
def project_list():
    return jsonify(projects=projects.listing(STORE))

@app.post('/api/projects')
def project_create():
    return jsonify(projects.detail(STORE,projects.create(STORE,request.json)))

@app.get('/api/projects/<ident>')
def project_detail(ident):
    return jsonify(projects.detail(STORE,ident))

@app.post('/api/projects/<ident>/move')
def project_move(ident):
    projects.move(STORE,ident,request.json)
    return jsonify(projects.detail(STORE,ident))

@app.post('/api/inventory/<code>/out')
def stock_out(code):
    return jsonify(project=projects.direct(STORE,parse_code(code),request.json))

@app.get('/api/imports')
def import_list():return jsonify(imports=STORE.list_imports())

@app.post('/api/imports')
def import_upload():
    b=request.json;kind=b.get('kind')
    if kind not in ('lcsc','bom'):raise ValueError('请选择立创清单或 EasyEDA BOM')
    filename=Path(str(b.get('filename',''))).name[:200]
    if Path(filename).suffix.lower() not in ('.csv','.tsv','.xlsx','.xls'):raise ValueError('支持 XLSX、XLS、CSV、TSV')
    data=base64.b64decode(str(b.get('data','')).split(',')[-1],validate=True)
    book=import_review.sheets(data,filename)
    payload=import_review.parse(book,kind)
    digest=hashlib.sha256(data).hexdigest();ident=secrets.token_hex(12)
    ident,duplicate=STORE.save_import(ident,filename,digest,kind,payload)
    if not duplicate:
        folder=DATA/'imports';folder.mkdir(exist_ok=True)
        (folder/(ident+'.source')).write_bytes(data)
    return jsonify(record=STORE.get_import(ident),duplicate=duplicate)

@app.get('/api/imports/<ident>')
def import_detail(ident):
    record=STORE.get_import(ident)
    if record['state']=='reviewing':
        running=next((j for j in AUDIT_JOBS.values() if j.get('import_id')==ident and j['status']=='running'),None)
        if running:record['audit_progress']=running
        else:
            record['payload']['interrupted']='上次审核因服务重启或中断而未完成，请重新执行'
            STORE.update_import(ident,record['payload'],'parsed',record['updated']);record=STORE.get_import(ident)
    return jsonify(record)

def mutable_import(ident,allow_received=False):
    record=STORE.get_import(ident)
    expected=(request.get_json(silent=True) or {}).get('expected_updated')
    if expected!=record['updated']:raise ValueError('此清单已在其他页面更新，请重新打开后再操作')
    if record['state']=='reviewing':raise ValueError('正在审核，请等待完成')
    if not allow_received and any(r.get('received') for r in record['payload']['rows']):raise ValueError('该清单已有入库记录，不能重新映射整表；未入库行仍可单独修正')
    return record

@app.post('/api/imports/<ident>/mapping')
def remap_import(ident):
    record=mutable_import(ident);b=request.json
    source=(DATA/'imports'/(ident+'.source')).read_bytes()
    payload=import_review.parse(import_review.sheets(source,record['filename']),record['kind'],b.get('sheet'),b.get('mapping'),b.get('header_row'))
    STORE.update_import(ident,payload,'parsed',record['updated'])
    return jsonify(STORE.get_import(ident))

@app.post('/api/imports/<ident>/row')
def edit_import_row(ident):
    record=mutable_import(ident,True);payload=record['payload'];b=request.json
    row=next((r for r in payload['rows'] if r['id']==b.get('id')),None)
    if row is None:raise ValueError('行不存在')
    if row.get('received'):raise ValueError('该行已入库，原审核内容已锁定，请用库存盘点调整实物数量')
    for field,value in b.get('source',{}).items():
        if field in import_review.ALIASES:row['source'][field]=str(value)[:500]
    row['code']=row['source'].get('code','').upper()
    row['quantity']=import_review.quantity(row['source'].get('quantity',''))
    row['refs']=import_review.references(row['source'].get('refs',''))
    row['inferred_quantity']=False
    row['excluded']=b.get('excluded') is True
    # Any edit invalidates the entire review, including repeated refs/stock allocation.
    import_review.invalidate_review(payload)
    STORE.update_import(ident,payload,'parsed',record['updated'])
    return jsonify(STORE.get_import(ident))

@app.post('/api/imports/<ident>/review')
def audit_import(ident):
    record=mutable_import(ident,True);b=request.json
    boards=b.get('board_count',1)
    if isinstance(boards,bool) or not isinstance(boards,int) or not 1<=boards<=10000:raise ValueError('制作套数应为 1 到 10000 的整数')
    if not AUDIT_LOCK.acquire(blocking=False):raise ValueError('已有审核任务正在进行，请稍后再试')
    job_id=secrets.token_hex(12);payload=record['payload'];payload['board_count']=boards
    import_review.invalidate_review(payload)
    AUDIT_JOBS[job_id]={'status':'running','done':0,'total':len(payload['rows']),'import_id':ident}
    try:
        version=STORE.update_import(ident,payload,'reviewing',record['updated'])
    except Exception:
        AUDIT_JOBS.pop(job_id,None)
        AUDIT_LOCK.release()
        raise
    def run():
        try:
            result=import_review.review(payload,record['kind'],lookup,STORE,lambda i,n:AUDIT_JOBS[job_id].update(done=i,total=n))
            result['reviewed_at']=now();STORE.update_import(ident,result,'reviewed',version)
            AUDIT_JOBS[job_id]['status']='completed'
        except Exception as e:
            try:
                STORE.update_import(ident,payload,'parsed',version)
            finally:
                AUDIT_JOBS[job_id].update(status='error',error=str(e))
        finally:AUDIT_LOCK.release()
    threading.Thread(target=run,daemon=True).start()
    return jsonify(id=job_id)

@app.get('/api/audits/<ident>')
def audit_job(ident):return jsonify(AUDIT_JOBS.get(ident,{'status':'missing'}))

@app.post('/api/imports/<ident>/approve')
def approve_import(ident):
    record=mutable_import(ident,True)
    if record['state'] not in ('reviewed','approved','received'):raise ValueError('请先执行资料审核')
    b=request.json;selected=b.get('rows',[]);note=str(b.get('note','')).strip()[:1000]
    chosen=[r for r in record['payload']['rows'] if r['id'] in selected]
    if not chosen:raise ValueError('请先选择要确认的行')
    for row in chosen:
        if row.get('received'):raise ValueError('已入库行的确认记录不能修改')
        if row.get('excluded') or any(x['level']=='error' for x in row.get('issues',[])):raise ValueError('含错误或排除行，不能审核通过')
        if any(x['level'] in ('manual','warning') for x in row.get('issues',[])) and not note:raise ValueError('有提示或待人工检查项，请填写核对结论')
    for row in chosen:row.update(approved=True,approved_at=now(),approval_note=note)
    STORE.update_import(ident,record['payload'],'approved',record['updated'])
    return jsonify(STORE.get_import(ident))

@app.post('/api/imports/<ident>/receive')
def receive_import(ident):
    b=request.json
    return jsonify(STORE.receive_import(ident,b.get('rows',[]),str(b.get('note',''))[:1000],b.get('confirmed') is True,b.get('expected_updated')))

@app.post('/api/imports/<ident>/compare')
def compare_import_part(ident):
    record=STORE.get_import(ident);b=request.json
    row=next((r for r in record['payload']['rows'] if r['id']==b.get('row')),None)
    if not row or not row.get('product'):raise ValueError('请先完成该行的商品资料审核')
    candidate=lookup(parse_code(str(b.get('candidate',''))))
    return jsonify(import_review.compare_alternative(row['product'],candidate))

@app.post('/api/preview')
def preview():
    snapshot=dict(SETTINGS)
    im=preview_page(request.json.get('labels'),snapshot,request.json.get('calibration') is True); b=io.BytesIO();im.save(b,format='PNG')
    return jsonify(settings=snapshot,image=base64.b64encode(b.getvalue()).decode())

@app.post('/api/settings')
def settings():
    global SETTINGS
    updated=dict(SETTINGS)
    b=request.json
    for k,lo,hi in [('density',1,5),('font',14,26),('offset_x',-3,3),('offset_y',-3,3)]:
        v=float(b.get(k,SETTINGS[k]))
        if not lo <= v <= hi: raise ValueError('设置超出范围：'+k)
        updated[k]=int(v) if k in ('density','font') else round(v*8)/8
    port=str(b.get('port',SETTINGS['port']))
    if port and port not in [p['port'] for p in ports()]: raise ValueError('串口不存在')
    updated['port']=port
    (DATA/'settings.json').write_text(json.dumps(updated),encoding='utf-8')
    SETTINGS=updated
    return jsonify(SETTINGS)

@app.post('/api/print')
def print_api():
    calibration=request.json.get('calibration') is True
    labels=None if calibration else request.json.get('labels')
    snapshot=dict(SETTINGS)
    if request.json.get('settings')!=snapshot:
        raise ValueError('打印设置已经变化，请重新预览后打印')
    print_raster(labels,snapshot,calibration)
    signature=json.dumps([calibration,labels,snapshot],sort_keys=True)
    if LAST_PRINT['signature']==signature and time.monotonic()-LAST_PRINT['time']<8:
        raise ValueError('刚刚已提交相同标签，请等待 8 秒后再重打')
    if not LOCK.acquire(blocking=False): raise ValueError('打印机正在处理上一组标签')
    ident=secrets.token_hex(8);JOBS[ident]={'status':'printing'}
    LAST_PRINT.update(signature=signature,time=time.monotonic())
    def run():
        try: JOBS[ident]=print_sheet(labels,snapshot,calibration)
        except Exception as e: JOBS[ident]={'status':'error','error':str(e)}
        finally: LOCK.release()
    threading.Thread(target=run,daemon=True).start()
    return jsonify(id=ident)

@app.get('/api/jobs/<ident>')
def job(ident): return jsonify(JOBS.get(ident,{'status':'missing'}))

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--no-open',action='store_true');parser.add_argument('--port',type=int,default=8765);parser.add_argument('--host',default='0.0.0.0');args=parser.parse_args()
    url=f'http://127.0.0.1:{args.port}/?key={TOKEN}'
    (DATA/'connection.json').write_text(json.dumps({'desktop':url,'phone':f'http://{local_ip()}:{args.port}/?key={TOKEN}'}),encoding='utf-8')
    if not args.no_open:
        import webbrowser
        threading.Timer(1.5,lambda:webbrowser.open(url)).start()
    print('B1 label tool: http://127.0.0.1:8765',flush=True)
    app.run(host=args.host,port=args.port,threaded=True,use_reloader=False)
