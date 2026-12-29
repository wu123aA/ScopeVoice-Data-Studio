from test_api import ROOT,ADMIN,HEADERS,TEST_DATA,preview,corpus,sheet,items,commit,ok,sql
import pytest,json,csv,sqlite3,io,base64
from fastapi.testclient import TestClient
from fastapi import FastAPI
from pathlib import Path
OUT=ROOT/'artifacts/v054'
CASES={
'500 mV':'five hundred millivolts','1 V':'one volt','1.25 V':'one point two five volts','-1.25 V':'minus one point two five volts',
'0.05 V':'zero point zero five volts','10 MHz':'ten megahertz','10 μs/div':'ten microseconds per division',
'CH1':'channel one','CH2':'channel two','50%':'fifty percent','1 µV':'one microvolt','2 μV':'two microvolts','1kV':'one kilovolt',
'2 A':'two amperes','3mA':'three milliamperes','4 μA':'four microamperes','1 Hz':'one hertz','2 kHz':'two kilohertz',
'1 GHz':'one gigahertz','1 s':'one second','2 ms':'two milliseconds','3 µs':'three microseconds','4 ns':'four nanoseconds',
'5 ps':'five picoseconds','50 Ω':'fifty ohms','2 kΩ':'two kiloohms','1 MΩ':'one megaohm','2 dB':'two decibels','3 dBm':'three D B M',
'1 V/div':'one volt per division','2mV / div':'two millivolts per division','1 s/div':'one second per division',
'2 ms/div':'two milliseconds per division','3µs/div':'three microseconds per division','1 Sa/s':'one sample per second',
'2kSa/s':'two kilosamples per second','3 MSa/s':'three megasamples per second','4 GSa/s':'four gigasamples per second',
'1 MV':'one megavolt','2 mHz':'two millihertz','+0.005 V':'plus zero point zero zero five volts','−.25 V':'minus zero point two five volts',
'－1.25V':'minus one point two five volts','1e-3 V':'one times ten to the power of minus three volts','2.5E+6 Hz':'two point five times ten to the power of plus six hertz',
'01.25 V':'zero one point two five volts','±2 V.':'plus or minus two volts.','1,000 V':'one thousand volts',
'CH4 to 2 Vpp.':'channel four to two volts peak to peak.','2 kbps':'two kilobits per second',
'Can I enable CAN-FD? I can.':'Can I enable can F D? I can.','I²C I2C':'I squared C I squared C',
'FFT1 D15 RS232C':'F F T one D fifteen R S two three two C','BUS OFF':'BUS OFF','dBµV':'D B microvolts','Use dBm.':'Use D B M.','Use dB.':'Use decibels.','Run pass/fail.':'Run pass fail.','2.5×10^-3 V':'two point five times ten to the power of minus three volts','TSCAN CANA can':'TSCAN CANA can'}
@pytest.mark.parametrize('original,expected',CASES.items())
def test_numbers(original,expected,application):
    from backend.readings import reading
    assert reading(original,{})==expected

def test_precedence(application):
    from backend.readings import reading,SEED,ambiguities
    for token in ('0x40','BUS:B2:CAN:TYPe','CAN_L','CANH','A0123456789BCDEF'*13):
        assert reading(token,{})==token and ambiguities(token)
    assert reading('Enable SPI',{'SPI':'spy'})=='Enable spy'
    assert reading('I2C CAN-FD',{'I2C':'I two C','CAN-FD':'can eff dee'})=='I two C can eff dee'
    assert reading('CH1 2V',{'CH1':'first channel'})=='first channel two volts'
    context=[dict(SEED[0],term='SPI',context='bus',mode='custom',en='spy',priority=150),*SEED]
    assert reading('SPI bus',{},rules=context)=='spy bus'
    assert reading('SPI',{},rules=context)=='S P I'
    assert reading('CAN can Can',{},rules=[dict(SEED[0],term='CAN',sensitive=False)])=='C A N can Can'

def test_lexicon(admin):
    from backend import lexicon
    # Small independent authenticated router and same private DB as test_api.
    app=FastAPI()
    app.include_router(lexicon.router)
    with TestClient(app,headers=HEADERS) as c:
        base='/api/lexicon'
        assert c.get(base).status_code==401
        c.cookies.update(admin.cookies)
        before=ok(c.get(base))
        cid=corpus(admin)
        commit(admin,cid,preview(admin,sheet(('朗读文本','ASR','语言','整句读法'),('SPI bus.','keep','en',''),('Enable SPI.','exact','en','Use the bus.'))))
        entries=before['entries']
        s=next(e for e in entries if e['term']=='SPI')
        s.update(mode='natural',en='spy')
        draft=dict(version=before['version'],entries=entries,reason='Check')
        hit=ok(c.post(base+'/impact',json=dict(draft,term=s)))
        assert len(hit)==2 and sum(x['changed'] for x in hit)==1
        saved=ok(c.post(base+'/save',json=draft))
        assert c.post(base+'/save',json=draft).status_code==409
        assert saved['version']==before['version']+1
        assert [x['asr'] for x in items(admin,cid)]==['keep','exact']
        ids=[x['revision_id'] for x in items(admin,cid)]
        def get(**opts):return [x['spoken'] for x in ok(admin.post('/api/demos/plan',json=dict(ids=ids,options=opts)))]
        assert get()==['spy bus.','Use the bus.']
        assert get(terms={'SPI':'ess pee eye'})==['ess pee eye bus.','Use the bus.']
        assert get(terms={'SPI':'ess pee eye'},overrides={ids[0]:'Manual.'})==['Manual.','Use the bus.']
        revision=ok(c.get(base+'/revision/0'))
        assert revision!=saved['entries']
        payload=c.get(base+'/export').content
        parsed=ok(c.post(base+'/import',files={'file':('lex.csv',payload)}))
        assert parsed==saved['entries']
        xlsx=sheet(('术语','英文读法'),('ADC','A D C'))
        assert ok(c.post(base+'/import',files=xlsx))[0]['en']=='A D C'
        for isolated in [None,s]:
            r=ok(c.post(base+'/listen',json=dict(draft,text='Enable SPI.',isolated=isolated)))
            assert r['spoken']==('spy' if isolated else 'Enable spy.')
            assert base64.b64decode(r['wav']).startswith(b'RIFF')
        v=ok(c.post(base+'/save',json=dict(version=saved['version'],entries=revision)))
        assert v['version']==saved['version']+1
        assert not sql('SELECT * FROM demos')
        assert not sql('SELECT * FROM recordings')
