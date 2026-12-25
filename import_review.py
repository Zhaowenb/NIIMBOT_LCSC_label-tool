"""Read supplier exports and review BOMs without evaluating spreadsheet code."""
import csv
import io
import re
import zipfile
import unicodedata
from collections import Counter,defaultdict
from decimal import Decimal,InvalidOperation
from html.parser import HTMLParser
from xml.etree import ElementTree

ALIASES={
 'code':['立创编号','立创商城编号','立创商品编号','商品编号','商品编码','物料编码','lcsc','code','lcsc part #','lcsc part number','supplier part','supplier part number','供应商编号','供应商料号','采购编号'],
 'model':['型号','model','商品型号','厂家型号','制造商型号','manufacturer part','manufacturer part number','mpn','part number','器件型号'],
 'package':['封装','商品封装','footprint','package','封装名称'],
 'quantity':['数量','采购数量','购买数量','商品数量','订购数量','订单数量','quantity','qty','用量','数量(pcs)'],
 'refs':['位号','designator','designators','reference','references','refdes','器件位号'],
 'value':['参数','值','value','comment','name','名称','器件名称','商品名称','规格'],
 'order':['订单号','订单编号','order no','order number'],
 'pdi':['pdi','订单明细号','订单行号'], 'bag':['cc','袋号','分包号'],
 'dnp':['dnp','不装','不贴','exclude from bom','exclude bom','排除bom','排除BOM'],
 'resistance':['阻值','resistance'], 'capacitance':['容值','capacitance'], 'inductance':['感值','inductance'],
 'tolerance':['精度','误差','tolerance'], 'voltage':['耐压','额定电压','voltage','voltage rating'],
 'power':['功率','额定功率','power','power(watts)'], 'dielectric':['介质','温度系数','dielectric'],
 'resistor_type':['电阻类型','薄膜厚膜','resistor type'], 'current':['额定电流','current','current rating'],
 'frequency':['频率','frequency'], 'temperature_coefficient':['电阻温漂','temperature coefficient','温漂']}

def key(s):return re.sub(r'[\s_#\-()（）:：./]+','',unicodedata.normalize('NFKC',str(s or ''))).lower()
def text(v):return '' if v is None else str(v).strip()

class TableReader(HTMLParser):
    def __init__(self):super().__init__();self.rows=[];self.row=[];self.cell=None
    def handle_starttag(self,tag,attrs):
        if tag=='tr':self.row=[]
        if tag in ('td','th'):self.cell=[]
    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)
    def handle_endtag(self,tag):
        if tag in ('td','th') and self.cell is not None:self.row.append(''.join(self.cell));self.cell=None
        if tag=='tr' and self.row:self.rows.append(self.row)

def decoded_text(data):
    for encoding in ('utf-8-sig','gb18030','utf-16'):
        try:return data.decode(encoding)
        except UnicodeError:pass
    raise ValueError('无法识别表格编码，请另存为 UTF-8 CSV 或 XLSX')

def sheets(data,filename):
    if len(data)>15*1024*1024:raise ValueError('导入文件最大 15 MB')
    if data.startswith(b'PK'):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist())>100*1024*1024:raise ValueError('解压后的表格过大')
        import openpyxl
        book=openpyxl.load_workbook(io.BytesIO(data),read_only=True,data_only=True)
        try:
            result={}
            for sheet in book.worksheets:
                if (sheet.max_row is not None and sheet.max_row>10002) or (sheet.max_column is not None and sheet.max_column>200):raise ValueError('每个工作表最多 10000 行数据、200 列')
                rows=[]
                for i,row in enumerate(sheet.iter_rows(values_only=True)):
                    if i>=10002 or len(row)>200:raise ValueError('每个工作表最多 10000 行数据、200 列')
                    rows.append(list(row))
                result[sheet.title]=rows
            return result
        finally:book.close()
    if data.startswith(b'\xd0\xcf\x11\xe0'):
        import xlrd
        book=xlrd.open_workbook(file_contents=data,on_demand=True)
        try:
            result={}
            for name in book.sheet_names():
                sheet=book.sheet_by_name(name)
                if sheet.nrows>10002 or sheet.ncols>200:raise ValueError('工作表过大')
                result[name]=[sheet.row_values(i) for i in range(sheet.nrows)]
            return result
        finally:book.release_resources()
    value=decoded_text(data)
    if '<table' in value.lower():
        parser=TableReader();parser.feed(value);return {'Sheet1':parser.rows}
    if '<Workbook' in value or '<ss:Workbook' in value:
        root=ElementTree.fromstring(value);ns={'s':'urn:schemas-microsoft-com:office:spreadsheet'}
        return {sheet.get('{'+ns['s']+'}Name','Sheet'): [[cell.findtext('s:Data',default='',namespaces=ns) for cell in row.findall('s:Cell',ns)] for row in sheet.findall('.//s:Row',ns)] for sheet in root.findall('s:Worksheet',ns)}
    if filename.lower().endswith(('.xls','.xlsx')):raise ValueError('文件不是可识别的 Excel，请在原软件中另存为 XLSX 或 CSV')
    try:dialect=csv.Sniffer().sniff(value[:12000],delimiters=',\t;')
    except csv.Error:dialect=csv.excel_tab if filename.lower().endswith('.tsv') else csv.excel
    rows=list(csv.reader(io.StringIO(value),dialect))
    if len(rows)>10002 or any(len(row)>200 for row in rows):raise ValueError('表格最多 10000 行数据、200 列')
    return {'CSV':rows}

def detect_mapping(headers):
    normalized=[key(x) for x in headers];mapping={}
    for field,aliases in ALIASES.items():
        matches=[i for i,h in enumerate(normalized) if h in {key(a) for a in aliases}]
        if len(matches)==1:mapping[field]=matches[0]
    return mapping

def choose_sheet(book,selected=None):
    if selected:
        if selected not in book:raise ValueError('工作表不存在')
        candidates={selected:book[selected]}
    else:candidates=book
    scored=[]
    for name,rows in candidates.items():
        for i,row in enumerate(rows[:30]):
            mapping=detect_mapping(row);score=len(mapping)+(5 if 'code' in mapping else 0)
            scored.append((score,name,i,mapping))
    if not scored:raise ValueError('表格为空')
    score,name,index,mapping=max(scored,key=lambda v:v[0])
    return name,index,mapping

def quantity(v):
    s=text(v).replace('，', ',')
    # Only accept whole units, with optional standard thousands groups.
    if not re.fullmatch(r'(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.0+)?',s):
        return None
    n=Decimal(s.replace(',',''))
    return int(n) if 0<n<=1000000000 else None

def references(value):
    refs=[]
    value=re.sub(r'([A-Za-z]+\d+)\s*[-~]\s*([A-Za-z]*\d+)',r'\1-\2',text(value))
    for token in re.split(r'[,，;；\s]+',value):
        if not token:continue
        m=re.fullmatch(r'([A-Za-z]+)(\d+)\s*[-~]\s*(?:\1)?(\d+)',token)
        if m and int(m[3])>=int(m[2]) and int(m[3])-int(m[2])<1000:
            refs.extend(m[1].upper()+str(i) for i in range(int(m[2]),int(m[3])+1))
        else:refs.append(token.upper())
    return refs

def parse(book,kind,sheet=None,mapping_override=None,header_row=None):
    name,index,mapping=choose_sheet(book,sheet)
    if header_row is not None:
        index=int(header_row)-1
        if not 0<=index<min(30,len(book[name])):raise ValueError('表头行应在前 30 行')
        mapping=detect_mapping(book[name][index])
    if mapping_override is not None:
        mapping={k:int(v) for k,v in mapping_override.items() if k in ALIASES and v not in ('',None,-1,'-1')}
    headers=[text(x) for x in book[name][index]]
    if any(v<0 or v>=len(headers) for v in mapping.values()):raise ValueError('列映射超出范围')
    if len(mapping.values())!=len(set(mapping.values())):raise ValueError('同一列不能映射到多个字段')
    rows=[]
    for source_index,row in enumerate(book[name][index+1:],start=index+2):
        values={field:text(row[col]) if col<len(row) else '' for field,col in mapping.items()}
        identity_fields=set(mapping)&{'code','model','value','refs'}
        if identity_fields:
            if not any(values.get(k) for k in identity_fields):continue
        elif not any(text(cell) for cell in row):continue
        rawcode=values.get('code','');match=re.fullmatch(r'C\d+',rawcode,re.I)
        code=rawcode.upper() if match else ''
        refs=references(values.get('refs',''))
        qty=quantity(values.get('quantity',''))
        inferred=False
        if qty is None and kind=='bom' and not values.get('quantity') and refs:qty=len(refs);inferred=True
        excluded=values.get('dnp','').strip().lower() in ('1','true','yes','y','x','是','不装','不贴','不安装','dnp')
        rows.append({'id':name+':'+str(source_index),'source_row':source_index,'source_sheet':name,'code':code,'quantity':qty,'inferred_quantity':inferred,'refs':refs,'source':values,'raw_cells':[text(cell) for cell in row],'excluded':excluded,'issues':[]})
    if not rows:raise ValueError('表头后没有可审核的物料行')
    return {'sheet_names':list(book),'sheet':name,'header_row':index+1,'headers':headers,'mapping':mapping,'rows':rows,'board_count':1}

def package(value):
    s=unicodedata.normalize('NFKC',text(value)).upper()
    match=re.search(r'(?<!\d)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)',s)
    return match[1] if match else re.sub(r'[^A-Z0-9]','',s)

def scalar(value,kind):
    s=unicodedata.normalize('NFKC',text(value)).replace('μ','u').replace('µ','u').replace('Ω','ohm')
    s=re.sub(r'^\s*±\s*','',s)
    if kind=='frequency':
        match=re.fullmatch(r'\s*([\d.]+)\s*([kKMGT]?)Hz\s*',s,re.I)
        if not match:return None
        return Decimal(match[1])*{'':Decimal(1),'K':Decimal('1e3'),'M':Decimal('1e6'),'G':Decimal('1e9'),'T':Decimal('1e12')}[match[2].upper()]
    if kind=='temperature_coefficient':
        match=re.search(r'(\d+(?:\.\d+)?)\s*ppm',s,re.I)
        return Decimal(match[1]) if match else None
    # R/K/M embedded decimal notation is only unambiguous for resistors.
    if kind=='resistance':
        s=re.sub(r'^(\d+)([RrKkMm])(\d+)(?=\s|$)',lambda m:m[1]+'.'+m[3]+('' if m[2] in 'Rr' else m[2]),s)
    m=re.match(r'^\s*([+-]?\d+(?:\.\d+)?)\s*([pnumkKMG]?)(ohm|[FfHhVvWwAa%])?(?=\s|$|±)',s)
    if not m:return None
    number=Decimal(m[1]);prefix=m[2];unit=m[3] or ''
    if kind in ('capacitance','inductance') and not unit:return None
    expected={'resistance':'ohm','capacitance':'f','inductance':'h','voltage':'v','power':'w','current':'a','tolerance':'%'}
    if unit and unit.lower()!=expected.get(kind):return None
    scales={'p':Decimal('1e-12'),'n':Decimal('1e-9'),'u':Decimal('1e-6'),'m':Decimal('1e-3'),'k':Decimal('1e3'),'K':Decimal('1e3'),'M':Decimal('1e6'),'G':Decimal('1e9'),'':Decimal(1)}
    return number*scales[prefix]

SPEC_ATTRS={'resistance':['Resistance','阻值'],'capacitance':['Capacitance','容值'],'inductance':['Inductance','感值'],
 'tolerance':['Tolerance','精度'],'voltage':['Voltage Rating','额定电压','Drain to Source Voltage','Voltage - DC Reverse (Vr) (Max)'],'power':['Power(Watts)','Power Rating','功率','Pd - Power Dissipation'],
 'dielectric':['Temperature Coefficient','温度系数'],'resistor_type':['Type','电阻类型'],
 'current':['Current Rating','Rated Current','Current - Continuous Drain(Id)','Current - Rectified'],
 'frequency':['Frequency','频率'],'temperature_coefficient':['Temperature Coefficient','温度系数']}

def attr(product,field):
    values=product.get('attributes',{})
    return next((values[k] for k in SPEC_ATTRS.get(field,[]) if values.get(k)), '')

def issue(row,level,message):row['issues'].append({'level':level,'message':message})

def check_source(row,product):
    source=dict(row['source'])
    inline=source.get('value','')
    if product.get('family') in ('电阻','电容','电感'):
        tolerance=re.search(r'(?:±|\s)(\d+(?:\.\d+)?\s*%)',inline)
        if tolerance and not source.get('tolerance'):source['tolerance']=tolerance[1]
        for field,unit in [('voltage','V'),('power','W')]:
            match=re.search(r'(?<![A-Za-z0-9])(\d+(?:\.\d+)?\s*[munpkKM]?'+unit+r')(?=\s|$)',inline)
            if match and not source.get(field):source[field]=match[1]
        kind=re.search(r'薄膜|厚膜|thin\s*film|thick\s*film',inline,re.I)
        if kind and product.get('family')=='电阻' and not source.get('resistor_type'):
            source['resistor_type']={'thinfilm':'薄膜','thickfilm':'厚膜'}.get(key(kind[0]),kind[0])
        dielectric=re.search(r'\b(C0G|NP0|X7R|X5R|Y5V|X7S|X6S)\b',inline,re.I)
        if dielectric and product.get('family')=='电容' and not source.get('dielectric'):source['dielectric']=dielectric[0].upper()
    if source.get('model') and key(source['model'])!=key(product.get('model')):issue(row,'error','型号与立创料号对应型号不一致：'+source['model']+' / '+product.get('model',''))
    if source.get('package'):
        if package(source['package'])!=package(product.get('package')):issue(row,'error','封装不一致：'+source['package']+' / '+product.get('package',''))
    elif not product.get('package'):issue(row,'manual','缺少封装资料，需要核对数据手册')
    for field in SPEC_ATTRS:
        supplied=source.get(field,'')
        # A plain passive value may be exported under Name/Value/Comment.
        if not supplied and field in ('resistance','capacitance','inductance') and attr(product,field):
            supplied=source.get('value','')
        if not supplied:continue
        actual=attr(product,field)
        if field in ('dielectric','resistor_type'):
            a=key(supplied).replace('电阻','').replace('thinfilmresistor','薄膜').replace('thickfilmresistor','厚膜')
            b=key(actual).replace('电阻','').replace('thinfilmresistor','薄膜').replace('thickfilmresistor','厚膜')
            if not actual:issue(row,'manual',field+' 的商城资料缺失')
            elif a!=b:issue(row,'error','类型或介质不一致：'+supplied+' / '+actual)
            continue
        left=scalar(supplied,field);right=scalar(actual,field)
        if left is None:
            issue(row,'manual','无法自动比较参数：'+field+'='+supplied)
        elif right is None:issue(row,'manual','商城缺少可比较参数：'+field)
        elif left!=right:issue(row,'error','参数不一致：'+field+' '+supplied+' / '+actual)

def compare_alternative(target,candidate):
    checks=[]
    def add(name,state,required,offered):checks.append({'field':name,'state':state,'required':str(required),'candidate':str(offered)})
    add('类别','pass' if target.get('family')==candidate.get('family') else 'fail',target.get('family'),candidate.get('family'))
    if target.get('category') and candidate.get('category'):
        add('元件细分类','pass' if key(target['category'])==key(candidate['category']) else 'fail',target['category'],candidate['category'])
    a,b=package(target.get('package')),package(candidate.get('package'))
    add('封装','pass' if a and a==b else ('manual' if not a or not b else 'fail'),target.get('package'),candidate.get('package'))
    family=target.get('family')
    if family in ('电阻','电容','电感'):
        value={'电阻':'resistance','电容':'capacitance','电感':'inductance'}[family]
        fields=[(value,'equal'),('tolerance','lower')]
        if family=='电阻':fields += [('power','higher'),('resistor_type','text'),('voltage','higher'),('temperature_coefficient','lower')]
        if family=='电容':fields += [('voltage','higher'),('dielectric','text')]
        if family=='电感':add('额定电流/饱和电流','manual','需要数据手册及工作电流','不能仅凭感值判断')
        for field,rule in fields:
            required,offered=attr(target,field),attr(candidate,field)
            if rule=='text':
                state='manual' if not required or not offered else ('pass' if key(required)==key(offered) else 'fail')
            else:
                x,y=scalar(required,field),scalar(offered,field)
                state='manual' if x is None or y is None else ('pass' if (x==y if rule=='equal' else y<=x if rule=='lower' else y>=x) else 'fail')
            add(field,state,required,offered)
    else:
        add('型号','pass' if target.get('model')==candidate.get('model') else 'manual',target.get('model'),candidate.get('model'))
        add('引脚与功能','manual','需核对引脚定义、后缀、供电和功能','仅型号/封装不足以判断')
    add('电路适用性','manual','实际工作条件及数据手册','需人工确认，不自动替换')
    rejected=any(x['state']=='fail' for x in checks)
    return {'code':candidate['code'],'model':candidate.get('model',''),'lines':candidate.get('lines',[]),'checks':checks,'state':'不匹配' if rejected else '参数初筛可比，待人工确认','rejected':rejected,'datasheet':candidate.get('datasheet','')}

def invalidate_review(payload):
    for field in ('reviewed_at','summary','shortage_total','interrupted'):
        payload.pop(field,None)
    for row in payload['rows']:
        if row.get('received'):
            continue
        if not row.get('inferred_quantity'):
            row['quantity']=quantity(row['source'].get('quantity'))
        for field in ('approved','approved_at','approval_note','status','stock','available',
                      'required','total_required','shortage','product','alternatives'):
            row.pop(field,None)
        row['issues']=[]

def review(payload,kind,lookup,store,progress=lambda i,n:None):
    invalidate_review(payload)
    rows=payload['rows'];refs=Counter(r for row in rows if not row['excluded'] for r in row['refs']);codes=Counter(row['code'] for row in rows if row['code'] and not row['excluded'])
    multiplier=payload.get('board_count',1) if kind=='bom' else 1
    if not isinstance(multiplier,int) or not 1<=multiplier<=10000:raise ValueError('制作套数必须为 1 到 10000 的整数')
    order_rows=defaultdict(list)
    if kind=='lcsc':
        for row in rows:
            order=text(row['source'].get('order')).upper()
            if order and not row['excluded']:
                order_rows[(row['code'],order)].append(row)
    totals=defaultdict(int)
    for row in rows:
        if not row['excluded'] and row['code'] and row['quantity']:totals[row['code']]+=row['quantity']*multiplier
    products={};inventory={x['code']:x for x in store.list_items(limit=100000)}
    remaining={code:inventory.get(code,{}).get('available',0) for code in totals}
    for i,row in enumerate(rows):
        if row.get('received'):
            progress(i+1,len(rows));continue
        row['issues']=[];row['alternatives']=[];row['product']=None
        if row['excluded']:
            row['status']='excluded';progress(i+1,len(rows));continue
        if kind=='lcsc':
            order=text(row['source'].get('order')).upper()
            for other in order_rows.get((row['code'],order),()):
                if other is row:continue
                if not any(text(row['source'].get(k)) and text(other['source'].get(k))
                           and text(row['source'][k]).upper()!=text(other['source'][k]).upper()
                           for k in ('pdi','bag')):
                    issue(row,'error','同订单同料号有多行，请补充不同的订单明细号或袋号，或排除重复行')
                    break
        if not row['code']:issue(row,'error','缺少或无效的立创编号，请修正料号列')
        if row['quantity'] is None:issue(row,'error','数量缺失、为零或不是正整数（公式请先在 Excel 重新计算并保存）')
        if row['inferred_quantity']:issue(row,'warning','数量按位号个数推导，请确认')
        if row['refs'] and row['quantity'] is not None and len(row['refs'])!=row['quantity']:issue(row,'error','位号数量与单板用量不一致')
        duplicates=[r for r in row['refs'] if refs[r]>1]
        if duplicates:issue(row,'error','重复位号：'+','.join(sorted(set(duplicates))))
        if row['code'] and codes[row['code']]>1:issue(row,'warning','同一料号出现多行，需求已合计；请确认不是重复导出行')
        if row['code']:
            try:
                if row['code'] not in products:products[row['code']]=lookup(row['code'])
                product=products[row['code']];row['product']=product;check_source(row,product)
                for warning in product.get('warnings',[]):issue(row,'manual',warning)
                existing=inventory.get(row['code']);row['stock']=existing.get('quantity',0) if existing else 0
                row['available']=existing['available'] if existing else 0
                if existing and existing.get('pending'):issue(row,'manual','库存存在待补数量的扫码记录，缺料计算可能偏大')
                if kind=='lcsc' and existing:
                    match=store.check_receipt(row)
                    if match:
                        issue(row,'error' if match['conflict'] else 'manual',match['message'])
                    elif row['stock']>0:
                        issue(row,'manual','已有库存，请核对订单号、明细号及袋号，缺少订单号无法跨来源去重')
                need=(row['quantity'] or 0)*multiplier;available=remaining.get(row['code'],0)
                row.update(required=need,total_required=totals.get(row['code'],0),shortage=max(0,need-available) if kind=='bom' else 0)
                if kind=='bom':remaining[row['code']]=max(0,available-need)
                if row['shortage']:
                    issue(row,'warning','缺料 '+str(row['shortage'])+' 个；同料号多行按表格顺序分配现货')
                    candidates=[]
                    for item in inventory.values():
                        other=item.get('product')
                        if item['available']<=0 or not other or item['code']==row['code']:continue
                        if other.get('family')!=product.get('family'):continue
                        assessment=compare_alternative(product,other)
                        if not assessment['rejected']:assessment['stock']=item['available'];candidates.append(assessment)
                    row['alternatives']=candidates[:10]
                    if candidates:issue(row,'manual','找到库存候选替代料，须核对参数及电路条件后人工决定')
                if product.get('family') not in ('电阻','电容'):
                    issue(row,'manual','功能、引脚和工作条件未由 BOM 完整提供，需结合数据手册及原理图审核')
            except Exception as e:issue(row,'error','资料查询未完成：'+str(e))
        row['status']='error' if any(x['level']=='error' for x in row['issues']) else 'review' if row['issues'] else 'pass'
        progress(i+1,len(rows))
    payload['summary']={k:sum(r['status']==k for r in rows) for k in ('pass','review','error','excluded')}
    payload['shortage_total']=sum(r.get('shortage',0) for r in rows if not r['excluded'])
    return payload
