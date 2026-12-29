import { defineConfig } from 'vite'
import {readFileSync} from 'node:fs'
import vue from '@vitejs/plugin-vue'
export default defineConfig({
  plugins: [vue(),{name:'scopevoice-build',transformIndexHtml(html){return html.replace('<head>','<head>\n<meta name="scopevoice-version" content="'+readFileSync('../VERSION','utf8').trim()+'">')}}],
  server: {host:'127.0.0.1', proxy:{'/api':'http://127.0.0.1:8768'}},
  build: {chunkSizeWarningLimit:1500}
})
