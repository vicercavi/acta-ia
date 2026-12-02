// Captura PCM float32 del micrófono y lo envía al hilo principal en bloques de ~100 ms.
class PCMCapture extends AudioWorkletProcessor {
  constructor() { super(); this.buf = []; this.n = 0; this.paused = false;
    this.port.onmessage = (e) => { if (e.data && 'paused' in e.data) this.paused = e.data.paused; }; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch && !this.paused) {
      this.buf.push(new Float32Array(ch)); this.n += ch.length;
      if (this.n >= sampleRate / 10) {
        const out = new Float32Array(this.n); let o = 0;
        for (const b of this.buf) { out.set(b, o); o += b.length; }
        this.port.postMessage(out, [out.buffer]); this.buf = []; this.n = 0;
      }
    }
    return true;
  }
}
registerProcessor('pcm-capture', PCMCapture);
