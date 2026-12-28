// Shared by both pages: requests, and recording while a button is held.

export async function send(method, path, body) {
  const audio = body instanceof Blob;
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": audio ? body.type : "application/json" },
    body: body === undefined || audio ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = await response.json().then((d) => d.detail, () => null);
    throw new Error(typeof detail === "string" ? detail : `The server answered ${response.status}.`);
  }
  return response;
}

const LONGEST = 25000; // Milliseconds. Sarvam takes at most 30 seconds.
const SHORTEST = 400;

export class Microphone {
  async open() {
    if (this.stream?.active) return;
    if (!navigator.mediaDevices) throw new Error("This browser gives no microphone access here.");
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      throw new Error("The microphone is blocked. Allow it in the browser, or type your reply.");
    }
  }

  close() {
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
  }

  // Calls `done` with the recording once the button is released, or with null if it was only tapped.
  start(done) {
    const type = ["audio/webm;codecs=opus", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported(t));
    const recorder = new MediaRecorder(this.stream, type ? { mimeType: type } : {});
    const parts = [], began = performance.now();
    recorder.ondataavailable = (event) => parts.push(event.data);
    recorder.onstop = () => {
      clearTimeout(timer);
      const long = performance.now() - began >= SHORTEST;
      done(long ? new Blob(parts, { type: recorder.mimeType }) : null);
    };
    const timer = setTimeout(() => this.stop(), LONGEST);
    this.recorder = recorder;
    recorder.start();
  }

  stop() {
    if (this.recorder?.state === "recording") this.recorder.stop();
  }
}

// Hold the button, or hold Space. `down` may return false to refuse.
export function hold(button, down, up) {
  let held = false;
  const press = async () => {
    if (held || button.disabled) return;
    held = true;
    if ((await down()) === false) held = false;
    else if (!held) up(); // Released while the browser was still asking for the microphone.
  };
  const release = () => {
    if (!held) return;
    held = false;
    up();
  };
  button.addEventListener("pointerdown", (event) => { button.setPointerCapture(event.pointerId); press(); });
  button.addEventListener("pointerup", release);
  button.addEventListener("pointercancel", release);
  button.addEventListener("contextmenu", (event) => event.preventDefault());
  button.addEventListener("keydown", (event) => {
    if (event.key !== " " && event.key !== "Enter") return;
    event.preventDefault();
    if (!event.repeat) press();
  });
  button.addEventListener("keyup", (event) => { if (event.key === " " || event.key === "Enter") release(); });
  button.addEventListener("blur", release);
}

// A line that moves with the real sound: green while the agent speaks, dark while the customer does.
export class VoiceLine {
  still = matchMedia("(prefers-reduced-motion: reduce)");
  levels = [];
  colour = null; // Set while there is something to show.

  constructor(canvas) {
    this.canvas = canvas;
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  // Browsers allow sound to be measured only after a click, so call this from one.
  wake() {
    this.context ??= new AudioContext();
    this.meter ??= Object.assign(this.context.createAnalyser(), { fftSize: 512 });
    this.context.resume();
  }

  // Without a running context the line stays flat, and the sound is played as usual.
  get ready() { return this.context?.state === "running"; }

  // An audio element can be connected only once, and must then also be sent on to the speakers.
  player(audio) {
    if (this.speaker || !this.ready) return;
    this.speaker = this.context.createMediaElementSource(audio);
    this.speaker.connect(this.meter);
    this.speaker.connect(this.context.destination);
  }

  microphone(stream) {
    if (!this.ready) return;
    this.input = this.context.createMediaStreamSource(stream);
    this.input.connect(this.meter);
  }

  start(colour) {
    this.colour = colour;
    if (!this.running) this.step();
  }

  stop() {
    this.colour = null;
    this.input?.disconnect();
    this.input = null;
  }

  step() {
    const sound = new Uint8Array(256), middle = (this.levels.length - 1) / 2;
    if (this.colour) this.meter?.getByteFrequencyData(sound);
    this.levels = this.levels.map((level, i) => {
      const away = Math.abs(i - middle) / middle;
      const loud = this.still.matches && this.colour ? .4 : sound[2 + Math.round(away * 60)] / 255;
      return level + (loud * (1 - away ** 3) - level) * .3;
    });
    this.running = Boolean(this.colour) || this.levels.some((level) => level > .01);
    this.draw();
    if (this.running) requestAnimationFrame(() => this.step());
  }

  draw() {
    const { canvas } = this, width = canvas.clientWidth, height = canvas.clientHeight, sharp = devicePixelRatio;
    const bars = Math.max(2, Math.floor(width / 8));
    if (this.levels.length !== bars) this.levels = Array(bars).fill(0);
    canvas.width = width * sharp;
    canvas.height = height * sharp;
    const pen = canvas.getContext("2d");
    pen.scale(sharp, sharp);
    pen.fillStyle = this.last = this.colour ?? (this.running ? this.last : "#9fb0a7");
    this.levels.forEach((level, i) => {
      const tall = Math.max(3, level * height);
      pen.beginPath();
      pen.roundRect(i * 8, (height - tall) / 2, 3, tall, 1.5);
      pen.fill();
    });
  }
}
