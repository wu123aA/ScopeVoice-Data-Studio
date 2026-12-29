"""Compare playback only. Capture player output through Web Audio, no microphone device."""
import json,base64,subprocess,threading,functools,http.server
from pathlib import Path
from playwright.sync_api import sync_playwright
out=Path(__file__).resolve().parents[1]/'artifacts/v054/quality'
result=[]
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=str(out.parents[1])))
threading.Thread(target=server.serve_forever,daemon=True).start()
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True)
    p=b.new_page();p.goto('http://127.0.0.1:'+str(server.server_port)+'/v054/quality/听审与评分.html')
    for rate in (1,.8,1.2):
        p.reload()
        p.fill('#search','DEMO-19');p.select_option('#voice','af_heart')
        p.click('#play');p.evaluate('audio.pause();audio.currentTime=0')
        p.select_option('#rate',str(rate))
        data=p.evaluate("""async()=>{audio.currentTime=0;
        let stream=audio.captureStream();let recorder=new MediaRecorder(stream,{mimeType:'audio/webm;codecs=opus'});let chunks=[];recorder.ondataavailable=e=>chunks.push(e.data);
        const done=new Promise(resolve=>recorder.onstop=()=>resolve());recorder.start();await audio.play();await new Promise(resolve=>audio.onended=()=>resolve());recorder.stop();await done;
        let buf=new Uint8Array(await new Blob(chunks).arrayBuffer());return btoa(Array.from(buf,b=>String.fromCharCode(b)).join(''))}""")
        path=out/('browser-'+str(rate)+'.wav')
        subprocess.run(['ffmpeg','-nostdin','-y','-loglevel','error','-i','pipe:0','-ac','1','-ar','16000',str(path)],input=base64.b64decode(data),check=True,timeout=12)
        import wave
        with wave.open(str(path)) as f:secs=f.getnframes()/f.getframerate()
        result.append(dict(rate=rate,seconds=secs,chrome=b.version,source='DEMO-19 Heart',capture='HTMLAudio.captureStream to MediaRecorder Opus to WAV'))
    b.close()
server.shutdown()
print(result)
(out/'speed.json').write_text(json.dumps(result,indent=1))
