import json,math,array,io,wave,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from backend.voice_qc import inspect_wav
dest=root/'artifacts/v054/quality'
def test_signals(tmp_path):
    p=tmp_path/'test.wav'
    def make(a,rate=16000):
        with wave.open(str(p),'wb') as f:
            f.setparams((1,2,rate,0,'NONE','not compressed'));f.writeframes(array.array('h',a).tobytes())
    def qc(**kw):return inspect_wav(p,'test',**kw)
    assert qc()['status']=='FAIL'
    make([0]*16000);assert qc()['status']=='FAIL'
    tone=[int(8000*math.sin(i*.2)) for i in range(6400)]
    make(tone);assert qc()['suspect_cut']
    make([0]*1600+tone+[0]*1600)
    r=qc();assert r['status']=='PASS' and r['lead_s']==r['tail_s']==.1
    assert qc(expected_sha='wrong')['status']=='FAIL' and qc(duplicate=True)['status']=='REVIEW'
    assert not qc(revision_ok=False)['revision_ok'] and qc(revision_ok=False)['status']=='FAIL'
    make([32767]*8000);assert qc()['clip_ratio']==1 and qc()['status']=='FAIL'
    make(tone+[0]*16000+tone);assert qc()['max_pause_s']==1
    make(tone,8000);assert qc()['status']=='FAIL'
    p.write_bytes(p.read_bytes()[:-2]);assert qc()['status']=='FAIL'
def test_page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True)
        p=b.new_page(viewport=dict(width=1440,height=1000));p.set_default_timeout(5600)
        p.goto((dest/'听审与评分.html').as_uri())
        assert p.locator('#list button').count()==218
        p.select_option('#filter','asr');assert p.locator('#list button').count()==13
        p.locator('#list button').nth(1).click()
        for rate in ('1','0.8','1.2'):
            p.select_option('#rate',rate)
            p.click('#play');p.wait_for_function('audio.currentTime>.15 && audio.playbackRate==='+rate)
            p.evaluate('audio.pause()')
        p.select_option('#rate','1');p.evaluate('audio.currentTime=0')
        p.screenshot(path=dest/'听审.png')
        for f in p.locator('#scores select').all():f.select_option('4')
        p.select_option('#severe','单位或前缀错误')
        with p.expect_download() as d:p.click('#save')
        vote=json.loads(d.value.path().read_text(encoding='utf8'))['ratings'][0]
        assert vote['critical'] and vote['score']==80
        p.reload();p.select_option('#filter','severe');assert p.locator('#list button').count()==1
        b.close()
