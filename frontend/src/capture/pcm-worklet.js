// An armed worklet acknowledges actual input, then delivers every block in order.
// The port's final "end" message always follows the last samples.
class ScopeVoicePCM extends AudioWorkletProcessor {
  constructor() {
    super()
    this.running = false
    this.reset()
    this.port.onmessage = ({data}) => {
      if (data === 'arm') {
        this.reset()
        this.running = true
      } else if (data === 'stop') {
        this.running = false
        this.flush()
        this.port.postMessage('end')
      }
    }
  }
  reset() {
    this.started = false
    this.pending = new Float32Array(4096)
    this.size = 0
  }
  flush() {
    if (!this.size) return
    const chunk = this.pending.slice(0, this.size)
    this.port.postMessage(chunk, [chunk.buffer])
    this.size = 0
  }
  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!this.running || !channel?.length) return true
    if (!this.started) {
      this.port.postMessage('started')
      this.started = true
    }
    let offset = 0
    while (offset < channel.length) {
      const count = Math.min(channel.length-offset, this.pending.length-this.size)
      this.pending.set(channel.subarray(offset, offset+count), this.size)
      offset += count
      this.size += count
      if (this.size === this.pending.length) this.flush()
    }
    return true
  }
}
registerProcessor('scopevoice-pcm', ScopeVoicePCM)
