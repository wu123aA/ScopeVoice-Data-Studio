// No invitation URLs, credentials, task data or audio are cached.
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()))
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))
self.addEventListener('fetch', event => {
  if (event.request.mode!=='navigate' || !new URL(event.request.url).pathname.startsWith('/c/')) return
  event.respondWith(fetch(event.request).catch(() => new Response(
    '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'+
    '<title>等待网络 · ScopeVoice</title><body style="font:16px/1.75 system-ui;color:#122443;padding:8vw">'+
    '<h2>等待网络恢复</h2><p>已保存在本机的录音仍在当前浏览器。联网后将重新核对任务身份并继续同步。请勿清除站点数据或切换浏览器。</p>'+
    '<p>异常退出时尚未保存的内容无法恢复。</p><a href="" style="color:#007e76">重新连接</a>'+
    '<script>addEventListener("online",()=>location.reload())</script></body></html>',
    {headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Referrer-Policy':'no-referrer'}})))
})
