"""Local inventory snapshots. Restore always creates a new data directory."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

DB='inventory.sqlite3'
ROOT=Path(__file__).resolve().parent


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=15)


def validate(folder):
    with closing(readonly(folder/DB)) as db:
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:
            raise ValueError('库存数据库完整性校验失败')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'items','events','imports'}<=tables:
            raise ValueError('缺少库存表')
        projects={'projects','project_lines','project_log'}
        if tables & projects:
            if not projects<=tables:
                raise ValueError('项目数据表不完整')
            if db.execute("""SELECT l.code FROM project_lines l LEFT JOIN items i ON l.code=i.code
                          GROUP BY l.code HAVING sum(l.reserved)>COALESCE(i.quantity,0)""").fetchone():
                raise ValueError('预留量超过在库量')
        if db.execute("""SELECT code FROM items i WHERE quantity!=
                      (SELECT coalesce(sum(delta),0) FROM events e WHERE e.code=i.code)""").fetchone():
            raise ValueError('库存数量与流水不符')
        sources={}
        for ident,digest in db.execute('SELECT id,digest FROM imports'):
            if not re.fullmatch('[a-f0-9]{24}',ident):
                raise ValueError('导入记录编号异常')
            sources['imports/'+ident+'.source']=digest
        return sources


def digest(data):
    return hashlib.sha256(data).hexdigest()


def create(folder,kind='manual'):
    folder=Path(folder)
    out=folder/'backups'
    out.mkdir(exist_ok=True)
    name=f"b1-{kind}-{datetime.now():%Y%m%d-%H%M%S-%f}.zip"
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        stage=Path(tmp)
        with closing(readonly(folder/DB)) as src, closing(sqlite3.connect(stage/DB)) as dest:
            src.backup(dest)
            dest.execute('PRAGMA journal_mode=DELETE')
        sources=validate(stage)
        manifest={}
        with zipfile.ZipFile(stage/name,'x',compression=zipfile.ZIP_DEFLATED) as archive:
            def add(key,data):
                archive.writestr(key,data)
                manifest[key]=digest(data)
            add(DB,(stage/DB).read_bytes())
            for key,expected in sources.items():
                data=(folder/key).read_bytes()
                if digest(data)!=expected:
                    raise ValueError('导入原件与审核记录不一致')
                add(key,data)
            settings=folder/'settings.json'
            if settings.is_file():
                data=settings.read_bytes()
                json.loads(data)
                add('settings.json',data)
            archive.writestr('manifest.json',json.dumps({'format':1,'files':manifest}))
        with zipfile.ZipFile(stage/name) as archive:
            if archive.testzip() is not None:
                raise ValueError('备份压缩校验失败')
        (stage/name).rename(out/name)
    return out/name


def restore(archive,target=None):
    """A missing target means verify only. Never extract arbitrary member paths."""
    if target is not None:
        target=Path(target).resolve()
        if target.exists():
            raise ValueError('恢复目录必须是不存在的新目录')
        target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent if target else None) as tmp:
        stage=Path(tmp)/'restored'
        (stage/'imports').mkdir(parents=True)
        with zipfile.ZipFile(archive) as z:
            if len(set(z.namelist()))!=len(z.namelist()):
                raise ValueError('备份含重复文件')
            manifest=json.loads(z.read('manifest.json'))
            files=manifest['files']
            if manifest['format']!=1 or DB not in files or set(z.namelist())!=set(files)|{'manifest.json'}:
                raise ValueError('备份清单不完整')
            for key,expected in files.items():
                if key not in (DB,'settings.json') and not re.fullmatch('imports/[a-f0-9]{24}[.]source',key):
                    raise ValueError('备份文件名异常')
                data=z.read(key)
                if digest(data)!=expected:
                    raise ValueError('备份内容校验失败')
                if key=='settings.json':
                    json.loads(data)
                (stage/key).write_bytes(data)
        sources=validate(stage)
        if sources!={k:v for k,v in files.items() if k.startswith('imports/')}:
            raise ValueError('导入原件缺失或不一致')
        if target is not None:
            stage.rename(target)


def startup(folder):
    if not (folder/DB).is_file():
        return
    out=folder/'backups'
    if not any(out.glob(f"b1-auto-{datetime.now():%Y%m%d}-*.zip")):
        create(folder,'auto')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--data',type=Path,default=Path(os.environ.get('B1_DATA_DIR',ROOT/'data')))
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('create')
    sub.add_parser('verify').add_argument('archive',type=Path)
    recover=sub.add_parser('restore')
    recover.add_argument('archive',type=Path)
    recover.add_argument('target',type=Path)
    args=parser.parse_args()
    if args.action=='create':
        print(create(args.data))
    else:
        restore(args.archive,getattr(args,'target',None))
        print('备份校验通过' if args.action=='verify' else '恢复完成，原目录保持不变')
