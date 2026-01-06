class PcmWorklet extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetSampleRate = 16000;

    this._buf = new Int16Array(0);
    this._bufLen = 0;

    // 100ms при 16kHz = 1600 семплов = 3200 bytes
    this.frameSamples = 1600;

    this.port.onmessage = (e) => {
      if (e.data?.targetSampleRate) this.targetSampleRate = e.data.targetSampleRate;
    };
  }

  _append(int16) {
    const need = this._bufLen + int16.length;
    if (this._buf.length < need) {
      const next = new Int16Array(Math.max(need, this._buf.length * 2, 4096));
      next.set(this._buf.subarray(0, this._bufLen));
      this._buf = next;
    }
    this._buf.set(int16, this._bufLen);
    this._bufLen = need;
  }

  _flushFrames() {
    while (this._bufLen >= this.frameSamples) {
      const frame = this._buf.subarray(0, this.frameSamples);
      // avg abs for ultra-cheap VAD
      let sum = 0;
      for (let i = 0; i < frame.length; i++) sum += Math.abs(frame[i]);
      const avgAbs = sum / (frame.length * 32768);

      const out = frame.slice(); // copy
      // сдвиг буфера
      this._buf.copyWithin(0, this.frameSamples, this._bufLen);
      this._bufLen -= this.frameSamples;

      this.port.postMessage({ pcm: out.buffer, avgAbs }, [out.buffer]);
    }
  }

  _floatToInt16(f32) {
    const out = new Int16Array(f32.length);
    for (let i = 0; i < f32.length; i++) {
      let s = Math.max(-1, Math.min(1, f32[i]));
      out[i] = (s < 0 ? s * 0x8000 : s * 0x7fff) | 0;
    }
    return out;
  }

  _resampleToTarget(f32, inRate, outRate) {
    if (inRate === outRate) return f32;

    const ratio = inRate / outRate;
    const outLen = Math.floor(f32.length / ratio);
    const out = new Float32Array(outLen);

    let pos = 0;
    for (let i = 0; i < outLen; i++) {
      const p0 = Math.floor(pos);
      const p1 = Math.min(p0 + 1, f32.length - 1);
      const a = pos - p0;
      out[i] = f32[p0] * (1 - a) + f32[p1] * a;
      pos += ratio;
    }
    return out;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) return true;

    const mono = input[0]; // Float32Array
    const inRate = sampleRate;

    const resampled = this._resampleToTarget(mono, inRate, this.targetSampleRate);
    const int16 = this._floatToInt16(resampled);

    this._append(int16);
    this._flushFrames();

    return true;
  }
}

registerProcessor("pcm-worklet", PcmWorklet);

