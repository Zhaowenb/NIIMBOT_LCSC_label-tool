"""Photo recognition using ZXing-C++ and OpenCV, with bounded fallback passes."""
import io
import time
import threading
from pathlib import Path
from PIL import Image, ImageOps, ImageFilter
import zxingcpp

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

WECHAT_LOCK=threading.Lock()
WECHAT=None

def wechat_decode(image):
    """Tencent's open-source detector + super-resolution decoder (CPU/local)."""
    import cv2
    import numpy as np
    global WECHAT
    models=Path(__file__).parent/'models/wechat'
    with WECHAT_LOCK:
        if WECHAT is None:
            WECHAT=cv2.wechat_qrcode_WeChatQRCode(*(str(models/name) for name in ('detect.prototxt','detect.caffemodel','sr.prototxt','sr.caffemodel')))
        # DNN detection on enormous phone frames is costly. Preserve enough
        # module detail at 2000px; retry native resolution only on failure.
        sized=image.copy();sized.thumbnail((2000,2000))
        for im in [sized,image] if sized.size!=image.size else [image]:
            texts,_=WECHAT.detectAndDecode(cv2.cvtColor(np.array(im),cv2.COLOR_RGB2BGR))
            if texts: return list(texts)
    return []

def restore_faded_qr(gray):
    """Estimate local paper brightness and average speckled thermal ink."""
    import cv2
    import numpy as np
    side=min(gray.shape)
    if side<240:
        return
    scale=min(1,1200/max(gray.shape))
    if scale<1:
        gray=cv2.resize(gray,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
    width=max(15,round(min(gray.shape)*.06)) | 1
    kernel=cv2.getStructuringElement(cv2.MORPH_RECT,(width,width))
    ink=cv2.morphologyEx(gray,cv2.MORPH_BLACKHAT,kernel)
    smooth=cv2.blur(ink,(width//7+1,)*2)
    for cutoff in (46,50,35,65):
        mask=cv2.threshold(smooth,cutoff,255,cv2.THRESH_BINARY_INV)[1]
        for factor in (.25,.33):
            yield cv2.resize(mask,None,fx=factor,fy=factor,interpolation=cv2.INTER_AREA)

def decode(data):
    started=time.monotonic()
    with Image.open(io.BytesIO(data)) as source:
        if source.width*source.height>50000000:
            raise ValueError('照片超过 5000 万像素，请用普通拍照模式')
        image=ImageOps.exif_transpose(source).convert('RGB')
    seen=set()
    formats=zxingcpp.BarcodeFormat.QRCode | zxingcpp.BarcodeFormat.DataMatrix
    def read(im, binarizer=zxingcpp.Binarizer.LocalAverage):
        result=zxingcpp.read_barcodes(im,formats=formats,binarizer=binarizer,try_rotate=True,try_downscale=True,try_invert=True)
        for code in result:
            if code.text not in seen: seen.add(code.text)
        return bool(result)
    def repaired_read(im):
        if read(im): return True
        try:
            from pyzbar.pyzbar import decode as zbar_decode, ZBarSymbol
        except (ImportError,OSError):
            return False
        for code in zbar_decode(im,symbols=[ZBarSymbol.QRCODE]):
            seen.add(code.data.decode('utf-8'))
        return bool(seen)
    # Native-resolution first, then a smaller full frame. Dense bag labels and
    # large phone photos behave differently; do not resize away fine modules.
    if read(image): return list(seen)
    # Selection is based on the real bag-photo comparison, not brand name:
    # quick ZXing pass, complementary WeChat model, then ZXing/ZBar repair.
    try:
        texts=wechat_decode(image)
    except (ImportError,AttributeError):
        # A standard OpenCV installation may lack the contrib decoder.
        texts=[]
    if texts:return texts
    # Damaged thermal print: tiny white holes split black modules. Locate on
    # the native-resolution image, binarize, then close holes in black ink by
    # opening the white foreground. This is essential for the real C7419421
    # bag photo that fails ZXing's normal whole-frame passes.
    try:
        import cv2
        import numpy as np
        native=cv2.cvtColor(np.array(image),cv2.COLOR_RGB2GRAY)
        detector=cv2.QRCodeDetector()
        located,points=detector.detect(native)
        if located:
            poly=points[0]; x0,y0=poly.min(axis=0);x1,y1=poly.max(axis=0)
            pad=max(16,round(max(x1-x0,y1-y0)*.08))
            candidate=native[max(0,int(y0)-pad):min(native.shape[0],int(y1)+pad),max(0,int(x0)-pad):min(native.shape[1],int(x1)+pad)]
        else:
            candidate=native
        if repaired_read(candidate): return list(seen)
        for repaired in restore_faded_qr(candidate):
            if repaired_read(repaired): return list(seen)
        for scale in [.5,.75,1]:
            scaled=cv2.resize(candidate,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
            for threshold in [180,160,140,200,100]:
                if time.monotonic()-started>10: break
                binary=cv2.threshold(scaled,threshold,255,cv2.THRESH_BINARY)[1]
                repaired=cv2.morphologyEx(binary,cv2.MORPH_OPEN,np.ones((2,2),np.uint8))
                if repaired_read(repaired) or repaired_read(binary): return list(seen)
    except ImportError:
        pass
    reduced=image.copy(); reduced.thumbnail((2200,2200))
    if reduced.size!=image.size and read(reduced): return list(seen)
    gray=ImageOps.grayscale(reduced)
    if read(gray,zxingcpp.Binarizer.GlobalHistogram): return list(seen)
    if read(ImageOps.autocontrast(gray).filter(ImageFilter.UnsharpMask(radius=1.2,percent=140,threshold=3))): return list(seen)
    # Isolate candidates with OpenCV, then leave actual decoding to ZXing.
    try:
        import cv2
        import numpy as np
        arr=np.array(gray)
        detector=cv2.QRCodeDetector()
        found,points=detector.detectMulti(arr)
        if found:
            for poly in points:
                x0,y0=poly.min(axis=0);x1,y1=poly.max(axis=0)
                pad=max(x1-x0,y1-y0)*.15
                crop=gray.crop((max(0,int(x0-pad)),max(0,int(y0-pad)),min(gray.width,int(x1+pad)),min(gray.height,int(y1+pad))))
                if read(crop): return list(seen)
        enhanced=cv2.createCLAHE(clipLimit=2.0,tileGridSize=(8,8)).apply(arr)
        if read(enhanced): return list(seen)
    except ImportError:
        pass
    # Overlapping tiles suppress clutter and preserve tiny codes in a large bag
    # photo. The native image is kept, rather than resampling the QR repeatedly.
    w,h=image.size
    for top,left in [(0,0),(0,.4),(.4,0),(.4,.4)]:
        if time.monotonic()-started>10: break
        tile=image.crop((int(left*w),int(top*h),min(w,int((left+.6)*w)),min(h,int((top+.6)*h))))
        if read(tile): return list(seen)
    return list(seen)
