// Chèn vào trang trước khi trang chạy: bắt mọi luồng âm thanh WebRTC nhận được (giọng người
// họp), trộn thành một luồng và ghi bằng MediaRecorder. Mỗi đoạn ghi (mặc định 1 giây) được gửi
// về Python qua hàm window.meetyAudioChunk(seq, base64), kèm số thứ tự để ghép đúng thứ tự.
(() => {
  if (window.__meety) return;
  const state = {
    ctx: null, dest: null, analyser: null, recorder: null,
    tracks: [], seq: 0, pending: 0, lastVoice: Date.now(),
  };
  window.__meety = state;

  function ensureGraph() {
    if (state.ctx) return;
    state.ctx = new AudioContext();
    state.dest = state.ctx.createMediaStreamDestination();
    // nguồn im lặng giữ cho luồng ghi luôn có tín hiệu, kể cả trước khi có ai nói
    const silence = state.ctx.createConstantSource();
    const gain = state.ctx.createGain();
    gain.gain.value = 0;
    silence.connect(gain).connect(state.dest);
    silence.start();
    // đo độ lớn tiếng mỗi nửa giây: im lặng lâu nghĩa là họp đã xong hoặc mọi người đã đi
    state.analyser = state.ctx.createAnalyser();
    state.analyser.fftSize = 2048;
    const samples = new Float32Array(state.analyser.fftSize);
    setInterval(() => {
      state.analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const v of samples) sum += v * v;
      if (Math.sqrt(sum / samples.length) > 0.01) state.lastVoice = Date.now();
    }, 500);
  }

  function addTrack(track) {
    if (track.kind !== "audio" || state.tracks.some((t) => t.id === track.id)) return;
    ensureGraph();
    const stream = new MediaStream([track]);
    // Chrome chỉ đưa âm thanh WebRTC từ xa vào WebAudio khi luồng cũng được gắn vào một
    // thẻ audio (lỗi Chromium 933677); thẻ này tắt tiếng nên không phát ra loa.
    const sink = new Audio();
    sink.muted = true;
    sink.srcObject = stream;
    sink.play().catch(() => {});
    const source = state.ctx.createMediaStreamSource(stream);
    source.connect(state.dest);
    source.connect(state.analyser);
    state.tracks.push({ id: track.id, sink });
  }

  const Original = window.RTCPeerConnection;
  function Patched(...args) {
    const pc = new Original(...args);
    pc.addEventListener("track", (event) => addTrack(event.track));
    return pc;
  }
  Patched.prototype = Original.prototype;
  Object.setPrototypeOf(Patched, Original); // giữ các hàm tĩnh như generateCertificate
  window.RTCPeerConnection = Patched;

  function toBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(binary);
  }

  state.start = async (timesliceMs) => {
    ensureGraph();
    await state.ctx.resume();
    const recorder = new MediaRecorder(state.dest.stream, {
      mimeType: "audio/webm;codecs=opus",
      audioBitsPerSecond: 32000,
    });
    recorder.ondataavailable = async (event) => {
      if (!event.data.size) return;
      const seq = state.seq++;
      state.pending++;
      try {
        await window.meetyAudioChunk(seq, toBase64(await event.data.arrayBuffer()));
      } finally {
        state.pending--;
      }
    };
    recorder.start(timesliceMs);
    state.recorder = recorder;
  };

  state.stop = () =>
    new Promise((resolve) => {
      const recorder = state.recorder;
      if (!recorder || recorder.state === "inactive") return resolve(state.seq);
      recorder.onstop = async () => {
        // chờ các đoạn cuối gửi xong về Python
        while (state.pending > 0) await new Promise((r) => setTimeout(r, 20));
        resolve(state.seq);
      };
      recorder.stop();
    });

  state.info = () => ({
    tracks: state.tracks.length,
    chunks: state.seq,
    recording: !!state.recorder && state.recorder.state === "recording",
    silentSeconds: (Date.now() - state.lastVoice) / 1000,
  });
})();
