import {ref,watch,type ComputedRef,onBeforeUnmount} from 'vue'
import {api} from '../api'

export type Guide={spoken:string;version:string;source:string;delay:number}
type Current={id:string;demo?:Guide;heard?:boolean}
type Event={speed:number;full:boolean}
type Usage={version:string;events:Event[];ever:boolean;failed:boolean}
export function useGuide(item:ComputedRef<Current|undefined>,base:string){
 const lock=ref(false),active=ref(false),speed=ref(1),message=ref(''),expanded=ref(false),played=ref(false)
 const memory=new Map<string,Usage>()
 let cancel:(()=>void)|undefined
 const key=(row:Current)=>'scopevoice-guide:'+row.id
 function usage(row:Current){
   let entry=memory.get(row.id)
   if(!entry)try{entry=JSON.parse(localStorage.getItem(key(row))||'null')}catch{}
   if(!entry||entry.version!==row.demo?.version||!Array.isArray(entry.events))
     entry={version:row.demo!.version,events:[],ever:false,failed:false}
   entry.ever=!!(entry.ever||row.heard)
   memory.set(row.id,entry)
   return entry
 }
 function save(row:Current,data:Usage){
   memory.set(row.id,data)
   try{localStorage.setItem(key(row),JSON.stringify(data))}catch{}
 }
 function snapshot(){
   const row=item.value
   if(!row?.demo)return
   const data=usage(row)
   save(row,{version:data.version,events:[],ever:data.ever,failed:false})
   return data
 }
 function stop(){cancel?.()}
 function toggle(){
   if(active.value){stop();return}
   const row=item.value
   if(!row?.demo||lock.value||row.demo.source==='text')return
   const guide=row.demo,data=usage(row),rate=speed.value
   if(data.events.length>=100){message.value='本次已播放 100 次，请先完成录音。';return}
   let audio:HTMLAudioElement|undefined,synth:SpeechSynthesis|undefined,u:SpeechSynthesisUtterance|undefined
   let timeout=0,ended=false,event:Event|undefined
   active.value=lock.value=true
   message.value='正在准备示范…'
   const finish=(reason:'done'|'stop'|'error')=>{
     if(ended)return
     ended=true;cancel=undefined;clearTimeout(timeout)
     if(audio){
       audio.onplaying=audio.onended=audio.onerror=audio.onpause=null
       audio.muted=true;audio.pause();audio.removeAttribute('src');audio.load()
     }
     synth?.removeEventListener('voiceschanged',speak)
     if(u){u.onstart=u.onend=u.onerror=null;try{synth?.cancel()}catch{}}
     if(reason==='done'&&event)event.full=true
     if(reason==='error'||!event)data.failed=true
     save(row,data)
     active.value=false
     message.value=reason==='error'?'示范不可用，可查看读法或直接录音':reason==='done'?'示范结束，准备好后点开始录音':'示范已停止'
     if(reason==='error')expanded.value=true
     function quiet(){
       if(u && (synth?.speaking||synth?.pending)){
         try{synth.cancel()}catch{}
         message.value='等待本机语音停止…'
         window.setTimeout(quiet,150);return
       }
       window.setTimeout(()=>{lock.value=false},guide.delay)
     }
     quiet()
   }
   cancel=()=>finish('stop')
   function start(){
     if(ended||event)return
     event={speed:rate,full:false}
     data.events.push(event);data.ever=true;played.value=true;save(row!,data)
     void api(base+'/heard/'+row!.id,'POST',{}).catch(()=>{})
     message.value='正在示范，请先听完'
     clearTimeout(timeout);timeout=window.setTimeout(()=>finish('error'),85000)
   }
   function speak(){
     try{
       if(!synth||ended||u)return
       const voices=synth.getVoices().filter(v=>v.localService&&/^en([-_]|$)/i.test(v.lang))
       const voice=voices.find(v=>/^en[-_]US$/i.test(v.lang))||voices[0]
       if(!voice)return
       u=new SpeechSynthesisUtterance(guide.spoken);u.voice=voice;u.lang=voice.lang;u.rate=rate
       u.onstart=start;u.onend=()=>finish(event?'done':'error');u.onerror=()=>finish('error')
       synth.speak(u)
     }catch{finish('error')}
   }
   try{
     timeout=window.setTimeout(()=>finish('error'),guide.source==='browser'?3500:10000)
     if(guide.source==='browser'){
       synth=window.speechSynthesis
       if(!synth||!window.SpeechSynthesisUtterance)return finish('error')
       synth.addEventListener('voiceschanged',speak);speak()
     }else{
       audio=new Audio('/api'+base+'/demo/'+row.id)
       audio.playbackRate=rate
       audio.onplaying=start
       audio.onended=()=>finish(event?'done':'error')
       audio.onpause=()=>{if(!audio?.ended)finish('stop')}
       audio.onerror=()=>finish('error')
       void audio.play().catch(()=>finish('error'))
     }
   }catch{finish('error')}
 }
 watch(()=>item.value?.id,()=>{stop();played.value=expanded.value=false;message.value='';speed.value=1},{flush:'sync'})
 onBeforeUnmount(stop)
 return {lock,active,speed,expanded,played,message,toggle,stop,snapshot}
}
