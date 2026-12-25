"""Normalize supplier fields into the three lines approved by the user."""
import re
from decimal import Decimal

SCHEMA = 4

def compact(value):
    return str(value or '').replace('μ', 'µ').strip()

def power(value):
    value = compact(value)
    m = re.fullmatch(r'(\d+(?:\.\d+)?)mW', value)
    if m:
        return format((Decimal(m[1])/1000).normalize(), 'f')+'W'
    return value

def normalize(p):
    attrs = {}
    for x in p.get('paramVOList') or []:
        for k in (x.get('paramNameEn'), x.get('paramName')):
            attrs[k] = compact(x.get('paramValueEn') or x.get('paramValue'))
    def get(*keys):
        return next((attrs[k] for k in keys if attrs.get(k) not in (None, '', '-', '--')), '')
    def join(*values): return ' '.join(x for x in values if x)
    package = compact(p.get('encapStandard'))
    model = compact(p.get('productModel'))
    category = compact(p.get('catalogName')).lower()
    warnings = []
    if get('Resistance', '阻值') and ('resistor' in category or '电阻' in category):
        kind = get('Type', '电阻类型')
        translations = {'Thin Film Resistor':'薄膜', 'Thick Film Resistor':'厚膜',
                        'Metal Film Resistor':'金属膜', 'Metal Oxide Film Resistor':'金属氧化膜',
                        'Wirewound Resistor':'绕线', 'Metal Foil Resistor':'金属箔',
                        '薄膜电阻':'薄膜', '厚膜电阻':'厚膜'}
        kind = translations.get(kind, kind)
        if not kind: warnings.append('电阻资料没有明确的薄膜／厚膜类型，请补充确认')
        line1 = join(get('Resistance', '阻值'), get('Tolerance', '精度'), kind)
        line2 = join(package, power(get('Power(Watts)', 'Power Rating', '功率')))
        family = '电阻'
    elif get('Capacitance', '容值') and ('capacitor' in category or '电容' in category):
        line1 = join(get('Capacitance', '容值'), get('Tolerance', '精度'), get('Voltage Rating', '额定电压'))
        line2 = join(package, get('Temperature Coefficient', '温度系数'))
        family = '电容'
    elif get('Inductance', '感值') and ('inductor' in category or '电感' in category):
        line1 = join(get('Inductance', '感值'), get('Tolerance', '精度'))
        line2 = join(package, get('Current Rating', 'Rated Current', '额定电流'))
        family = '电感'
    elif 'mosfet' in category or 'fets' in category:
        kind = get('Type', '类型')
        kind = {'N-Channel':'N沟道','P-Channel':'P沟道','N+P Channel':'N+P沟道'}.get(kind, kind)
        line1, line2, family = model, join(package, kind), 'MOS管'
    elif 'diode' in category:
        line1 = model
        line2 = join(package, get('Voltage - DC Reverse (Vr) (Max)', 'Voltage Rating'), get('Current - Rectified', 'Current - Average Rectified (Io)'))
        family = '二极管'
    elif 'bipolar' in category or 'transistor' in category:
        line1, line2, family = model, join(package, get('Transistor Type', 'Type')), '三极管'
    elif 'crystal' in category or 'oscillator' in category:
        line1 = join(get('Frequency', '频率'), get('Frequency Tolerance', '频率公差')) or model
        line2 = join(package, get('Load Capacitance', '负载电容'))
        family = '晶振'
    else:
        line1, line2, family = model, package, '型号标签'
    if not line1: warnings.append('缺少核心参数，请手动填写第一行')
    return {'schema': SCHEMA, 'code': p['productCode'], 'lines': [line1,line2,p['productCode']],
            'family': family, 'warnings': warnings,
            'model': model, 'package': package, 'brand': compact(p.get('brandNameEn')),
            'category': compact(p.get('catalogName')), 'attributes': {k:v for k,v in attrs.items() if k and v not in ('','-','--')},
            'datasheet': p.get('pdfUrl') or '', 'source_url': 'https://wmsc.lcsc.com/ftps/wm/product/detail?productCode='+p['productCode']}
