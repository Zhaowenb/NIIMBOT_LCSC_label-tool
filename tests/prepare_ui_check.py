import sys,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'vendor'),str(ROOT)]
from inventory import Store
from label_format import normalize
folder=ROOT/'.test-data/ui-check';folder.mkdir(parents=True,exist_ok=True)
store=Store(folder/'inventory.sqlite3')
for code in ['C25804','C14663','C844890']:
    p=normalize(json.loads((ROOT/'research'/(code+'.json')).read_text(encoding='utf-8'))['result'])
    (folder/(code+'.json')).write_text(json.dumps(p,ensure_ascii=False),encoding='utf-8')
store.scan('{on:TEST_UI,pc:C25804,qty:1,pdi:ui-demo,cc:1}','C25804')
store.put_product(json.loads((folder/'C25804.json').read_text(encoding='utf-8')))
print('UI_CHECK_READY')
