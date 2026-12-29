export async function api<T=any>(path:string, method='GET', body?:any):Promise<T>{
  const form = body instanceof FormData
  let response:Response
  try {
    response=await fetch('/api'+path, {
      credentials:'same-origin',method,cache:'no-store',
      headers:{'X-ScopeVoice':'1',...(!form && body!==undefined ? {'Content-Type':'application/json'}:{})},
      body:body===undefined ? undefined : form ? body : JSON.stringify(body)
    })
  } catch {
    throw Object.assign(new Error('网络连接中断，请检查网络后重试'),{status:0})
  }
  const data=await response.json().catch(()=>null)
  if(!response.ok) {
    const msg=typeof data?.detail==='string' ? data.detail : response.status===413?'文件过大，请缩短录音或分批导入':'服务请求失败（'+response.status+'）'
    throw Object.assign(new Error(msg),{status:response.status,detail:data?.detail})
  }
  return data as T
}
