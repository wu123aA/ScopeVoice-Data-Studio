export interface Auth { initialized: boolean; authenticated: boolean; username: string; public_origin: string }
export interface Overview {
  counts: { corpora:number; items:number; campaigns:number; participants:number; recordings:number; pending:number; approved:number; covered:number; approved_seconds:number }
  status: { database:boolean; ffmpeg:boolean; ffprobe:boolean; disk_free:number; audio_bytes:number; version:string }
}
export interface Corpus { id:string; name:string; item_count:number; version:number; created_at:string }
export interface Item {
  spoken:string;demo_file:string
  id:string; text:string; asr:string; language:string; external_id:string; category:string; scpi:string
  corpus_id:string; corpus_name:string; enabled:boolean; terms:string; reading:string; custom_label:string
  received:number; approved:number; assigned:number
  revision_id:string; revision:number; position:number; created_at:string
}
export interface Seed { ids:string[]; selected?:string[]; filters?:string; versions:Record<string,number> }
export const goals={people:'按参与人数',coverage:'按每条覆盖人数',total:'按总有效量',open:'长期开放'}
export const allocations={sequence:'顺序',random:'随机',balanced:'均衡'}
export const policies={auto:'优先 ASR 标签，空白采用原文',prompt:'朗读原文',custom:'自定义标签列',manual:'人工转写'}
export const purposes={unknown:'用途待定',train:'训练',validation:'验证',test:'独立测试',diagnostic:'错误诊断',functional:'功能测试'}
export interface Config {
  name:string; description:string; kind:'read'|'free'; mode:'normal'|'quick'
  per_person:number; target_people:number; min_seconds:number; max_seconds:number
  allow_skip:boolean; allow_retake:boolean; allow_trial:boolean; coverage:number; total:number
  goal:keyof typeof goals; allocation:keyof typeof allocations; purpose:keyof typeof purposes
  label_policy:keyof typeof policies; short_seconds:number; sentence_seconds:number; lease_minutes:number
}
export interface Preview {
  demo?:{total:number;ready:number;local:number}
  candidates:number; distinct:number; positions:number; min_people:number; distribution:Record<string,number>
  languages:Record<string,number>; categories:Record<string,number>; minutes:number; bytes:number
  estimated:boolean; warnings:string[]; sample:Pick<Item,'id'|'text'|'position'>[]
}
export interface Campaign extends Config {
  id:string; corpus_id:string; corpus_name:string
  status:'open'|'paused'|'ended'; pending:number; returned:number; approved:number; exported:number
  covered:number; approved_seconds:number; completed:boolean; item_count:number; participant_count:number; received:number; created_at:string; link:string
}
export interface Asset {codec:string; format:string; bit_depth:number|null; sample_rate:number; channels:number; duration:number; size:number; sha256:string}
export type DemoOptions={mode:string;delay:number;local:boolean;terms:Record<string,string>;overrides:Record<string,string>}
export const demoDefaults=():DemoOptions=>({mode:'en',delay:300,local:false,terms:{},overrides:{}})
export const demoStates:Record<string,string>={unknown:'未知',unavailable:'未提供',unclicked:'未点',partial:'部分播放',failed:'播放失败',full:'完整播放'}
export interface Recording {
  demo_state:string;demo_ever:number;demo_count:number;demo_completed:number;demo_speed:string;demo_version:string;demo_source:string
  id:string; campaign_id:string; campaign_name:string; participant_code:string; prompt_text:string; candidate_label:string
  source_asr_label:string; recorded_at:string; received_at:string; take_no:number; route:string; raw:Asset; standard:Asset
  is_current:boolean; label_status:string
}
export const dateTime=(v:string)=>v ? new Date(v).toLocaleString('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}) : '—'
export const size=(n:number)=>{
  if(n==null) return '—'
  const rank = Math.min(4,Math.floor(Math.log(Math.max(n,1))/Math.log(1024)))
  return (n/1024**rank).toLocaleString('zh-CN',{minimumFractionDigits:rank?2:0,maximumFractionDigits:2})+' '+['B','KiB','MiB','GiB','TiB'][rank]
}
export const stateName={open:'采集中',paused:'已暂停',ended:'已结束'}
export const stateStyle={open:'ok',paused:'warn',ended:''}
export const target=(c:Campaign)=>c.goal==='open'?0:c.goal==='coverage'?c.item_count*c.coverage:c.goal==='total'?c.total:c.target_people*c.per_person
export const planned=(c:Campaign)=>target(c)?target(c).toLocaleString():'—'
export const participants=(c:Campaign)=>c.goal==='people'?c.participant_count+' / '+c.target_people:String(c.participant_count)
export function duration(seconds:number){
  if(seconds<60)return seconds.toFixed(2)+' 秒'
  const n=Math.floor(seconds)
  return (n>=3600?Math.floor(n/3600)+' 小时 ':'')+Math.floor(n/60)%60+' 分 '+n%60+' 秒'
}
export const progress=(c:Campaign)=>Math.min(100,100*c.received/(target(c)||Infinity)).toFixed(1)+'%'
export const errMsg=(e:unknown)=>e instanceof Error?e.message:'操作失败，请检查网络后重试。'
export const itemFields = {text:'朗读文本',asr:'ASR 标签',language:'语言',external_id:'外部编号',category:'分类',scpi:'SCPI',terms:'术语',reading:'指定读法',custom_label:'自定义标签',spoken:'整句读法',demo_file:'示范音文件名'}
