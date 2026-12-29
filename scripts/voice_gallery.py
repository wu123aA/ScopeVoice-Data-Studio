from pathlib import Path
import json,wave,hashlib
from playwright.sync_api import sync_playwright
out=Path(__file__).resolve().parents[1]/'artifacts/v053'
rows=json.loads((out/'comparison-v2.json').read_text(encoding='utf8'))
tracks=[]
for row in rows:
    for voice,(file,duration) in row['files'].items():
        path=out/'audio'/file
        with wave.open(str(path)) as w:
            assert w.getnchannels()==1 and w.getsampwidth()==2 and w.getframerate()==16000
            assert len(w.readframes(w.getnframes()))==2*w.getnframes()
            assert abs(w.getnframes()/w.getframerate()-duration)<.01
        tracks.append([row['id'],voice,file,hashlib.sha256(path.read_bytes()).hexdigest()])
assert len(tracks)==218
page=out/'试听对比.html'
page.write_text("""<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>ScopeVoice · 英文示范音对比</title><style>
*{box-sizing:border-box}body{margin:0;color:#122d43;background:#f3f7fa;font:15px/1.55 'Microsoft YaHei UI',sans-serif}
header{background:#0d2136;color:white}header div,main{max-width:1240px;margin:auto;padding:0 28px}
header div,nav,.flex,.line{display:flex;align-items:center;gap:12px;flex-wrap:wrap}header div{height:68px}header b{font-size:20px}header svg{background:#50e2cf;border-radius:11px;padding:5px}
header span{margin-left:auto;font-size:13px;color:#a9c7d7}main{display:grid;grid-template-columns:316px 1fr;gap:22px;margin:24px auto}
aside,article{background:white;border-radius:16px;padding:20px;border:1px solid #dae6ec;min-width:0}
button,input,select{font:inherit;color:inherit;background:white;border-radius:9px;border:1px solid #d1dee5;padding:9px 13px;cursor:pointer}
button:hover,.on{color:#007b72;background:#e3f7f3;border-color:#84cdc3}button:disabled{opacity:.44;cursor:default}
nav{gap:5px}nav button{flex:1;font-size:14px;padding:9px 0}input{width:100%;margin:14px auto;cursor:text}
#list{max-height:calc(100vh - 275px);overflow:auto;min-height:330px}#list button{width:100%;text-align:left;display:flex;gap:10px;border:0;border-bottom:1px solid #edf1f3;font:15px/1.42 Segoe UI,sans-serif;padding:13px 9px}
#list i{font:13px/1.7 Consolas;color:#598591}article{padding:26px 30px;align-self:start}
small,#note{color:#587186;font-size:13px}strong{color:#007d72}.flex{justify-content:space-between}
h1{font:650 29px/1.28 Segoe UI,sans-serif;margin:15px 0 17px}.spoken{background:#eef8f6;border-radius:11px;padding:14px 18px}
#read{font:18px/1.55 Segoe UI;color:#075b56;margin:3px 0 0}#old{color:#9d550e;font-size:14px}
#voices{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:16px 0 20px}
#voices button{display:flex;text-align:left;align-items:center;font:600 17px/1.4 Segoe UI,sans-serif;gap:13px;min-width:0;padding:11px}
#voices small{font:13px/1.6 Microsoft YaHei UI,sans-serif;display:block}em{margin-left:auto;color:#608094;font:14px Consolas}
#voices i{background:#e6f5f3;color:#00786f;border-radius:50%;width:36px;height:36px;text-align:center;font:16px/36px Segoe UI}
#voices button.on i,.primary{background:#007d74;color:white;border-color:#007d74}.primary:hover{background:#00645d;color:white}
.line{padding:16px 0 10px;border-top:1px solid #e0ebef;gap:8px}.line select{font-size:14px}
#status{color:#08756b;font-size:14px}audio{width:100%;height:40px;margin:8px 0}.line button:last-child{margin-left:auto}
@media(max-width:860px){main{display:flex;flex-direction:column-reverse;padding:0 10px;margin:12px auto}article,aside{padding:15px;width:100%}header span{display:none}#voices{grid-template-columns:1fr}h1{font-size:23px}}
</style>
<header><div><svg width=36 height=36 viewBox="0 0 26 26"><path d="M2 13h2m3-6v12m4-16v20m4-17v14m4-10v6m3-3h2" stroke="#0d2136" stroke-width="2.2" stroke-linecap="round"/></svg><b>ScopeVoice</b>　英文示范音对比<span>本机离线试听　 /　36 句　 ·　218 段音频</span></div></header>
<main><aside><nav><button id="csv" class=on>测试语料 · 24</button><button id="local">已有示范 · 12</button></nav>
<input type=search id="find" placeholder="搜索原文、读法或编号"><div id=list></div></aside>
<article><div class=flex><strong id=serial></strong><small id=note></small></div>
<h1></h1><section class=spoken><strong>合成读法</strong><p id=read></p><div id=old></div></section>
<div id=voices></div>
<div class=line><select id=mode><option>同一句，换声音</option><option>同一声音，换句子</option><option>逐句播放全部声音</option></select>
<select id=rate><option value="1">1.0× 原速</option><option value="0.8">0.8× 慢速</option></select>
<button id=start class=primary>连续试听</button><button id=stop>停止</button><button id=prev>上一句</button><button id=next>下一句</button></div>
<div id=status aria-live=polite></div><audio controls preload=metadata></audio>
<small>点声音卡片可单独播放。连播从选中的声音开始，自动跳过缺少的音轨。历史神经语音仅列出同文同读法的原文件。此页不会更改后台默认声音。</small>
</article></main>
<script>const data=__DATA__;
const $=s=>document.querySelector(s), player=$('audio'),voices={existing:['当前示范','本机已存 · Zira'],zira:['Zira','Microsoft · 美式女声'],af_heart:['Heart','Kokoro · 美式女声'],af_bella:['Bella','Kokoro · 美式女声'],am_michael:['Michael','Kokoro · 美式男声'],bf_emma:['Emma','Kokoro · 英式女声'],JennyNeural:['Jenny','历史 · 美式女声'],GuyNeural:['Guy','历史 · 美式男声']};
let rows=[],idx=0,voice='zira',local=false,seq=[],ticket=0;
const keys=r=>Object.keys(voices).filter(k=>r.files[k]);
function list(){
 $('#list').replaceChildren();rows.forEach((r,i)=>{let b=document.createElement('button'),n=document.createElement('i');n.textContent=r.id.slice(-2);b.append(n,r.text);b.className=i===idx?'on':'';b.onclick=()=>choose(i);$('#list').append(b)});
 if(!rows.length)$('#list').textContent='没有匹配的句子';
}
function stop(){++ticket;player.pause();seq=[];player.currentTime=0;$('#status').textContent='已停止'}
function show(i,k){
 idx=i;let r=rows[i];voice=r.files[k]?k:keys(r)[0];list();
 $('#list .on').scrollIntoView({block:'nearest'});$('#serial').textContent=r.id+'　 /　'+keys(r).length+' 个版本';
 $('#note').textContent=r.focus||'原示范与重新合成对照';$('h1').textContent=r.text;$('#read').textContent=r.spoken;
 $('#old').textContent=r.legacy&&r.legacy!==r.spoken?'旧规则　'+r.legacy:'';
 $('#voices').replaceChildren();keys(r).forEach(v=>{let b=document.createElement('button');b.className=v===voice?'on':'';b.dataset.voice=v;
 b.innerHTML='<i>▶</i><span>'+voices[v][0]+'<small>'+voices[v][1]+'</small></span><em>'+r.files[v][1].toFixed(2)+' s</em>';
 b.onclick=()=>{stop();play(i,v)};$('#voices').append(b)});
 $('#prev').disabled=i===0;$('#next').disabled=i===rows.length-1;
 player.src='audio/'+encodeURIComponent(r.files[voice][0]);player.playbackRate=+$('#rate').value;$('#status').textContent='已选 · '+voices[voice][0]
}
function choose(i){stop();show(i,voice)}
function refresh(){
 stop();const q=$('#find').value.trim().toLowerCase();rows=data.filter(r=>r.id.startsWith(local?'LOCAL':'DEMO')&&[r.id,r.text,r.spoken,r.focus].join(' ').toLowerCase().includes(q));
 $('article').hidden=!rows.length;list();if(rows.length)choose(0)
}
function play(i,v){show(i,v);const n=++ticket;player.play().catch(()=>{if(n===ticket)$('#status').textContent='无法播放，请检查同目录下的 audio 文件夹'})}
player.onplaying=()=>$('#status').textContent='正在播放 · '+voices[voice][0]+(seq.length?'　接下来还有 '+seq.length+' 段':'');
player.onended=()=>{if(seq.length)play(...seq.shift());else $('#status').textContent='试听结束'};
$('#start').onclick=()=>{
 stop();const mode=$('#mode').selectedIndex;
 rows.forEach((r,i)=>{if(i<idx||(mode===0&&i!==idx))return;let vs=keys(r);
 if(mode===1)vs=vs.filter(v=>v===voice);else if(i===idx){let n=vs.indexOf(voice);vs=vs.slice(n).concat(vs.slice(0,n))}
 vs.forEach(v=>seq.push([i,v]))});play(...seq.shift())
};
$('#stop').onclick=stop;$('#prev').onclick=()=>choose(idx-1);$('#next').onclick=()=>choose(idx+1);
$('#rate').onchange=()=>player.playbackRate=+$('#rate').value;$('#find').oninput=refresh;
for(let id of ['local','csv'])$('#'+id).onclick=()=>{local=id==='local';$('#csv').classList.toggle('on',!local);$('#local').classList.toggle('on',local);$('#find').value='';voice=local?'existing':'zira';refresh()};
refresh()</script></html>""".replace('__DATA__',json.dumps(rows,ensure_ascii=False).replace('<',r'\u003c')),encoding='utf8')
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True)
    p=b.new_page(viewport=dict(width=1350,height=970))
    p.set_default_timeout(9500)
    p.goto(page.as_uri())
    p.screenshot(path=out/'gallery.png')
    p.click('#start')
    p.wait_for_function("voice==='af_heart' && player.currentTime>0")
    p.select_option('#rate','0.8')
    p.wait_for_function("voice==='af_bella' && player.currentTime>.1 && player.playbackRate===.8")
    p.click('#stop')
    p.click('#local')
    p.select_option('#mode',index=1)
    p.click('#start')
    p.wait_for_function("idx===1 && voice==='existing' && player.currentTime>0")
    p.click('#stop')
    checks=p.evaluate("""async ()=>{let c=new AudioContext();let count=0;for(let r of data)for(let [file,t] of Object.values(r.files)){
       let a=new Audio('audio/'+file);await new Promise((res,rej)=>{a.onloadeddata=res;a.onerror=rej});if(Math.abs(a.duration-t)>.01)throw Error(file);count++}return count}""")
    assert checks==len(tracks)
    print(b.version,checks,'WAVs, sequence and speed PASS')
    (out/'player.json').write_text(json.dumps(dict(browser=b.version,loaded=checks,sequence=True,rates=[1,.8],tracks=tracks),indent=1))
    b.close()
