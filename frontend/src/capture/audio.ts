import workletUrl from './pcm-worklet.js?url&no-inline'

export type Route = 'pcm' | 'media'
export type SourceChoice = Route | 'auto'
export type Take = { audio: Blob; route: Route; ext: string; elapsed: number; meta: Record<string, unknown> }

const wait = (ms:number) => new Promise<void>(resolve => window.setTimeout(resolve, ms))
async function timed<T>(promise: Promise<T>, hint: string, ms = 4000) {
  let timer = 0
  try {
    return await Promise.race([promise, new Promise<never>((_, reject) => {
      timer = window.setTimeout(() => reject(new Error(hint)), ms)
    })])
  } finally { clearTimeout(timer) }
}

function wav(packets: Float32Array[], rate: number) {
  const total = packets.reduce((n, p) => n + p.length, 0)
  if (!total) throw Error('没有收到音频帧，请检查麦克风。')
  const buf = new ArrayBuffer(44 + total * 2)
  const view = new DataView(buf)
  const ascii = (off:number, s:string) => { for (let i = 0; i < s.length; i++) view.setUint8(off+i, s.charCodeAt(i)) }
  const short = (off:number, n:number) => view.setUint16(off, n, true)
  const long = (off:number, n:number) => view.setUint32(off, n, true)
  ascii(0, 'RIFF'); long(4, 36 + total * 2); ascii(8, 'WAVEfmt '); long(16, 16)
  short(20, 1); short(22, 1); long(24, rate); long(28, rate * 2)
  short(32, 2); short(34, 16); ascii(36, 'data'); long(40, total * 2)
  let pos = 44
  for (const chunk of packets) {
    for (const sample of chunk) {
      const x = Math.max(-1, Math.min(1, sample))
      view.setInt16(pos, Math.round(x * (x < 0 ? 32768 : 32767)), true)
      pos += 2
    }
  }
  return new Blob([buf], { type: 'audio/wav' })
}

export async function fileHash(blob: Blob) {
  const bytes=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer())
  return Array.from(new Uint8Array(bytes),v=>v.toString(16).padStart(2,'0')).join('')
}

// Preserve original samples. Decoder duration is independent of rendering latency and button timing.
export async function fileDuration(blob: Blob, route: Route) {
  if (route==='pcm') {
    const v=new DataView(await blob.slice(0,44).arrayBuffer())
    return v.getUint32(40,true) / v.getUint16(32,true) / v.getUint32(24,true)
  }
  const decoder=new OfflineAudioContext(1,1,48000)
  const samples=await timed(decoder.decodeAudioData(await blob.arrayBuffer()),'浏览器解码超时。',7000)
  if (!samples.length) throw Error('音频无法解码。')
  return samples.length/samples.sampleRate
}

const formats = ['audio/webm;codecs=opus', 'audio/mp4;codecs=mp4a.40.2', 'audio/mp4', 'audio/webm', 'audio/ogg;codecs=opus']
function getRecorder(stream: MediaStream) {
  if (!window.MediaRecorder) throw Error('当前浏览器没有提供 MediaRecorder。')
  for (const mimeType of formats) {
    try {
      if (MediaRecorder.isTypeSupported(mimeType)) return new MediaRecorder(stream, { mimeType })
    } catch { /* Try the browser's next available encoder. */ }
  }
  return new MediaRecorder(stream)
}

export function supported() {
  if (!window.isSecureContext) return '麦克风需要受信任的 HTTPS。请联系任务发布者获取安全链接。'
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) return '当前浏览器不支持网页录音。请用系统浏览器打开同一链接。'
  return ''
}

export class Microphone {
  private context = new AudioContext()
  private mic?: MediaStream
  private analyser?: AnalyserNode
  private source?: MediaStreamAudioSourceNode
  private node?: AudioWorkletNode
  private packets: Float32Array[] = []
  private rec?: MediaRecorder
  private encoded: Blob[] = []
  private finish?: () => void
  private closed = false
  private startAt = 0
  private delay = 0
  private times:Record<string,number>={}
  private origin=0
  private requestISO=''
  private mark(name:string) { this.times[name]=Math.round((performance.now()-this.origin)*1000)/1000 }
  private route?: Route
  private sourceTime = 0
  private inputId = ''
  private onDeviceChange = async () => {
    if (this.closed || !this.inputId) return
    const picked = this.mic?.getAudioTracks()[0]?.getSettings?.().deviceId
    if (picked && picked !== this.inputId) {
      this.problem('录音设备已切换，请重新启用麦克风。')
      return
    }
    try {
      const sources = (await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='audioinput' && d.deviceId)
      if (sources.length && !sources.some(d=>d.deviceId===this.inputId))
        this.problem('原麦克风已断开，请检查输入设备。')
    } catch { /* Track mute and ended remain available without enumeration. */ }
  }
  private streamError = ''
  private onFailure: (reason: string) => void
  readonly options: Route[] = []
  constructor(failure: (reason: string) => void) { this.onFailure = failure }

  async open() {
    const resumed = this.context.resume()
    void resumed.catch(() => {})
    const mic = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: {ideal:1}, echoCancellation: {ideal:false}, noiseSuppression:{ideal:false}, autoGainControl:{ideal:false} },
      video: false
    })
    if (this.closed) { mic.getTracks().forEach(t => t.stop()); throw Error('已取消麦克风初始化。') }
    this.mic = mic
    await timed(resumed, '音频上下文未启动，请重试。')
    const track = mic.getAudioTracks()[0]
    if (!track || track.readyState !== 'live') throw Error('没有可用的音频输入。')
    this.source = this.context.createMediaStreamSource(mic)
    this.analyser = this.context.createAnalyser()
    this.analyser.fftSize = 2048
    this.source.connect(this.analyser)
    // Output is deliberately silent. Never feed microphone input to the speakers.
    const mute = this.context.createGain()
    mute.gain.value = 0
    mute.connect(this.context.destination)
    this.analyser.connect(mute)
    try {
      await timed(this.context.audioWorklet.addModule(workletUrl), 'PCM 模块加载超时。')
      const node = new AudioWorkletNode(this.context, 'scopevoice-pcm', {
        channelCount:1, channelCountMode:'explicit', outputChannelCount:[1]
      })
      this.source.connect(node)
      node.connect(mute)
      this.node = node
      this.options.push('pcm')
    } catch { /* MediaRecorder can still work under some embedded browsers. */ }
    try { getRecorder(mic); this.options.push('media') } catch { /* PCM alone is fine. */ }
    if (!this.options.length) throw Error('当前浏览器没有可用的录音编码方式。请改用系统浏览器。')
    if (this.closed) throw Error('已取消麦克风初始化。')
    this.inputId = track.getSettings?.().deviceId || ''
    navigator.mediaDevices.addEventListener?.('devicechange', this.onDeviceChange)
    track.onended = () => this.problem('输入设备已断开，请重新连接麦克风。')
    track.onmute = () => { if (this.route) this.problem('麦克风输入被中断，请重新录制。') }
    this.context.onstatechange = () => {
      if (this.route && this.context.state !== 'running') this.problem('录音被系统中断，请重新初始化麦克风。')
    }
    return this.options
  }

  get sampleRate() { return this.context.sampleRate }
  get active() { return !this.closed && this.mic?.getAudioTracks()[0]?.readyState === 'live' }
  read(samples: Float32Array<ArrayBuffer>) { this.analyser?.getFloatTimeDomainData(samples) }

  private problem(reason:string) {
    this.streamError = reason
    if (!this.closed) this.onFailure(reason)
  }

  private async beginPCM() {
    if (!this.node) throw Error('当前浏览器不支持 PCM 录音。')
    const node = this.node
    const started = new Promise<void>((resolve,reject) => {
      node.onprocessorerror = () => {
        if (this.route === 'pcm') this.problem('PCM 采集异常，请切换兼容路径。')
        reject(Error('PCM 采集未能启动。'))
      }
      node.port.onmessage = ({data}) => {
        if (data === 'started') { this.mark('recorder_started'); resolve() }
        else if (data === 'end') this.finish?.()
        else if (data instanceof Float32Array) { this.mark('last_data'); this.packets.push(data) }
      }
      node.port.postMessage('arm')
    })
    await timed(started, '没有收到 PCM 输入，请切换兼容路径。', 2000)
  }

  private async beginMedia() {
    const recorder = getRecorder(this.mic!)
    this.rec = recorder
    const started = new Promise<void>((resolve,reject) => {
      recorder.onstart = () => { this.mark('recorder_started'); resolve() }
      recorder.onerror = () => {
        this.problem('浏览器编码器异常，请重新录制。')
        reject(Error('浏览器编码器无法启动。'))
      }
      recorder.ondataavailable = ({data}) => { if (data.size) { this.mark('last_data'); this.encoded.push(data) } }
      recorder.onstop = () => this.finish?.()
      recorder.start()
    })
    await timed(started, '录音器未正常启动。')
    const before = this.context.currentTime
    const track = this.mic!.getAudioTracks()[0]!
    for (let n=0; n < 50; n++) {
      await wait(20)
      if (this.closed || recorder.state !== 'recording' || track.readyState !== 'live') break
      if (this.context.currentTime > before && !track.muted) return
    }
    throw Error('没有检测到活动的麦克风输入，请重新启动。')
  }

  async start(choice:SourceChoice) {
    const stamp = performance.now()
    this.origin=stamp
    this.times={start_requested:0}
    this.requestISO=new Date().toISOString()
    if (!this.active) throw Error('麦克风已断开，请重新初始化。')
    if (this.context.state !== 'running') await timed(this.context.resume(), '音频输入尚未就绪。')
    if (this.mic?.getAudioTracks()[0]?.muted) throw Error('麦克风输入被暂停，请确认权限后重试。')
    this.packets = []
    this.encoded = []
    this.streamError = ''
    this.sourceTime = this.context.currentTime
    if (choice !== 'media' && this.node) {
      try {
        await this.beginPCM()
        this.route = 'pcm'
      } catch (e) {
        this.node.port.onmessage = null
        this.node.port.postMessage('stop')
        if (this.closed || choice === 'pcm' || !this.options.includes('media')) throw e
      }
    } else if (choice === 'pcm') throw Error('当前浏览器不支持 PCM 录音。')
    if (!this.route) {
      await this.beginMedia()
      this.route = 'media'
    }
    if (this.closed || this.streamError) throw Error(this.streamError || '录音已取消。')
    this.startAt = performance.now()
    this.mark('read_allowed')
    this.delay = this.startAt - stamp
    return this.route
  }

  async stop(tailMs: number):Promise<Take> {
    const route = this.route
    if (!route) throw Error('录音器未启动。')
    this.mark('stop_requested')
    const timerSeconds = (performance.now() - this.startAt) / 1000
    if (tailMs > 0) await wait(tailMs)
    if (this.closed || this.streamError) throw Error(this.streamError || '录音已中断。')
    const end = new Promise<void>((resolve,reject) => {
      this.finish = resolve
      if (route === 'pcm') this.node!.port.postMessage('stop')
      else if (this.rec?.state === 'recording') this.rec.stop()
      else reject(Error('录音器提前停止，请重试。'))
    })
    await timed(end, '录音尾部未完整接收，请重新录制。')
    if (this.closed || this.streamError) throw Error(this.streamError || '录音已中断。')
    this.route = undefined
    this.finish = undefined
    const audio = route === 'pcm' ? wav(this.packets, this.sampleRate) :
      new Blob(this.encoded, {type:this.encoded[0]?.type || this.rec?.mimeType || 'application/octet-stream'})
    if (!audio.size) throw Error('浏览器未返回有效音频，请重新录制。')
    this.mark('packaged')
    const times={...this.times}
    const graphSeconds=this.context.currentTime-this.sourceTime
    const elapsed=await fileDuration(audio,route).catch(()=>0)
    const sha256=await fileHash(audio).catch(()=>null)
    const ext = /wav/.test(audio.type) ? 'wav' : /mp4/.test(audio.type) ? 'm4a' : /ogg/.test(audio.type) ? 'ogg' : 'webm'
    const s = this.mic!.getAudioTracks()[0]!.getSettings?.() || {}
    return {audio, route, ext, elapsed, meta:{
      route, mime:audio.type, context_rate:this.sampleRate, track_rate:s.sampleRate, channels:s.channelCount,
      agc:s.autoGainControl??null, ns:s.noiseSuppression??null, aec:s.echoCancellation??null,
      requested:{channelCount:1,echoCancellation:false,noiseSuppression:false,autoGainControl:false,sampleRate:null},
      actual:{channelCount:s.channelCount??null,sampleRate:s.sampleRate??null,echoCancellation:s.echoCancellation??null,noiseSuppression:s.noiseSuppression??null,autoGainControl:s.autoGainControl??null},
      startup_ms:Math.round(this.delay), graph_seconds:graphSeconds,
      request_iso:this.requestISO, timing_ms:times, timer_seconds:timerSeconds, file_seconds:elapsed||null,
      pcm_frames:route==='pcm'?(audio.size-44)/2:undefined,tail_requested_ms:Math.round(tailMs), local_sha256:sha256,
      browser:navigator.userAgent.slice(0,160),
    }}
  }

  close() {
    if (this.closed) return
    this.closed = true
    navigator.mediaDevices.removeEventListener?.('devicechange', this.onDeviceChange)
    this.mic?.getTracks().forEach(t => t.stop())
    this.source?.disconnect()
    this.node?.port.close()
    this.node?.disconnect()
    if (this.rec && this.rec.state !== 'inactive') { try { this.rec.stop() } catch { /* Interrupted by browser. */ } }
    this.analyser?.disconnect()
    void this.context.close().catch(() => {})
  }
}
