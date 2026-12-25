import sys,os,tempfile,json,base64,time,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
TEST_ROOT=ROOT/'.test-data'
TEST_ROOT.mkdir(exist_ok=True)
SESSION=tempfile.TemporaryDirectory(prefix='management-',dir=TEST_ROOT)
assert Path(SESSION.name).resolve().is_relative_to(TEST_ROOT.resolve())
os.environ['B1_DATA_DIR']=SESSION.name
import app as web
from inventory import Store
from label_format import normalize
import import_review as review

def product(code):
    return normalize(json.loads((ROOT/'research'/(code+'.json')).read_text(encoding='utf-8'))['result'])

class ManagementTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory(dir=SESSION.name)
        self.store=Store(Path(self.folder.name)/'test.sqlite3')
        web.STORE=self.store
        self.original_lookup=web.lookup
        web.lookup=product
        self.client=web.app.test_client();self.headers={'X-Pairing-Key':web.TOKEN}
    def tearDown(self):
        web.lookup=self.original_lookup
        assert Path(self.folder.name).resolve().is_relative_to(TEST_ROOT.resolve())
        self.folder.cleanup()
    def post(self,path,body):
        if path.startswith('imports/'):
            record=self.store.get_import(path.split('/')[1])
            body={'expected_updated':record['updated'],**body}
        return self.client.post('/api/'+path,json=body,headers=self.headers)
    def scan(self,code='C25804',qty='10',pdi='a'):
        return self.store.scan('{on:SO_TEST,pc:'+code+',qty:'+qty+',pdi:'+pdi+',cc:1}',code)
    def test_scan_is_durable_and_idempotent(self):
        self.assertEqual(self.scan()['quantity_added'],10)
        self.assertTrue(self.scan()['duplicate'])
        self.assertTrue(self.scan(qty='99')['quantity_conflict'])
        self.scan(pdi='b')
        self.assertEqual(self.store.item('C25804')['quantity'],20)
        self.assertEqual(len(self.store.events('C25804')),2)
    def test_parallel_scan_cannot_double_stock(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:self.scan(),range(16)))
        self.assertEqual(sum(not x['duplicate'] for x in results),1)
        self.assertEqual(self.store.item('C25804')['quantity'],10)
    def test_missing_quantity_can_be_reconciled_with_history(self):
        self.scan(qty='')
        item=self.store.item('C25804');self.assertEqual(item['pending'],1)
        self.store.adjust('C25804',23,'A01','实物盘点',item['updated'])
        result=self.store.item('C25804');self.assertEqual(result['quantity'],23);self.assertEqual(result['pending'],0)
        self.assertEqual(self.store.events('C25804')[-1]['delta'],None)
        with self.assertRaises(ValueError):self.store.adjust('C25804',24,'A01','旧页面提交',item['updated'])
    def test_receipt_does_not_depend_on_label_queue(self):
        raw='{on:SO_TEST,pc:C25804,qty:10,pdi:new,cc:1}'
        r=self.post('scan',{'raw':raw});self.assertEqual(r.status_code,200)
        self.assertEqual(self.store.item('C25804')['quantity'],10)
        self.assertEqual(self.post('scan',{'raw':raw}).json['duplicate'],True)
    def test_bom_aggregates_demand_and_does_not_create_stock(self):
        self.scan(qty='20');self.store.put_product(product('C25804'))
        data='LCSC Part #,Manufacturer Part,Footprint,Quantity,Designator,Value\nC25804,0603WAF1002T5E,R0603,6,R1-R6,10k\nC25804,0603WAF1002T5E,R0603,6,R7-R12,10k\n'.encode()
        p=review.parse(review.sheets(data,'bom.csv'),'bom');p['board_count']=2
        p=review.review(p,'bom',product,self.store)
        self.assertEqual(sum(r['required'] for r in p['rows']),24)
        self.assertEqual(p['shortage_total'],4)
        self.assertEqual(self.store.item('C25804')['quantity'],20)
        self.assertEqual(p['summary']['error'],0)
    def test_bad_model_package_and_refs_are_errors(self):
        data='立创编号,型号,封装,数量,位号\nC25804,wrong,0805,2,"R1,R1"\n'.encode()
        p=review.review(review.parse(review.sheets(data,'bom.csv'),'bom'),'bom',product,self.store)
        messages=' '.join(x['message'] for x in p['rows'][0]['issues'])
        for expected in ('型号','封装','重复位号'):self.assertIn(expected,messages)
    def test_parameter_units_and_alternative_type(self):
        self.assertEqual(review.scalar('4k7','resistance'),review.scalar('4.7kΩ','resistance'))
        self.assertEqual(review.scalar('0.1uF','capacitance'),review.scalar('100nF','capacitance'))
        self.assertIsNone(review.scalar('104','capacitance'))
        self.assertEqual(review.scalar('±0.1%','tolerance'),review.scalar('0.1%','tolerance'))
        compared=review.compare_alternative(product('C25804'),product('C844890'))
        self.assertTrue(compared['rejected'])
        self.assertTrue(any(c['field']=='resistor_type' and c['state']=='fail' for c in compared['checks']))
    def test_unknown_type_does_not_claim_a_safe_replacement(self):
        p=product('C25804');p['attributes']={k:v for k,v in p['attributes'].items() if k not in ('Type','电阻类型')}
        compared=review.compare_alternative(p,product('C25804'))
        self.assertTrue(any(c['state']=='manual' and c['field']=='resistor_type' for c in compared['checks']))
        self.assertIn('待人工',compared['state'])
    def test_gbk_and_html_xls_exports(self):
        data='商品编号,商品型号,封装,采购数量\nC25804,0603WAF1002T5E,0603,100\n'.encode('gb18030')
        self.assertEqual(review.parse(review.sheets(data,'lcsc.csv'),'lcsc')['rows'][0]['quantity'],100)
        html='<html><table><tr><th>商品编号</th><th>数量</th></tr><tr><td>C25804</td><td>20</td></tr></table></html>'.encode()
        self.assertEqual(review.parse(review.sheets(html,'export.xls'),'lcsc')['rows'][0]['code'],'C25804')
    def test_formula_quantity_is_never_evaluated(self):
        p=review.parse(review.sheets(b'Code,Quantity\nC25804,=1+2\n','file.csv'),'lcsc',mapping_override={'code':0,'quantity':1})
        self.assertIsNone(p['rows'][0]['quantity'])
    def upload(self,kind='lcsc'):
        data=b'Code,Quantity,Model,Footprint\nC25804,10,0603WAF1002T5E,0603\n'
        r=self.post('imports',{'filename':'receipt.csv','kind':kind,'data':base64.b64encode(data).decode()})
        self.assertEqual(r.status_code,200,r.json)
        ident=r.json['record']['id']
        r=self.post('imports/'+ident+'/mapping',{'mapping':{'code':0,'quantity':1,'model':2,'package':3}})
        self.assertEqual(r.status_code,200,r.json)
        return ident,data
    def run_audit(self,ident):
        r=self.post('imports/'+ident+'/review',{'board_count':1});self.assertEqual(r.status_code,200,r.json)
        for _ in range(100):
            s=self.client.get('/api/audits/'+r.json['id'],headers=self.headers).json
            if s['status']!='running':break
            time.sleep(.01)
        self.assertEqual(s['status'],'completed',s)
        return self.store.get_import(ident)
    def test_approval_receipt_and_repeat_import(self):
        ident,data=self.upload();record=self.run_audit(ident);row=record['payload']['rows'][0]['id']
        self.assertEqual(self.post('imports/'+ident+'/receive',{'rows':[row],'confirmed':True}).status_code,400)
        self.assertEqual(self.post('imports/'+ident+'/approve',{'rows':[row],'note':''}).status_code,200)
        self.assertEqual(self.post('imports/'+ident+'/receive',{'rows':[row],'confirmed':False}).status_code,400)
        r=self.post('imports/'+ident+'/receive',{'rows':[row],'confirmed':True});self.assertEqual(r.status_code,200,r.json)
        self.assertEqual(self.store.item('C25804')['quantity'],10)
        r=self.post('imports/'+ident+'/receive',{'rows':[row],'confirmed':True});self.assertEqual(r.json['duplicate_rows'],1)
        self.assertEqual(self.store.item('C25804')['quantity'],10)
        repeated=self.post('imports',{'filename':'another-name.csv','kind':'lcsc','data':base64.b64encode(data).decode()})
        self.assertEqual(repeated.json['record']['id'],ident);self.assertTrue(repeated.json['duplicate'])
    def test_bom_cannot_be_received_as_physical_stock(self):
        ident,_=self.upload('bom');record=self.run_audit(ident);row=record['payload']['rows'][0]['id']
        self.assertEqual(self.post('imports/'+ident+'/receive',{'rows':[row],'confirmed':True}).status_code,400)
        self.assertIsNone(self.store.item('C25804'))
    def test_edit_invalidates_prior_approval(self):
        ident,_=self.upload();record=self.run_audit(ident);row=record['payload']['rows'][0]['id']
        self.post('imports/'+ident+'/approve',{'rows':[row]})
        self.assertEqual(self.post('imports/'+ident+'/row',{'id':row,'source':{'quantity':'11'}}).status_code,200)
        self.assertEqual(self.store.get_import(ident)['state'],'parsed')
        self.assertEqual(self.post('imports/'+ident+'/receive',{'rows':[row],'confirmed':True}).status_code,400)
    def test_unauthorized_scan_cannot_change_inventory(self):
        r=self.client.post('/api/scan',json={'raw':'C25804'})
        self.assertEqual(r.status_code,403);self.assertIsNone(self.store.item('C25804'))
    def test_xlsx_and_multiple_worksheet_mapping(self):
        book=review.sheets((ROOT/'tests/exports-fixture.xlsx').read_bytes(),'EasyEDA.xlsx')
        self.assertEqual(set(book),{'EasyEDA','LCSC'})
        bom=review.parse(book,'bom',sheet='EasyEDA');self.assertEqual(len(bom['rows']),3)
        self.assertEqual(bom['rows'][0]['quantity'],2)
        purchase=review.parse(book,'lcsc',sheet='LCSC');self.assertEqual(purchase['rows'][0]['quantity'],100)
    def test_inline_passive_parameters_are_checked(self):
        data='立创编号,参数,数量\nC25804,10kΩ ±5% 薄膜,10\n'.encode()
        p=review.review(review.parse(review.sheets(data,'BOM.csv'),'bom'),'bom',product,self.store)
        messages=' '.join(x['message'] for x in p['rows'][0]['issues'])
        self.assertIn('tolerance',messages);self.assertIn('类型或介质不一致',messages)
    def test_partial_receipt_allows_repair_of_unreceived_rows(self):
        data=b'Code,Quantity,Model,Footprint\nC25804,10,0603WAF1002T5E,0603\nC14663,20,WRONG,0603\n'
        result=self.post('imports',{'filename':'partial.csv','kind':'lcsc','data':base64.b64encode(data).decode()})
        ident=result.json['record']['id'];record=self.run_audit(ident)
        first,second=[r['id'] for r in record['payload']['rows']]
        self.assertEqual(self.post('imports/'+ident+'/approve',{'rows':[first]}).status_code,200)
        self.assertEqual(self.post('imports/'+ident+'/receive',{'rows':[first],'confirmed':True}).status_code,200)
        self.assertEqual(self.post('imports/'+ident+'/row',{'id':first,'source':{'quantity':'99'}}).status_code,400)
        self.assertEqual(self.post('imports/'+ident+'/row',{'id':second,'source':{'model':'CC0603KRX7R9BB104'}}).status_code,200)
        record=self.run_audit(ident);self.assertTrue(record['payload']['rows'][0]['received'])
        self.assertEqual(self.post('imports/'+ident+'/approve',{'rows':[second]}).status_code,200)
        self.assertEqual(self.post('imports/'+ident+'/receive',{'rows':[second],'confirmed':True}).status_code,200)
        self.assertEqual(self.store.item('C25804')['quantity'],10);self.assertEqual(self.store.item('C14663')['quantity'],20)

    def test_excluded_rows_drop_stale_shortage(self):
        ident,_=self.upload('bom')
        payload=self.run_audit(ident)['payload']
        self.assertEqual(payload['shortage_total'],10)
        row=payload['rows'][0]
        edited=self.post('imports/'+ident+'/row',{'id':row['id'],'excluded':True}).json['payload']
        self.assertNotIn('shortage_total',edited)
        self.assertNotIn('product',edited['rows'][0])
        result=self.run_audit(ident)['payload']
        self.assertEqual(result['shortage_total'],0)
        self.assertEqual(result['summary']['excluded'],1)
        self.assertNotIn('shortage',result['rows'][0])

    def test_failed_lookup_clears_previous_metrics(self):
        ident,_=self.upload('bom')
        self.run_audit(ident)
        def fail(code):
            raise ValueError('offline')
        web.lookup=fail
        payload=self.run_audit(ident)['payload']
        self.assertEqual(payload['summary']['error'],1)
        for field in ('shortage','stock','required','total_required'):
            self.assertNotIn(field,payload['rows'][0])

    def test_received_rows_stay_locked_after_review(self):
        ident,_=self.upload()
        row=self.run_audit(ident)['payload']['rows'][0]['id']
        path='imports/'+ident+'/'
        self.post(path+'approve',{'rows':[row],'note':'first'})
        self.post(path+'receive',{'rows':[row],'confirmed':True})
        self.run_audit(ident)
        for action,body in [('mapping',{'mapping':{'code':0,'quantity':1}}),
                            ('approve',{'rows':[row],'note':'second'}),
                            ('row',{'id':row,'source':{'quantity':'99'}})]:
            self.assertEqual(self.post(path+action,body).status_code,400)
        saved=self.store.get_import(ident)['payload']['rows'][0]
        self.assertTrue(saved['received'])
        self.assertEqual(saved['approval_note'],'first')
        self.assertEqual(self.store.item('C25804')['quantity'],10)
        self.assertEqual(len(self.store.events('C25804')),1)

    def test_strict_quantity_groups_and_bounds(self):
        for value,n in [('1,000',1000),('1，000，000',1000000),(' 10.00 ',10),
                        (12.0,12),('1,000,000,000',1000000000)]:
            self.assertEqual(review.quantity(value),n)
        for value in ('1,5','1 2','0,500','1,,000','12,34,567','1.2','1e3',
                      '1,000,000,001',0,True,None,'=10'):
            self.assertIsNone(review.quantity(value),value)

    def test_malformed_quantity_blocks_approval(self):
        ident,_=self.upload()
        path='imports/'+ident+'/'
        row=self.store.get_import(ident)['payload']['rows'][0]['id']
        self.post(path+'row',{'id':row,'source':{'quantity':'1,5'}})
        self.assertEqual(self.run_audit(ident)['payload']['summary']['error'],1)
        self.assertEqual(self.post(path+'approve',{'rows':[row]}).status_code,400)
        self.assertIsNone(self.store.item('C25804'))

    def test_legacy_invalid_quantity_cannot_be_received(self):
        ident,_=self.upload()
        record=self.run_audit(ident)
        row=record['payload']['rows'][0]
        row['source']['quantity']='1,0'
        row['approved']=True
        self.store.update_import(ident,record['payload'],'approved',record['updated'])
        response=self.post('imports/'+ident+'/receive',{'rows':[row['id']],'confirmed':True})
        self.assertEqual(response.status_code,400)
        self.assertIsNone(self.store.item('C25804'))
        self.assertEqual(self.run_audit(ident)['payload']['summary']['error'],1)

    def test_power_preserves_significant_zeroes(self):
        from label_format import power
        for value,expected in [('100mW','0.1W'),('1000mW','1W'),('10000mW','10W'),
                               ('100000mW','100W'),('2.5mW','0.0025W'),('20W','20W')]:
            self.assertEqual(power(value),expected)

    def test_stale_or_missing_version_cannot_mutate_import(self):
        ident,_=self.upload()
        path='imports/'+ident+'/'
        record=self.run_audit(ident)
        row=record['payload']['rows'][0]['id']
        self.post(path+'approve',{'rows':[row]})
        for action in ('row','mapping','review','approve','receive'):
            body={'id':row,'rows':[row],'confirmed':True,'source':{'quantity':'999'}}
            for version in ({},{'expected_updated':record['updated']}):
                r=self.client.post('/api/'+path+action,json={**body,**version},headers=self.headers)
                self.assertEqual(r.status_code,400,action)
                self.assertIn('清单',r.json['error'])
        self.assertEqual(self.store.get_import(ident)['state'],'approved')
        self.assertIsNone(self.store.item('C25804'))

    def test_concurrent_writers_only_one_can_commit(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        ident,_=self.upload()
        record=self.store.get_import(ident)
        barrier=Barrier(2)
        def write(n):
            barrier.wait()
            try:
                self.store.update_import(ident,{**record['payload'],'board_count':n},'parsed',record['updated'])
                return n
            except ValueError:
                return 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(write,[2,3]))
        self.assertEqual(results.count(0),1)
        self.assertEqual(self.store.get_import(ident)['payload']['board_count'],sum(results))

    def batch_record(self,rows='C25804,10,SO_TEST,a,1'):
        data=('Code,Quantity,Order Number,pdi,cc\n'+rows+'\n').encode()
        record=self.post('imports',{'filename':'receipt.csv','kind':'lcsc',
                          'data':base64.b64encode(data).decode()}).json['record']
        return self.run_audit(record['id'])

    def approve_batch(self,record):
        path='imports/'+record['id']+'/'
        ids=[row['id'] for row in record['payload']['rows']]
        response=self.post(path+'approve',{'rows':ids,'note':'核对订单和分袋'})
        self.assertEqual(response.status_code,200,response.json)
        return path+'receive',{'rows':ids,'confirmed':True}

    def test_scan_before_import_links_existing_event(self):
        self.scan()
        record=self.batch_record()
        path,body=self.approve_batch(record)
        self.assertEqual(self.post(path,body).json['matched_rows'],1)
        self.assertEqual(self.post(path,body).json['duplicate_rows'],1)
        row=self.store.get_import(record['id'])['payload']['rows'][0]
        self.assertTrue(row['received'])
        self.assertEqual(row['matched_events'],[self.store.events('C25804')[0]['id']])
        self.assertEqual(self.store.item('C25804')['quantity'],10)

    def test_import_before_scan_preserves_distinct_bags_and_orders(self):
        self.post(*self.approve_batch(self.batch_record()))
        self.assertTrue(self.scan()['duplicate'])
        self.assertTrue(self.scan(qty='11')['quantity_conflict'])
        self.assertEqual(self.scan(pdi='b')['quantity_added'],10)
        for order,bag in [('SO_TEST',2),('SO_OTHER',1)]:
            result=self.store.scan(f'{{on:{order},pc:C25804,qty:10,pdi:a,cc:{bag}}}','C25804')
            self.assertEqual(result['quantity_added'],10)
        self.assertEqual(self.store.item('C25804')['quantity'],40)

    def test_cross_file_receipt_after_recount_does_not_restock(self):
        self.post(*self.approve_batch(self.batch_record()))
        item=self.store.item('C25804')
        self.store.adjust('C25804',0,'A01','盘点',item['updated'])
        other=self.batch_record('C25804,10,so_test,A,1')
        result=self.post(*self.approve_batch(other))
        self.assertEqual(result.json['matched_rows'],1)
        self.assertEqual(self.store.item('C25804')['quantity'],0)

    def test_no_order_is_not_automatically_merged(self):
        self.scan()
        record=self.batch_record('C25804,10,,a,1')
        self.assertEqual(self.post(*self.approve_batch(record)).json['added_rows'],1)
        self.assertEqual(self.store.item('C25804')['quantity'],20)

    def test_unknown_scan_quantity_blocks_order(self):
        self.scan(qty='')
        record=self.batch_record()
        self.assertEqual(record['payload']['summary']['error'],1)
        self.assertEqual(self.store.item('C25804')['quantity'],0)

    def test_aggregate_scans_match_order_total(self):
        self.scan()
        self.scan(pdi='b')
        record=self.batch_record('C25804,20,so_test,,')
        self.assertEqual(self.post(*self.approve_batch(record)).json['matched_rows'],1)
        self.assertEqual(self.store.item('C25804')['quantity'],20)

    def test_ambiguous_split_rows_require_bag_ids(self):
        rows=self.batch_record('C25804,10,SO_TEST,,\nC25804,10,SO_TEST,,')['payload']
        self.assertEqual(rows['summary']['error'],2)
        distinct=self.batch_record('C25804,10,SO_TEST,a,1\nC25804,10,SO_TEST,a,2')
        self.assertEqual(self.post(*self.approve_batch(distinct)).json['added_rows'],2)

    def test_conflicting_batch_after_approval_rolls_back(self):
        path,body=self.approve_batch(self.batch_record('C14663,5,SO_TEST,b,1\nC25804,10,SO_TEST,a,1'))
        self.scan(qty='4')
        self.assertEqual(self.post(path,body).status_code,400)
        self.assertIsNone(self.store.item('C14663'))
        self.assertEqual(self.store.item('C25804')['quantity'],4)

    def test_concurrent_scan_and_import_add_once(self):
        from concurrent.futures import ThreadPoolExecutor
        record=self.batch_record()
        path,body=self.approve_batch(record)
        version=self.store.get_import(record['id'])['updated']
        with ThreadPoolExecutor(max_workers=2) as pool:
            scan=pool.submit(self.scan)
            receipt=pool.submit(self.store.receive_import,record['id'],body['rows'],'verified',True,version)
            self.assertEqual(scan.result()['quantity_added']+10*receipt.result()['added_rows'],10)
        self.assertEqual(self.store.item('C25804')['quantity'],10)
        self.assertEqual(len(self.store.events('C25804')),1)

    def test_multiple_bags_same_code_do_not_auto_register(self):
        from unittest.mock import patch
        with patch('photo_decode.decode',return_value=['{pc:C25804,qty:5,cc:1}','{pc:C25804,qty:5,cc:2}']):
            self.assertEqual(self.post('decode',{'image':'AAAA'}).status_code,400)
        self.assertIsNone(self.store.item('C25804'))

    def test_original_photo_upload_and_legacy_client_deduplicate(self):
        import io,qrcode
        photo=io.BytesIO()
        qrcode.make('{pc:C25804,qty:7,on:demo,cc:1}').save(photo,format='PNG')
        raw=photo.getvalue()
        for headers,status in (({},403),(self.headers,200)):
            r=self.client.post('/api/decode',data=raw,content_type='application/octet-stream',headers=headers)
            self.assertEqual(r.status_code,status,r.json)
        self.assertEqual(r.json['receipt']['quantity_added'],7)
        self.assertIn('decode_ms',r.json)
        old=self.post('decode',{'image':base64.b64encode(raw).decode()})
        self.assertTrue(old.json['receipt']['duplicate'])
        self.assertEqual(self.store.item('C25804')['quantity'],7)
        r=self.client.post('/api/scan',data=raw,content_type='application/octet-stream',headers=self.headers)
        self.assertEqual(r.status_code,415)

    def test_non_product_qr_does_not_stop_fallback(self):
        import io,qrcode
        from unittest.mock import patch
        import photo_decode
        photo=io.BytesIO()
        qrcode.make('unrelated').save(photo,format='PNG')
        with patch.object(photo_decode,'wechat_decode',return_value=['{pc:C25804,qty:4}']):
            r=self.post('decode',{'image':base64.b64encode(photo.getvalue()).decode()})
        self.assertEqual(r.json['code'],'C25804')
        self.assertEqual(self.store.item('C25804')['quantity'],4)

    def test_uniform_frame_skips_expensive_passes(self):
        import io,photo_decode
        from unittest.mock import patch
        from PIL import Image
        buf=io.BytesIO()
        Image.new('RGB',(1600,1200),'gray').save(buf,'JPEG')
        with patch.object(photo_decode,'wechat_decode') as expensive:
            self.assertEqual(photo_decode.decode(buf.getvalue()),[])
            expensive.assert_not_called()

    def test_thermal_ink_recovery(self):
        import qrcode,numpy as np,zxingcpp
        from photo_decode import restore_faded_qr
        raw='{on:TEST,pc:C123456,pdi:111,cc:1,qty:10,pm:'+'S'*90+'}'
        qr=qrcode.QRCode(box_size=20,border=4)
        qr.add_data(raw)
        image=np.array(qr.make_image().convert('L'))
        ink=(image==0)&(np.random.default_rng(8).random(image.shape)<.45)
        damaged=np.where(ink,30,220).astype('uint8')
        self.assertFalse(zxingcpp.read_barcodes(damaged))
        self.assertTrue(any(code.text==raw for im in restore_faded_qr(damaged)
                            for code in zxingcpp.read_barcodes(im)))

    def test_calibration_preview_matches_b1_packets(self):
        from printing import print_raster,preview_page,PrinterClient
        from PIL import Image,ImageOps
        settings={'offset_x':1.25,'offset_y':-.5}
        raster=print_raster(None,settings,True)
        page=preview_page(None,settings,True)
        self.assertEqual(raster.size,(384,240))
        self.assertEqual(page.crop((8,0,392,240)).tobytes(),raster.tobytes())
        packets=list(PrinterClient(None)._encode_image(raster))
        bits=b''.join(bytes(packet.data[6:]) for packet in packets)
        decoded=ImageOps.invert(Image.frombytes('1',raster.size,bits).convert('L'))
        self.assertEqual(decoded.tobytes(),raster.convert('L').tobytes())
        for x in (110,310):
            for y in (56,176):
                self.assertEqual(page.getpixel((x,y)),(0,0,0))
                self.assertEqual(page.getpixel((x+5,y+5)),(255,255,255))

    def test_settings_mismatch_rejected_before_print(self):
        from unittest.mock import patch
        preview=self.post('preview',{'calibration':True}).json
        with patch('app.print_sheet') as send:
            response=self.post('print',{'calibration':True,'settings':{**preview['settings'],'offset_x':2}})
            self.assertEqual(response.status_code,400)
            send.assert_not_called()

    def test_calibration_job_uses_preview_and_no_inventory(self):
        from unittest.mock import patch
        snapshot=self.post('preview',{'calibration':True}).json['settings']
        with patch('app.print_sheet',return_value={'status':'completed'}) as send:
            response=self.post('print',{'calibration':True,'settings':snapshot})
            self.assertEqual(response.status_code,200)
            self.assertTrue(web.LOCK.acquire(timeout=2))
            web.LOCK.release()
            send.assert_called_once_with(None,snapshot,True)
            self.assertEqual(self.store.list_items(),[])

    def test_offset_clipping_rejected(self):
        from printing import print_raster
        labels=[['MMMMMMMMM','0603','C25804']]
        self.assertEqual(print_raster(labels,{}).size,(384,240))
        with self.assertRaisesRegex(ValueError,'裁切'):
            print_raster(labels,{'offset_x':-3})

if __name__=='__main__':unittest.main()
