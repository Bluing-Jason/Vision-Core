"""Bilingual period report, using the sanitized reference styles.

Runtime uses standard-library OOXML only; template authoring/rendering is a
development task. Business text is always a literal string, never a formula.
"""
import datetime as dt
import os
import re
import struct
import zipfile
import zlib
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

from .report_language import text as report_text

S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/package/2006/relationships'
C = 'http://schemas.openxmlformats.org/drawingml/2006/chart'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
X = 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
ET.register_namespace('', S)
ET.register_namespace('r', R)
ET.register_namespace('c', C)
ET.register_namespace('a', A)
ET.register_namespace('xdr', X)
TEMPLATE = Path(__file__).with_name('assets') / 'report_template.xlsx'
REVIEW = {'confirmed': '已確認', 'false_alarm': '誤報', 'pending': '待覆核'}
_BAD_XML = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def _el(parent, ns, tag, value=None, **attrs):
    e = ET.SubElement(parent, '{%s}%s' % (ns, tag), {k: str(v) for k, v in attrs.items()})
    if value is not None:
        e.text = str(value)
    return e


def _xml(e):
    # OPC package metadata uses its namespace as the default. Some readers
    # reject prefixed Types/Relationships roots even though XML parsers accept them.
    ns=e.tag[1:].split('}')[0]
    if ns in (CT,P):ET.register_namespace('',ns)
    try:
        return ET.tostring(e, encoding='utf-8', xml_declaration=True)
    finally:
        if ns in (CT,P):ET.register_namespace('',S)


def _text(value):
    text=_BAD_XML.sub('', str(value if value is not None else ''))
    if len(text.encode('utf-16-le'))//2>32767:
        raise ReportWorkbookError('報表文字超過 Excel 每格 32,767 字元上限，請調整篩選條件')
    return text


class ReportWorkbookError(ValueError):
    """Only fixed, non-sensitive report failure messages may reach the UI."""


def _serial(value):
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        value = dt.datetime.combine(value, dt.time())
    if value.tzinfo:
        value = value.astimezone(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None)
    return (value - dt.datetime(1899, 12, 30)).total_seconds() / 86400


def _detail_height(event, include_images, language='zh-Hant'):
    def lines(value, width):
        return sum(max(1, (sum(2 if ord(c)>255 else 1 for c in part)+width-1)//width)
                   for part in _text(value).split('\n'))
    types = (event.get('types_en') or event['types']) if language == 'en' else event['types']
    n=max(lines(event['description'],48),lines((', ' if language == 'en' else '、').join(types),24),
          lines(event['device'],28),lines(event['point'],22))
    return min(409,max(132 if include_images else 54,18*n+14))


class _Sheet:
    def __init__(self, widths, hidden=(), freeze=False):
        self.root = ET.Element('{%s}worksheet' % S)
        props = _el(self.root, S, 'sheetPr')
        _el(props, S, 'pageSetUpPr', fitToPage=1)
        views = _el(self.root, S, 'sheetViews')
        v = _el(views, S, 'sheetView', workbookViewId=0, showGridLines=0)
        if freeze:
            _el(v, S, 'pane', ySplit=8, topLeftCell='A9', activePane='bottomLeft', state='frozen')
            _el(v, S, 'selection', pane='bottomLeft', activeCell='A9', sqref='A9')
        _el(self.root, S, 'sheetFormatPr', defaultRowHeight=22)
        cols = _el(self.root, S, 'cols')
        for i, w in enumerate(widths, 1):
            _el(cols, S, 'col', min=i, max=i, width=w, customWidth=1, hidden=int(i in hidden))
        self.data = _el(self.root, S, 'sheetData')
        self.rows, self.merges = {}, []

    def height(self, row, height):
        self._row(row).set('ht', str(height))
        self._row(row).set('customHeight', '1')

    def _row(self, row):
        if row not in self.rows:
            self.rows[row] = ET.Element('{%s}row' % S, r=str(row))
        return self.rows[row]

    def cell(self, ref, value='', style=0, formula=None):
        row = int(re.search(r'\d+$', ref).group())
        c = _el(self._row(row), S, 'c', r=ref, s=style)
        if formula:
            _el(c, S, 'f', formula.lstrip('='))
            _el(c, S, 'v', value)
        elif isinstance(value, (float, int)):
            _el(c, S, 'v', value)
        else:
            c.set('t', 'inlineStr')
            e = _el(_el(c, S, 'is'), S, 't', _text(value))
            e.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')

    def merge(self, ref, value='', style=0):
        self.merges.append(ref)
        start, end = ref.split(':')
        c1, r1 = re.match(r'([A-Z]+)(\d+)', start).groups()
        c2, r2 = re.match(r'([A-Z]+)(\d+)', end).groups()
        # Reference merges never span beyond single-letter columns.
        for row in range(int(r1), int(r2) + 1):
            for col in range(ord(c1), ord(c2) + 1):
                cr = chr(col) + str(row)
                self.cell(cr, value if cr == start else '', style)

    def finish(self, filter_ref=None, drawing=False):
        for row in sorted(self.rows):
            # Excel requires cells in column order, including merged placeholders.
            r = self.rows[row]
            r[:] = sorted(r, key=lambda c: sum((ord(x)-64)*26**i for i,x in enumerate(re.match('[A-Z]+',c.get('r')).group()[::-1])))
            self.data.append(r)
        if filter_ref:
            _el(self.root, S, 'autoFilter', ref=filter_ref)
        if self.merges:
            m = _el(self.root, S, 'mergeCells', count=len(self.merges))
            for ref in self.merges:
                _el(m, S, 'mergeCell', ref=ref)
        _el(self.root, S, 'pageMargins', left=.3, right=.3, top=.4, bottom=.4, header=.2, footer=.2)
        _el(self.root, S, 'pageSetup', paperSize=9, orientation='landscape', fitToWidth=1, fitToHeight=0)
        if drawing:
            _el(self.root, S, 'drawing', **{'{%s}id' % R: 'rId1'})
        return _xml(self.root)


def _template_styles():
    with zipfile.ZipFile(TEMPLATE) as z:
        style_bytes = z.read('xl/styles.xml')
        maps = []
        for i in [1, 2]:
            tree = ET.fromstring(z.read('xl/worksheets/sheet%d.xml' % i))
            maps.append({c.get('r'): c.get('s', '0') for c in tree.findall('.//{%s}c' % S)})
    o, d = maps
    return style_bytes, {
        'title': o['A2'], 'note': o['A3'], 'label': o['A6'], 'kpi': o['A7'],
        'section': o['A12'], 'head': o['A13'], 'body': o['A14'],
        'stripe': o['A15'], 'number': o['D14'], 'number_stripe': o['D15'],
        'date': o['I28'], 'detail_title': d['A1'], 'meta': d['A4'],
        'dtbody': d['I9'], 'dtstripe': d['I10'], 'dtcenter': d['F9'],
        'dtcenter_stripe': d['F10'], 'datetime': d['B9'],
        'datetime_stripe': d['B10'], 'id': d['A9'], 'id_stripe': d['A10'],
    }


def _relationships(items):
    root = ET.Element('{%s}Relationships' % P)
    for ident, kind, target in items:
        _el(root, P, 'Relationship', Id=ident, Type=R+'/'+kind, Target=target)
    return _xml(root)


def _marker(parent, name, col, row, x=0, y=0):
    e = _el(parent, X, name)
    for key, val in [('col', col), ('colOff', x), ('row', row), ('rowOff', y)]:
        _el(e, X, key, val)


def _image(data):
    if data[:8] == b'\x89PNG\r\n\x1a\n' and len(data) >= 24:
        pos=8;seen_header=seen_data=seen_end=False
        while pos+12<=len(data):
            n=struct.unpack('>I',data[pos:pos+4])[0]
            kind=data[pos+4:pos+8];stop=pos+12+n
            if stop>len(data):raise ValueError('truncated PNG')
            if zlib.crc32(data[pos+4:pos+8+n])&0xffffffff != struct.unpack('>I',data[pos+8+n:stop])[0]:raise ValueError('invalid PNG CRC')
            if not seen_header:
                if kind!=b'IHDR' or n!=13:raise ValueError('invalid PNG header')
                seen_header=True
            if kind==b'IDAT':seen_data=True
            if kind==b'IEND':
                if n!=0 or stop!=len(data):raise ValueError('invalid PNG end')
                seen_end=True;break
            pos=stop
        if not (seen_header and seen_data and seen_end):raise ValueError('incomplete PNG')
        w, h = struct.unpack('>II', data[16:24])
        ext = 'png'
    elif data[:2] == b'\xff\xd8':
        if data[-2:]!=b'\xff\xd9' or b'\xff\xda' not in data:raise ValueError('incomplete JPEG')
        i, w, h = 2, 0, 0
        while i + 4 < len(data):
            if data[i] != 255:
                raise ValueError('invalid JPEG')
            while i < len(data) and data[i] == 255:
                i += 1
            marker = data[i]; i += 1
            if marker in (0xd8, 0xd9, 0x01) or 0xd0 <= marker <= 0xd7:
                continue
            n = struct.unpack('>H', data[i:i+2])[0]
            if n < 2 or i+n > len(data):
                raise ValueError('invalid JPEG')
            if marker in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf):
                h, w = struct.unpack('>HH', data[i+3:i+7]); break
            if marker == 0xda:
                break
            i += n
        ext = 'jpeg'
    else:
        raise ValueError('unsupported image')
    if not (0 < w <= 30000 and 0 < h <= 30000 and w*h<=40000000):
        raise ValueError('invalid image dimensions')
    return ext, w, h


def _picture(root, rid, index, row, width, height, language='zh-Hant'):
    anchor = _el(root, X, 'oneCellAnchor')
    _marker(anchor, 'from', 7, row-1, 38100, 57150)
    _el(anchor, X, 'ext', cx=round(width*9525), cy=round(height*9525))
    pic = _el(anchor, X, 'pic')
    non = _el(pic, X, 'nvPicPr')
    _el(non, X, 'cNvPr', id=index, name=report_text('抓拍圖', language) + ' %d' % index)
    _el(_el(non, X, 'cNvPicPr'), A, 'picLocks', noChangeAspect=1)
    fill = _el(pic, X, 'blipFill')
    _el(fill, A, 'blip', **{'{%s}embed' % R: rid})
    _el(_el(fill, A, 'stretch'), A, 'fillRect')
    sp = _el(pic, X, 'spPr')
    _el(_el(sp, A, 'prstGeom', prst='rect'), A, 'avLst')
    _el(anchor, X, 'clientData')


def _chart(days, first_row, language='zh-Hant'):
    root = ET.Element('{%s}chartSpace' % C)
    chart = _el(root, C, 'chart'); plot = _el(chart, C, 'plotArea')
    _el(plot, C, 'layout')
    line = _el(plot, C, 'lineChart'); _el(line, C, 'grouping', val='standard')
    ser = _el(line, C, 'ser'); _el(ser,C,'idx',val=0); _el(ser,C,'order',val=0)
    _el(_el(ser,C,'tx'),C,'v',report_text('警報宗數', language))
    sp = _el(ser,C,'spPr'); ln = _el(sp,A,'ln',w=25400)
    _el(_el(ln,A,'solidFill'),A,'srgbClr',val='2587AD')
    _el(_el(ser,C,'marker'),C,'symbol',val='none')
    for container, kind, col, cache_name, values in [
            ('cat','strRef','P','strCache',[x['date'][5:] for x in days]),
            ('val','numRef','M','numCache',[x['count'] for x in days])]:
        ref = _el(_el(ser,C,container),C,kind)
        _el(ref,C,'f',"'%s'!$%s$%d:$%s$%d" % (report_text("報表總覽", language),col,first_row,col,first_row+len(days)-1))
        cache = _el(ref,C,cache_name)
        if kind == 'numRef': _el(cache,C,'formatCode','0')
        _el(cache,C,'ptCount',val=len(values))
        for i,v in enumerate(values): _el(_el(cache,C,'pt',idx=i),C,'v',v)
    _el(ser,C,'smooth',val=0); _el(line,C,'axId',val=10); _el(line,C,'axId',val=20)
    for kind, ident, cross, pos in [('catAx',10,20,'b'),('valAx',20,10,'l')]:
        ax = _el(plot,C,kind); _el(ax,C,'axId',val=ident)
        scaling=_el(ax,C,'scaling');_el(scaling,C,'orientation',val='minMax')
        if kind=='valAx':_el(scaling,C,'min',val=0)
        _el(ax,C,'delete',val=0); _el(ax,C,'axPos',val=pos)
        if kind == 'valAx': _el(ax,C,'majorGridlines'); _el(ax,C,'numFmt',formatCode='0',sourceLinked=0)
        _el(ax,C,'tickLblPos',val='nextTo'); _el(ax,C,'crossAx',val=cross); _el(ax,C,'crosses',val='autoZero')
        if kind == 'catAx': _el(ax,C,'lblAlgn',val='ctr'); _el(ax,C,'lblOffset',val=100); _el(ax,C,'tickLblSkip',val=max(1,len(days)//14))
        else:
            _el(ax,C,'crossBetween',val='between')
            _el(ax,C,'majorUnit',val=max(1,(max((x['count'] for x in days),default=0)+4)//5))
    _el(chart,C,'plotVisOnly',val=0); _el(chart,C,'dispBlanksAs',val='zero')
    return _xml(root)


def write_report(output_path, context, events, snapshots, include_images=True, progress=None):
    """Write a snapshot report atomically. Caller owns tenant and path validation."""
    language = context.get('language', 'zh-Hant')
    t = lambda value: report_text(value, language)
    detail_name = t('事件詳細記錄')
    styles, st = _template_styles()
    total = len(events); end = max(9, total+8)
    ov = _Sheet(([9,9,9,10,12,11,12] if language == 'en' else [9]*7)+[3]+[9]*8, hidden=(16,))
    de = _Sheet([16 if language == 'en' else 12,23,28,22,24,14,10 if language == 'en' else 8,42,48], freeze=True)
    ov.merge('A2:O2',t('AI 智能監察期間報表'),st['title']); ov.height(2,44)
    ov.merge('A3:O3',f"{context['tenant_name']} · {context['start_date']} {'to' if language == 'en' else '至'} {context['end_date']}",st['note']);ov.height(3,28)
    ov.merge('A4:O4',f"{context['scope_label']} · {'Exported at (Hong Kong): ' if language == 'en' else '匯出時間（香港）：'}{context['generated_at'].replace('T',' ')[:19]}",st['note']);ov.height(4,32)
    summary = context['summary']
    for a,b,label,key,formula in [
        ('A','C',t('觸發警報總數'),'total',f"COUNTA('{detail_name}'!A9:A{end})"),
        ('E','G',t('已確認'),'confirmed',f'COUNTIF(\'{detail_name}\'!F9:F{end},"{t("已確認")}")'),
        ('I','K',t('誤報'),'false_alarm',f'COUNTIF(\'{detail_name}\'!F9:F{end},"{t("誤報")}")'),
        ('M','O',t('待覆核'),'pending',f'COUNTIF(\'{detail_name}\'!F9:F{end},"{t("待覆核")}")')]:
        ov.merge(f'{a}6:{b}6',label,st['label']);ov.merge(f'{a}7:{b}7','',st['kpi']);ov.merge(f'{a}8:{b}8','',st['label'])
        # Replace only the anchor to avoid duplicate XML cells.
        anchor=next(c for c in ov.rows[7] if c.get('r')==f'{a}7');ov.rows[7].remove(anchor)
        ov.cell(f'{a}7',summary[key],st['kpi'],formula)
    for r,h in [(6,26),(7,34),(8,10),(10,30),(12,30),(13,30)]:ov.height(r,h)
    prev = summary.get('previous_total',0); change = summary.get('change_percent')
    start=dt.date.fromisoformat(context['start_date']); finish=dt.date.fromisoformat(context['end_date']); span=(finish-start).days+1
    comp=f"上期 {start-dt.timedelta(days=span)} 至 {start-dt.timedelta(days=1)}：{prev} 宗；"
    comp += '上期為 0，不計算變動百分比。' if change is None else f'本期變動 {change:+.1f}%。'
    if language == 'en':
        comp = f'Previous period {start-dt.timedelta(days=span)} to {start-dt.timedelta(days=1)}: {prev} alerts. '
        comp += 'Percentage change not calculated because the previous total is 0.' if change is None else f'Change this period: {change:+.1f}%.'
    ov.merge('A10:O10',comp,st['note'])
    ov.merge('A12:G12',t('01 警報類型分析'),st['section']);ov.merge('I12:O12',t('02 每日警報趨勢'),st['section'])
    ov.merge('A13:C13',t('警報類型'),st['head'])
    for col,label in zip('DEFG',[t('總數'),t('已確認'),t('誤報'),t('待覆核')]):ov.cell(f'{col}13',label,st['head'])
    types=context['types']
    for i,item in enumerate(types):
        row=14+i;ov.height(row,32);stripe='_stripe' if i%2 else ''
        ov.merge(f'A{row}:C{row}',item.get('name_en',item['name']) if language == 'en' else item['name'],st['stripe' if i%2 else 'body'])
        for col,key in zip('DEFG',['total','confirmed','false_alarm','pending']):ov.cell(f'{col}{row}',item[key],st['number'+stripe])
    if not types:ov.merge('A14:G14',t('此範圍沒有警報事件。'),st['body'])
    lower=max(26,16+len(types));head=lower+1;first=lower+2
    for range_,title in [(f'A{lower}:G{lower}',t('03 點位警報統計')),(f'I{lower}:O{lower}',t('每日警報明細'))]:ov.merge(range_,title,st['section'])
    ov.height(lower,30);ov.height(head,30)
    ov.merge(f'A{head}:B{head}',t('點位'),st['head']);ov.merge(f'C{head}:E{head}',t('裝置'),st['head'])
    ov.cell(f'F{head}',t('警報數'),st['head']);ov.cell(f'G{head}',t('待覆核'),st['head'])
    ov.merge(f'I{head}:L{head}',t('日期'),st['head']);ov.merge(f'M{head}:O{head}',t('警報宗數'),st['head'])
    pending=defaultdict(int)
    for e in events:
        if e['review']=='pending':pending[(e['device'],e['point'])]+=1
    for i,item in enumerate(context['points']):
        row=first+i;ov.height(row,42);b=st['stripe' if i%2 else 'body'];n=st['number_stripe' if i%2 else 'number']
        ov.merge(f'A{row}:B{row}',item['point'],b);ov.merge(f'C{row}:E{row}',item['device'],b)
        ov.cell(f'F{row}',item['count'],n);ov.cell(f'G{row}',item.get('pending',pending[(item['device'],item['point'])]),n)
    if not context['points']:ov.merge(f'A{first}:G{first}',t('此範圍沒有點位事件。'),st['body'])
    for i,item in enumerate(context['days']):
        row=first+i;ov.height(row,max(float(ov._row(row).get('ht','28')),28))
        ov.merge(f'I{row}:L{row}',_serial(item['date']),st['date'])
        ov.merge(f'M{row}:O{row}','',st['number'])
        anchor=next(c for c in ov.rows[row] if c.get('r')==f'M{row}');ov.rows[row].remove(anchor)
        ov.cell(f'M{row}',item['count'],st['number'],f'COUNTIFS(\'{detail_name}\'!B9:B{end},">="&I{row},\'{detail_name}\'!B9:B{end},"<"&I{row}+1)')
        ov.cell(f'P{row}',item['date'][5:])
    footer=max(43,first+max(len(context['days']),len(context['points']))+1)
    basis=t('平台首次記錄時間（同步事件保留來源建立時間）') if context['time_basis']=='recorded' else t('事件發生時間')
    ov.merge(f'A{footer}:O{footer}',(f'Based on {basis} (Hong Kong). Confirmed is a review result; it does not mean on-site action is complete.' if language == 'en' else f'按{basis}（香港）統計。已確認表示覆核結果，不代表已完成現場處理。'),st['note']);ov.height(footer,34)
    ov.merge(f'A{footer+1}:O{footer+1}',t('每宗事件可有多個警報類型，類型合計可能大於事件总數。數量每宗固定為 1。'),st['note']);ov.height(footer+1,28)
    de.merge('A1:I2',t('事件詳細記錄'),st['detail_title']);de.height(1,25);de.height(2,25)
    de.merge('A3:I3',(f'One row per event with its snapshot. Total: {total} events. Quantity counts alert events.' if language == 'en' else f'每宗事件一行，附對應抓拍圖。共 {total} 宗；數量為警報事件數。'),st['note']);de.height(3,26)
    for row,label,value in [(4,t('匯出時間'),context['generated_at'].replace('T',' ')[:19]+(' (Hong Kong)' if language == 'en' else '（香港）')),(5,t('篩選日期'),f"{context['start_date']} {'to' if language == 'en' else '至'} {context['end_date']} · {basis}"),(6,t('客戶'),context['tenant_name']),(7,t('裝置範圍'),context['scope_label'])]:
        de.cell(f'A{row}',label,st['meta']);de.merge(f'B{row}:I{row}',value,st['note']);de.height(row,27)
    for col,label in zip('ABCDEFGHI',[t('編號'),t('時間（香港）'),t('裝置'),t('點位'),t('警報類型'),t('覆核'),t('數量'),t('抓拍圖'),t('AI 描述')]):de.cell(col+'8',label,st['head'])
    de.height(8,30)
    drawing=ET.Element('{%s}wsDr' % X);images=[];image_bytes=0
    if progress:progress(0,total)
    for i,e in enumerate(events):
        row=i+9;stripe='_stripe' if i%2 else '';b=st['dtstripe' if i%2 else 'dtbody'];center=st['dtcenter'+stripe]
        de.height(row,_detail_height(e,include_images,language))
        values=[str(e['id']),_serial(e['time']),e['device'],str(e['point']),(', ' if language == 'en' else '、').join(e.get('types_en', e['types']) if language == 'en' else e['types']),t(REVIEW[e['review']]),1,t('未有抓拍圖') if include_images else t('未附抓拍圖'),e['description']]
        image=None
        if include_images and e['id'] in snapshots and snapshots[e['id']].get('note'):
            values[7]=t(snapshots[e['id']]['note'])
        elif include_images and e['id'] in snapshots:
            try:
                path=Path(snapshots[e['id']]['path'])
                if not path.is_file() or path.stat().st_size>5*1024*1024:raise ValueError('image size')
                with path.open('rb') as f:raw=f.read(5*1024*1024+1)
                if len(raw)>5*1024*1024 or image_bytes+len(raw)>250*1024*1024:raise ValueError('image size')
                ext,w,h=_image(raw);scale=min(280/w,158/h);image=(ext,raw,w*scale,h*scale)
                image_bytes+=len(raw);values[7]=''
            except (OSError,ValueError,IndexError,struct.error):values[7]=t('抓拍圖無法讀取')
        for col,value in zip('ABCDEFGHI',values):
            style=st['id'+stripe] if col=='A' else st['datetime'+stripe] if col=='B' else center if col in 'FG' else b
            de.cell(f'{col}{row}',value,style)
        if image:
            ext,raw,w,h=image;idx=len(images)+1;images.append((ext,raw))
            _picture(drawing,f'rId{idx}',idx,row,w,h,language)
        if progress:progress(i+1,total)
    chartdrawing=ET.Element('{%s}wsDr' % X);anchor=_el(chartdrawing,X,'twoCellAnchor')
    _marker(anchor,'from',8,12);_marker(anchor,'to',15,23)
    frame=_el(anchor,X,'graphicFrame',macro='');non=_el(frame,X,'nvGraphicFramePr');_el(non,X,'cNvPr',id=1,name=t('每日警報趨勢'));_el(non,X,'cNvGraphicFramePr')
    transform=_el(frame,X,'xfrm');_el(transform,A,'off',x=0,y=0);_el(transform,A,'ext',cx=0,cy=0)
    graph=_el(frame,A,'graphic');gd=_el(graph,A,'graphicData',uri=C);_el(gd,C,'chart',**{'{%s}id'%R:'rId1'});_el(anchor,X,'clientData')
    wb=ET.Element('{%s}workbook'%S);sheets=_el(wb,S,'sheets')
    for i,name in enumerate([t('報表總覽'),t('事件詳細記錄')],1):_el(sheets,S,'sheet',name=name,sheetId=i,**{'{%s}id'%R:f'rId{i}'})
    names=_el(wb,S,'definedNames');_el(names,S,'definedName',f"'{detail_name}'!$8:$8",name='_xlnm.Print_Titles',localSheetId=1)
    _el(wb,S,'calcPr',calcId=191029,fullCalcOnLoad=1)
    content=ET.Element('{%s}Types'%CT)
    for ext,mime in [('rels','application/vnd.openxmlformats-package.relationships+xml'),('xml','application/xml'),('png','image/png'),('jpeg','image/jpeg')]:_el(content,CT,'Default',Extension=ext,ContentType=mime)
    for name,mime in [('workbook','sheet.main'),('styles','styles'),('worksheets/sheet1','worksheet'),('worksheets/sheet2','worksheet'),('charts/chart1','drawingml.chart'),('drawings/drawing1','drawing'),('drawings/drawing2','drawing')]:
        if name=='drawings/drawing2' and not images:continue
        ct=('application/vnd.openxmlformats-officedocument.'+mime+'+xml') if mime=='drawingml.chart' else ('application/vnd.openxmlformats-officedocument.spreadsheetml.'+mime+'+xml') if mime!='drawing' else 'application/vnd.openxmlformats-officedocument.drawing+xml'
        _el(content,CT,'Override',PartName='/xl/'+name+'.xml',ContentType=ct)
    parts={'[Content_Types].xml':_xml(content),'_rels/.rels':_relationships([('rId1','officeDocument','xl/workbook.xml')]),'xl/workbook.xml':_xml(wb),'xl/_rels/workbook.xml.rels':_relationships([('rId1','worksheet','worksheets/sheet1.xml'),('rId2','worksheet','worksheets/sheet2.xml'),('rId3','styles','styles.xml')]),'xl/styles.xml':styles,'xl/worksheets/sheet1.xml':ov.finish(drawing=True),'xl/worksheets/sheet2.xml':de.finish(filter_ref=f'A8:I{total+8}',drawing=bool(images)),'xl/worksheets/_rels/sheet1.xml.rels':_relationships([('rId1','drawing','../drawings/drawing1.xml')]),'xl/drawings/drawing1.xml':_xml(chartdrawing),'xl/drawings/_rels/drawing1.xml.rels':_relationships([('rId1','chart','../charts/chart1.xml')]),'xl/charts/chart1.xml':_chart(context['days'],first,language)}
    if images:
        parts['xl/worksheets/_rels/sheet2.xml.rels']=_relationships([('rId1','drawing','../drawings/drawing2.xml')])
        parts['xl/drawings/drawing2.xml']=_xml(drawing)
        parts['xl/drawings/_rels/drawing2.xml.rels']=_relationships([(f'rId{i}','image',f'../media/image{i}.{ext}') for i,(ext,_) in enumerate(images,1)])
        for i,(ext,raw) in enumerate(images,1):parts[f'xl/media/image{i}.{ext}']=raw
    destination=os.path.abspath(output_path);os.makedirs(os.path.dirname(destination),exist_ok=True)
    # A persisted job can recover this exact temporary name after a crash.
    tmp=destination+'.writing'
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'wb') as f:
            with zipfile.ZipFile(f,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
                for index,(name,raw) in enumerate(parts.items()):
                    if progress and index%20==0:progress(total,total)
                    z.writestr(name,raw)
            f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o600);os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
