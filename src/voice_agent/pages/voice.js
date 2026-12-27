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
