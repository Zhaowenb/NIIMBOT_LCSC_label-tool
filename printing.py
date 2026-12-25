"""B1 adapter using vendored niimprintx (MIT); no custom wire protocol."""
import json
import time
import struct
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps
from niimprint.printer import PrinterClient, SerialTransport, InfoEnum
from serial.tools.list_ports import comports

ROOT = Path(__file__).parent
PAPER = json.loads((ROOT / 'research/official-paper.json').read_text(encoding='utf-8'))['data']

def ports():
    return [{'port': p.device, 'name': p.description, 'b1': p.vid == 0x3513 and p.pid == 2} for p in comports()]

def connect(port=None):
    matches = [p['port'] for p in ports() if p['b1']]
    if not port:
        if len(matches) != 1:
            raise ValueError('请连接一台 B1，或在设置中指定串口')
        port = matches[0]
    transport = SerialTransport(port)
    client = PrinterClient(transport)
    return client, transport

def probe(port=None):
    c, t = connect(port)
    try:
        model = c.get_info(InfoEnum.DEVICETYPE)
        if model != 4096:
            raise ValueError(f'当前设备型号代码 {model}，不是 B1')
        packet = c._transceive(0x1a, b'\x01')
        if packet is None or len(packet.data) < 9:
            raise ValueError('无法读取纸卷，请检查纸仓')
        n = packet.data[8]
        code = bytes(packet.data[9:9+n]).decode('ascii')
        if code != PAPER['barcode']:
            raise ValueError('当前纸卷与四联纸模板不一致：' + code)
        return {'connected': True, 'model': 'B1', 'port': t._serial.port, 'paper': PAPER['name'], 'barcode': code}
    finally:
        t._serial.close()

def render(labels, settings=None):
    settings = settings or {}
    if not isinstance(labels, list) or not 1 <= len(labels) <= 4:
        raise ValueError('每版需要 1 到 4 张标签')
    if not any(lines is not None for lines in labels):
        raise ValueError('请先加入至少一张标签')
    for lines in labels:
        if lines is None: continue
        if len(lines) != 3 or any(not isinstance(s, str) or len(s) > 100 for s in lines):
            raise ValueError('标签必须为三行，每行不超过 100 字')
    im = Image.new('RGB', (400, 240), 'white')
    d = ImageDraw.Draw(im)
    for area, lines in zip(PAPER['inputAreas'], labels):
        if lines is None: continue
        x, y, w, h = [round(area[k]*8) for k in ('x', 'y', 'w', 'h')]
        size = int(settings.get('font', 22))
        fontfile = 'C:/Windows/Fonts/arial.ttf'
        if any(ord(c) > 0x3000 for s in lines for c in s):
            fontfile = 'C:/Windows/Fonts/msyh.ttc'
        while size >= 14:
            font = ImageFont.truetype(fontfile, size)
            if all(d.textlength(s, font=font) <= w-4 for s in lines):
                break
            size -= 1
        else:
            raise ValueError('文字过长，请缩短后打印')
        for i, s in enumerate(lines):
            d.text((x+w/2, y+h/2+(i-1)*30), s, font=font, fill='black', anchor='mm')
    return im

def calibration_page():
    paper=Image.new('RGB',(400,240),'white')
    draw=ImageDraw.Draw(paper)
    for y in (60,180):
        for x in (100,300):
            draw.rectangle((x-64,y-32,x+64,y+32),outline='black')
            draw.line((x-24,y,x+24,y),fill='black')
            draw.line((x,y-24,x,y+24),fill='black')
            for i in (-16,-8,8,16):
                draw.line((x+i,y-3,x+i,y+3),fill='black')
                draw.line((x-3,y+i,x+3,y+i),fill='black')
    return paper

def print_raster(labels,settings,calibration=False):
    paper=calibration_page() if calibration else render(labels,settings)
    dx,dy=(round(float(settings.get(k,0))*8) for k in ('offset_x','offset_y'))
    # Validate each sticker before clipping to the central 48 mm print head.
    for x in (0,200):
        for y in (0,120):
            box=ImageOps.invert(paper.crop((x,y,x+200,y+120))).getbbox()
            if not box:continue
            left,top,right,bottom=box
            if (left+dx<max(0,8-x) or right+dx>min(200,392-x)
                    or top+dy<0 or bottom+dy>120):
                raise ValueError('偏移会裁切标签，请缩小字号、缩短文字或减小偏移')
    raster=Image.new('RGB',(384,240),'white')
    raster.paste(paper,(dx-8,dy))
    # Match the bit conversion used by niimprint._encode_image.
    ink=ImageOps.invert(raster.convert('L')).convert('1')
    return ImageOps.invert(ink.convert('L')).convert('RGB')

def preview_page(labels,settings,calibration=False):
    page=Image.new('RGB',(400,240),'white')
    page.paste(print_raster(labels,settings,calibration),(8,0))
    return page

def print_sheet(labels, settings, calibration=False):
    image=print_raster(labels,settings,calibration)
    probe(settings.get('port') or None)
    c, t = connect(settings.get('port') or None)
    try:
        # Use upstream commands/bitmap encoder, adding bounded waits and checking
        # acknowledgements so disconnection cannot leave an endless retry loop.
        # B1 V4 sequence documented by eigger/hass-niimbot/docs/printing.md:
        # seven-byte PrintStart, six-byte SetPageSize including copies.
        # The older niimprintx defaults acknowledge but do not print on this B1.
        def checked(code, data):
            p = c._transceive(code, data)
            return p is not None and bool(p.data[0])
        for action in (lambda: c.set_label_density(int(settings.get('density', 3))),
                       lambda: c.set_label_type(1),
                       lambda: checked(1, struct.pack('>H',1)+bytes(5)), c.start_page_print,
                       lambda: checked(0x13, struct.pack('>HHH',image.height,image.width,1))):
            if not action():
                raise RuntimeError('打印机拒绝任务，请检查纸仓与纸张；请勿直接重复发送')
        for packet in c._encode_image(image):
            c._send(packet)
        if not c.end_page_print():
            raise RuntimeError('未收到页面确认，出纸结果不确定，请检查打印机')
        deadline = time.monotonic()+35
        while time.monotonic() < deadline:
            packet = c._transceive(0xa3, b'\x01', 16)
            if packet and len(packet.data) >= 4:
                page, progress, feed = struct.unpack('>HBB', packet.data[:4])
                if page >= 1 and progress == 100 and feed == 100:
                    if not c.end_print():
                        raise RuntimeError('页面完成，但结束确认失败，请检查出纸')
                    return {'status': 'completed', 'labels': 0 if calibration else sum(x is not None for x in labels), 'page': page}
            time.sleep(.25)
        raise RuntimeError('打印结束确认超时，请检查出纸结果后再决定是否重打')
    finally:
        t._serial.close()
