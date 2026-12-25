"""Tests only use temporary data directories and local catalog fixtures."""
import base64
import json
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import test_management as base
import backup
import projects

web=base.web


class ProjectTests(unittest.TestCase):
    post=base.ManagementTests.post
    run_audit=base.ManagementTests.run_audit

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=base.SESSION.name)
        self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name)/'data'
        self.store=base.Store(self.data/'inventory.sqlite3')
        self.client=web.app.test_client()
        self.headers={'X-Pairing-Key':web.TOKEN}
        for key,value in [('DATA',self.data),('STORE',self.store),('lookup',base.product)]:
            self.addCleanup(setattr,web,key,getattr(web,key))
            setattr(web,key,value)
        for code,qty in [('C25804',20),('C14663',8)]:
            self.store.scan(f'{{pc:{code},qty:{qty},on:test}}',code)
        self.source=b'Code,Quantity,DNP\nC25804,3,\nC25804,2,\nC14663,4,\nC844890,9,yes\n'
        self.bom=self.post('imports',{'kind':'bom','filename':'pcb.csv',
                          'data':base64.b64encode(self.source).decode()}).json['record']['id']
        self.run_audit(self.bom)
        self.ids=[r['id'] for r in self.store.get_import(self.bom)['payload']['rows'] if not r['excluded']]

    def approve(self,ids=None):
        r=self.post('imports/'+self.bom+'/approve',{'rows':ids or self.ids,'note':'已核对'})
        self.assertEqual(r.status_code,200,r.json)

    def create(self,name='板 A',status=200):
        body={'bom_id':self.bom,'name':name,'expected_updated':self.store.get_import(self.bom)['updated']}
        response=self.post('projects',body)
        self.assertEqual(response.status_code,status,response.json)
        return response.json

    def move(self,p,action,quantities,status=200,note='核对实物'):
        body=dict(action=action,quantities=quantities,expected_updated=p['updated'],note=note)
        response=self.post('projects/'+p['id']+'/move',body)
        self.assertEqual(response.status_code,status,response.json)
        return response.json

    def test_partial_approval_and_duplicate_project_rejected(self):
        self.create(status=400)
        self.approve(self.ids[:1])
        self.create(status=400)
        self.approve()
        p=self.create()
        self.create(status=400)
        self.assertEqual({r['code']:r['required'] for r in p['lines']},{'C25804':5,'C14663':4})
        self.assertEqual(self.store.item('C25804')['quantity'],20)

    def test_board_count_and_snapshot(self):
        self.post('imports/'+self.bom+'/review',{'board_count':3})
        import time
        for _ in range(200):
            if self.store.get_import(self.bom)['state']=='reviewed':
                break
            time.sleep(.01)
        self.approve()
        p=self.create()
        self.post('imports/'+self.bom+'/row',{'id':self.ids[0],'source':{'quantity':'100'}})
        stored=projects.detail(self.store,p['id'])
        self.assertEqual(stored['boards'],3)
        self.assertEqual({r['code']:r['required'] for r in stored['lines']},{'C25804':15,'C14663':12})

    def test_full_cycle_replenishment_and_ledger(self):
        self.approve()
        p=self.move(self.create(),'reserve',{'C25804':5,'C14663':4})
        self.assertEqual(self.store.item('C25804')['available'],15)
        p=self.move(p,'issue',{'C25804':4,'C14663':4})
        self.assertEqual(self.store.item('C25804')['reserved'],1)
        p=self.move(p,'return',{'C25804':1})
        p=self.move(p,'loss',{'C25804':1})
        self.assertEqual(self.store.item('C25804')['quantity'],17)
        p=self.move(p,'issue',{'C25804':3})
        r=next(r for r in p['lines'] if r['code']=='C25804')
        self.assertEqual((r['held'],r['lost'],r['returned'],r['reserved']),(5,1,1,0))
        for code in ('C25804','C14663'):
            self.assertEqual(sum(e['delta'] for e in self.store.events(code)),self.store.item(code)['quantity'])

    def test_invalid_replay_and_over_return(self):
        self.approve()
        p=self.create()
        for n in [0,-2,True,1.5,'2',6]:
            self.move(p,'issue',{'C25804':n},400)
        current=self.move(p,'issue',{'C25804':3})
        self.move(p,'issue',{'C25804':3},400)
        self.move(current,'loss',{'C25804':1},400,note='')
        current=self.move(current,'loss',{'C25804':2})
        for action in ('loss','return'):
            self.move(current,action,{'C25804':2},400)
        self.assertEqual(self.store.item('C25804')['quantity'],17)

    def test_multi_line_failure_is_atomic(self):
        self.approve()
        p=self.create()
        with self.assertRaises(ValueError):
            projects.move(self.store,p['id'],dict(action='issue',expected_updated=p['updated'],
                          quantities={'C25804':3,'C14663':5}))
        self.assertEqual(self.store.item('C25804')['quantity'],20)
        self.assertEqual(len(self.store.events('C25804')),1)
        self.assertEqual(projects.detail(self.store,p['id']),p)

    def test_close_releases_and_locks(self):
        self.approve()
        p=self.move(self.create(),'reserve',{'C14663':4})
        self.move(p,'release',{'C14663':5},400)
        p=self.move(p,'release',{'C14663':1})
        p=self.move(p,'close',{})
        self.assertEqual(self.store.item('C14663')['available'],8)
        self.move(p,'issue',{'C14663':1},400)
        self.assertEqual(p['history'][0]['quantities'],{'C14663':3})

    def test_concurrent_reservations_and_adjustment(self):
        self.approve()
        item=self.store.item('C14663')
        self.store.adjust('C14663',5,'A','盘点',item['updated'])
        def reserve(p):
            try:
                projects.move(self.store,p['id'],dict(action='reserve',quantities={'C14663':4},
                              expected_updated=p['updated']))
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(reserve,[self.create('A'),self.create('B')]))
        self.assertEqual(sum(results),1)
        item=self.store.item('C14663')
        self.assertEqual(item['available'],1)
        with self.assertRaises(ValueError):
            self.store.adjust('C14663',3,'B','盘点',item['updated'])
        p=self.create('C')
        self.move(p,'issue',{'C14663':2},400)
        self.assertEqual(self.run_audit(self.bom)['payload']['shortage_total'],3)

    def test_direct_out_and_warehouse_loss(self):
        self.approve()
        self.move(self.create(),'reserve',{'C14663':4})
        path='inventory/C14663/out'
        body=dict(action='warehouse_loss',quantity=5,note='掉落',expected_updated=self.store.item('C14663')['updated'])
        self.assertEqual(self.post(path,body).status_code,400)
        body['quantity']=2
        self.assertEqual(self.post(path,body).status_code,200)
        self.assertEqual(self.post(path,body).status_code,400)
        body.update(action='issue',name='维修',expected_updated=self.store.item('C14663')['updated'])
        ident=self.post(path,body).json['project']
        self.assertEqual(self.store.item('C14663')['available'],0)
        self.move(projects.detail(self.store,ident),'return',{'C14663':2})
        self.assertEqual(self.store.item('C14663')['quantity'],6)

    def test_backup_restore_preserves_work_and_source(self):
        self.approve()
        p=self.move(self.create(),'reserve',{'C14663':4})
        p=self.move(p,'issue',{'C14663':2})
        (self.data/'settings.json').write_text('{"font":21}',encoding='utf8')
        (self.data/'pairing.key').write_text('test')
        dest=self.data.parent/'restored'
        with self.store.connect() as live:
            live.execute('SELECT * FROM items').fetchall()
            response=self.post('backups',{})
            self.assertEqual(response.status_code,200,response.json)
            archive=self.data/'backups'/response.json['filename']
        backup.restore(archive)
        backup.restore(archive,dest)
        with self.assertRaises(ValueError):
            backup.restore(archive,self.data)
        self.assertFalse((dest/'pairing.key').exists())
        self.assertEqual((dest/'imports'/(self.bom+'.source')).read_bytes(),self.source)
        self.assertEqual(json.loads((dest/'settings.json').read_text())['font'],21)
        restored=base.Store(dest/'inventory.sqlite3')
        self.assertEqual(projects.detail(restored,p['id']),p)
        projects.move(restored,p['id'],dict(action='return',expected_updated=p['updated'],quantities={'C14663':2}))
        self.assertEqual(restored.item('C14663')['quantity'],8)
        self.assertEqual(self.store.item('C14663')['quantity'],6)

    def test_tampered_archive_and_missing_source(self):
        archive=backup.create(self.data)
        bad=self.data.parent/'bad.zip'
        with zipfile.ZipFile(archive) as src,zipfile.ZipFile(bad,'w') as dst:
            for name in src.namelist():
                dst.writestr(name,b'damaged' if name==backup.DB else src.read(name))
        dest=self.data.parent/'broken'
        with self.assertRaises(ValueError):
            backup.restore(bad,dest)
        self.assertFalse(dest.exists())
        (self.data/'imports'/(self.bom+'.source')).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            backup.create(self.data)

    def test_startup_snapshot_and_legacy_upgrade(self):
        with self.store.connect() as db:
            db.executescript('DROP TABLE project_lines; DROP TABLE project_log; DROP TABLE projects;')
        backup.startup(self.data)
        backup.startup(self.data)
        files=list((self.data/'backups').glob('*.zip'))
        self.assertEqual(len(files),1)
        dest=self.data.parent/'legacy'
        backup.restore(files[0],dest)
        upgraded=base.Store(dest/'inventory.sqlite3')
        self.assertEqual(upgraded.item('C25804')['available'],20)
        self.assertEqual(len(upgraded.events('C25804')),1)
        self.assertEqual(projects.listing(upgraded),[])

    def test_unauthorized_operations_rejected(self):
        for path in ['projects','projects/1/move','inventory/C25804/out','backups']:
            self.assertEqual(self.client.post('/api/'+path,json={}).status_code,403)
