import {createApp} from 'vue'
async function main() {
  const token = location.pathname.match(/^\/c\/([a-zA-Z0-9_-]+)\/?$/)?.[1]
  if(location.pathname==='/check-device') {
    const {default: Diagnostics}=await import('./capture/Diagnostics.vue')
    createApp(Diagnostics).mount('#app')
  } else if(token) {
    const {default: Capture} = await import('./capture/Capture.vue')
    createApp(Capture,{token}).mount('#app')
  } else if(import.meta.env.MODE!=='participant') {
    await import('element-plus/dist/index.css')
    const [{default: ElementPlus}, {default: zhCn},{default: Admin}] = await Promise.all([
      import('element-plus'),import('element-plus/es/locale/lang/zh-cn'),import('./admin/Admin.vue')
    ])
    createApp(Admin).use(ElementPlus,{locale: zhCn}).mount('#app')
  }
}
main().catch((err) => {
  document.getElementById('app')!.textContent = '页面加载失败，请检查网络后刷新。'
  console.error(err)
})
