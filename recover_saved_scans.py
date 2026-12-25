"""One-time/idempotent recovery of the three retained real user bag photos."""
import app
from pathlib import Path
from photo_decode import decode

samples=[('reference.jpg','C5137501'),('phone-failed-earlier-preview.jpg','C7419421'),('phone-failed-original.jpg','C18186127')]
for name,expected in samples:
    texts=decode((Path(__file__).parent/'research/scan-samples'/name).read_bytes())
    matching=[s for s in texts if app.parse_code(s)==expected]
    if len(matching)!=1:raise RuntimeError('Recovery sample could not be verified: '+name)
    result=app.STORE.scan(matching[0],expected,origin='历史扫码照片恢复')
    app.lookup(expected)
    print(expected,'duplicate' if result['duplicate'] else 'registered',result['quantity_added'])
