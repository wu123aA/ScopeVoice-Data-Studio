"""Generate display and speech suggestions only. No changes to ASR fields."""
import re
from decimal import Decimal
small="zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
tens="_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
def cardinal(n):
    if n<20:return small[n]
    if n<100:return tens[n//10]+(' '+small[n%10] if n%10 else '')
    for k,label in ((10**9,'billion'),(10**6,'million'),(1000,'thousand'),(100,'hundred')):
        if n>=k:return cardinal(n//k)+' '+label+(' '+cardinal(n%k) if n%k else '')

def number(m):
    sign,num,prefix,unit=m.groups()
    integer,_,frac=num.partition('.')
    word=cardinal(int(integer)) if 0<len(integer)<13 else ' '.join(small[int(x)] for x in integer) or 'zero'
    if frac:word+=' point '+' '.join(small[int(x)] for x in frac)
    if unit:
        word+=' '+{'m':'milli','M':'mega','k':'kilo','G':'giga','u':'micro','μ':'micro','µ':'micro','n':'nano','p':'pico','':''}[prefix]
        word+={'V':'volt','s':'second','A':'ampere','Hz':'hertz','Ω':'ohm','F':'farad'}[unit]
        if unit!='Hz' and Decimal(num)!=1:word+='s'
    return {'−':'minus ','-':'minus ','+':'plus ','':''}[sign]+word

def _legacy(text,custom):
    version='v1'
    glossary={w:' '.join(w) for w in ('AC','DC','FFT','SPI','MOSI','MISO','CAN','I2C','USB','UART')}
    glossary.update(custom)
    if version=="v2":
        text=re.sub(r'\bCH([0-9]+)\b',r'channel \1',text)
        text=re.sub(r'(?<=\w)\s*/\s*(?:div|division)\b',' per division',text,flags=re.I)
    text=re.sub(r'(?<![\w.])([−+-]?)([0-9]*\.[0-9]+|[0-9]+)(?:\s*([mMkGuµμnp]?)(Hz|V|s|A|Ω|F))?(?!\w)',number,text)
    return re.sub(r'[A-Za-z][A-Za-z0-9]*',lambda m:glossary.get(m[0],m[0]),text)


import json
from pathlib import Path
from functools import lru_cache
SEED=json.loads(Path(__file__).with_name('lexicon_seed.json').read_text('utf8'))
PREFIX={'m':'milli','M':'mega','k':'kilo','G':'giga','u':'micro','μ':'micro','µ':'micro','n':'nano','p':'pico','':''}
UNITS={p+u:pre+unit for p,pre in PREFIX.items() for u,unit in {
    'V':'volt','A':'ampere','Hz':'hertz','Ω':'ohm','Ω':'ohm','s':'second','F':'farad',
    'W':'watt','Sa/s':'sample','bps':'bit','Vpp':'volt','Vrms':'volt'}.items()}
UNITS.update({'%':'percent','％':'percent','dB':'decibel','dBm':'D B M','dBµV':'D B microvolt','dBμV':'D B microvolt','°':'degree','x':'time','×':'time','X':'time'})
UNIT_PATTERN='|'.join(re.escape(k) for k in sorted(UNITS,key=len,reverse=True))
NUM=re.compile(r'(?<![\w.])(?P<sign>[＋﹢+−–－﹣±-]?)\s*(?P<val>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]*\.[0-9]+|[0-9]+))'
               r'(?:(?:[eE]|\s*[×x]\s*10\^)(?P<exp>[＋﹢+−–－﹣-]?[0-9]+))?'
               r'(?:\s*(?P<unit>'+UNIT_PATTERN+r')(?!\w))?(?P<div>\s*/\s*(?i:div|division)\b)?(?!\w)')
SIGN={'−':'minus ','-':'minus ','﹣':'minus ','–':'minus ','－':'minus ','+':'plus ','＋':'plus ','﹢':'plus ','±':'plus or minus ','':''}

def integer_digits(n):
    if not n:return 'zero'
    if len(n)>12 or (len(n)>1 and n.startswith('0')):return ' '.join(small[int(x)] for x in n)
    return cardinal(int(n))

def expand(m):
    v=m['val'].replace(',','')
    integer,_,frac=v.partition('.')
    result=SIGN[m['sign']]+integer_digits(integer)
    if frac:result+=' point '+' '.join(small[int(x)] for x in frac)
    exp=m['exp']
    if exp:
        prefix=exp[0] if exp[0] in SIGN else ''
        result+=' times ten to the power of '+SIGN[prefix]+integer_digits(exp[len(prefix):])
    unit=m['unit']
    if unit:
        base=UNITS[unit]
        singular=Decimal(v)==1 and (not exp or set(exp.lstrip(''.join(SIGN)))=={'0'})
        result+=' '+base
        if not singular and not base.endswith(('hertz','percent','D B M')):result+='s'
        if unit.endswith(('Sa/s','bps')):result+=' per second'
        if unit.endswith('Vpp'):result+=' peak to peak'
        if unit.endswith('Vrms'):result+=' R M S'
    if m['div']:result+=' per division'
    return m[0][:len(m[0])-len(m[0].lstrip())]+result

def standard(text):
    # Device identifiers must be processed before numeric magnitudes.
    def tag(m):
        prefix=m[1]
        return {'CH':'channel','FFT':'F F T','MATH':'math','REF':'reference','WAV':'waveform','USER':'user','FILTER':'filter'}.get(prefix,prefix)+' '+integer_digits(m[2])
    text=re.sub(r'\b(CH|FFT|MATH|REF|WAV|USER|FILTER|D|B|X|Y|trace)([0-9]+)\b',tag,text)
    text=re.sub(r'\bRS[ -]?232(C?)\b',lambda m:'R S two three two'+(' C' if m[1] else ''),text)
    text=NUM.sub(expand,text)
    text=re.sub(r'\b(dB[µμ]V|dBm|dB)\b',lambda m:UNITS[m[0]]+('' if m[0]=='dBm' else 's'),text)
    return re.sub(r'(?<!\w)('+UNIT_PATTERN+r')\s*/\s*(?:div|division)\b',lambda m:UNITS[m[1]]+'s per division',text)

RAW=re.compile(r'(?i)\b[0-9a-f]{32,}\b')
SCPI=re.compile(r'\b(?:[A-Za-z][A-Za-z_0-9]*:){2,}[A-Za-z][A-Za-z0-9_]*\b')
HEX=re.compile(r'\b0[xX][0-9A-Fa-f]+\b')
BUS_LINE=re.compile(r'\bCAN_?[HL]\b')

def ambiguities(spoken):
    if RAW.search(spoken):return '原始字节长串，需指定单条完整读法'
    if SCPI.search(spoken):return 'SCPI 路径需指定读法'
    if HEX.search(spoken):return '十六进制数需核对逐位读法'
    if BUS_LINE.search(spoken):return 'CAN 信号线需核对高低电平与字母读法'
    if re.search(r'[0-9²±µμΩ％%×/]|(?<!\w)(?:[mkMGnp]?(?:Hz|Vpp|Vrms|bps)|[mkMGnp][AVsW]|dBm?)\b',spoken):
        return '数字、单位、标识符或分隔符未完整展开'
    if re.search(r'(?:\b[A-Za-z]+:){2,}',spoken):return '指令代码需核对'
    return ''

@lru_cache(maxsize=3000)
def term_pattern(term,sensitive=True):
    left=r'(?<![a-zA-Z0-9_])' if term[0].isascii() and term[0].isalnum() else ''
    right=r'(?![a-zA-Z0-9_])' if term[-1].isascii() and term[-1].isalnum() else ''
    return re.compile(left+re.escape(term)+right,0 if sensitive else re.IGNORECASE)

def matches(rule,text):
    token=rule['term']
    if rule['context'] and rule['context'].casefold() not in text.casefold():return
    for m in term_pattern(token,rule['sensitive']).finditer(text):
        if token=='CAN' and m[0]!='CAN':continue
        yield m

def spoken_form(r,lang):
    if lang in ('zh','mixed') and r[lang]:return r[lang]
    if r['mode']=='spell':
        return ' '.join(small[int(c)] if c in '0123456789' else c for c in r['term'] if c.isalnum())
    return r['en']

def reading(text,custom,version='v2',rules=None,lang='en'):
    if version=='v1':return _legacy(text,custom)
    if rules is None:rules=SEED
    # Protect literal code blocks from partial number or acronym expansion.
    found=[(-1500,-len(m[0]),m.start(),m.end(),m[0]) for pattern in (RAW,SCPI,HEX) for m in pattern.finditer(text)]
    for k,v in custom.items():
        for m in term_pattern(k).finditer(text):
            found.append((-2000,-len(k),m.start(),m.end(),v))
    for rule in rules:
        if not rule['enabled'] or lang not in rule['languages'].split(','):continue
        for m in matches(rule,text):
            found.append((-rule['priority'],-len(rule['term']),m.start(),m.end(),spoken_form(rule,lang)))
    # Never transform administrator replacements a second time.
    used=bytearray(len(text)); chosen=[]
    for _,_,left,right,replacement in sorted(found):
        if any(used[left:right]):continue
        used[left:right]=b'1'*(right-left)
        chosen.append((left,right,replacement))
    parts=[];i=0
    convert=standard if lang=='en' else str
    for left,right,replacement in sorted(chosen):
        parts.extend((convert(text[i:left]),replacement));i=right
    return ''.join((*parts,convert(text[i:])))

def language(item):
    code=(item['language'] or '').strip().lower()
    text=item['text']
    if code in ('mixed','mix','混合','中英混合','中英文混合','zh-en'):return 'mixed'
    if code in ('中文','zh','zh-cn','chinese'):return 'zh'
    if re.search('[一-鿿]',text):return 'mixed' if re.search('[a-zA-Z]',text) else 'zh'
    if code in ('英文','英语','english','en') or code.startswith('en-') or (not code and re.search('[a-zA-Z]',text)):return 'en'
    return 'other'
