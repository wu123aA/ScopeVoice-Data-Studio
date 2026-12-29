"""Explicit local microphone smoke check. Trial only. No upload, no persisted audio."""
import json, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

if __name__=='__main__':
    if '--trial' not in sys.argv:
        raise SystemExit('Use --trial to test default microphone in memory.')
    base='http://127.0.0.1:'+str(int(sys.argv[-1]))
    result={'source':'default microphone, no fake media switches','test':'H5 in-memory trial, local fixture, no submission','paths':{}}
    fixture=dict(name='输入自检',kind='read',status='open',participant_code='LOCAL',min_seconds=.2,max_seconds=8,per_person=1,
                 allow_skip=False,allow_retake=False,items=[dict(id='mic-probe',text='麦克风自检',done=False,skipped=False,latest_no=0)])
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True,args=['--disable-background-networking'])
        ctx=b.new_context()
        ctx.grant_permissions(['microphone'],origin=base)
        p=ctx.new_page()
        p.set_default_timeout(4500)
        p.route('**/api/**',lambda r:r.fulfill(json=fixture) if r.request.method=='GET' else r.abort())
        p.add_init_script("""const create=URL.createObjectURL.bind(URL)
        URL.createObjectURL=(b)=>{window.localTrial=b;return create(b)}""")
        p.goto(base+'/c/localTestMicrophoneOnly')
        def click(label):
            p.get_by_role('button',name=label,exact=True).click()
        result['chrome']=b.version
        try:
            click('启用麦克风')
            p.get_by_role('button',name='试录',exact=True).wait_for()
            for route in ['pcm','media']:
                p.locator('#capture-route').select_option(route)
                click('试录')
                p.get_by_role('button',name='结束录音').wait_for()
                p.wait_for_timeout(770)
                click('结束录音')
                player=p.locator('audio:visible').first
                player.wait_for()
                metrics=player.evaluate("""async a=>{
                    const src=await window.localTrial.arrayBuffer()
                    const ac=new AudioContext()
                    const audio=await ac.decodeAudioData(src)
                    let max=0,energy=0
                    for(const v of audio.getChannelData(0)){max=Math.max(Math.abs(v),max); energy+=v*v}
                    await ac.close()
                    return {decodedSeconds:audio.duration,peak:max,rms:Math.sqrt(energy/audio.length),decodedHz:audio.sampleRate}
                }""")
                metrics['result']='PASS' if metrics['peak']>0 and metrics['decodedSeconds']>0.5 else 'BLOCKED'
                result['paths'][route]=metrics
                click('结束试录，返回任务')
            result['result']='PASS' if all(v['result']=='PASS' for v in result['paths'].values()) else 'BLOCKED'
        except Exception as e:
            result.update(result='BLOCKED',reason=str(e)[:240],ui=p.locator('body').inner_text()[:450])
        finally:
            ctx.close()
            b.close()
    text=json.dumps(result,ensure_ascii=False,indent=2)
    print(text)
    (Path(__file__).resolve().parents[1]/'artifacts/microphone.json').write_text(text,encoding='utf8')
