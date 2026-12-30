class SpadeScriptWasm {
  constructor(instance) {
    this.instance = instance;
    this.exp = instance.exports;
    this.enc = new TextEncoder();
    this.dec = new TextDecoder();
    this.onWrite = (line) => console.log(line);
    this.onError = (err) => console.error(err);
    this._activeVmBox = null;
    this._vmBoxes = new Map();
  }

  static async load(wasmUrl = "./spadescript.wasm", opts = {}) {
    let bridge = null;
    const readStr = (ptr, len) => {
      if (!ptr || !len) return "";
      const view = new Uint8Array(bridge.exp.memory.buffer, ptr, len);
      return bridge.dec.decode(view);
    };
    const writeOut = (str, outPtr, outCap) => {
      const bytes = bridge.enc.encode(str);
      const n = Math.min(bytes.length, outCap);
      new Uint8Array(bridge.exp.memory.buffer, outPtr, n).set(bytes.subarray(0, n));
      return n;
    };

    const imports = {
      env: {
        ss_host_write: (ptr, len) => bridge.onWrite(readStr(ptr, len)),
        ss_host_error: (ptr, len) => bridge.onError(readStr(ptr, len)),
        ss_host_now_ms: () => performance.now(),
        ss_host_epoch_ms: () => Date.now(),
        ss_host_dom_set_html: (sp, sl, hp, hl) => {
          const el = document.querySelector(readStr(sp, sl));
          if (!el) return -1;
          el.innerHTML = readStr(hp, hl);
          return 0;
        },
        ss_host_dom_set_text: (sp, sl, tp, tl) => {
          const el = document.querySelector(readStr(sp, sl));
          if (!el) return -1;
          el.textContent = readStr(tp, tl);
          return 0;
        },
        ss_host_dom_get_value: (sp, sl, outPtr, outCap) => {
          const el = document.querySelector(readStr(sp, sl));
          if (!el) return -1;
          const val = ("value" in el && el.value !== undefined) ? String(el.value) : (el.textContent || "");
          return writeOut(val, outPtr, outCap);
        },
        ss_host_dom_on: (sp, sl, ep, elen, fp, flen) => {
          const sel = readStr(sp, sl);
          const evName = readStr(ep, elen);
          const fnName = readStr(fp, flen);
          const el = document.querySelector(sel);
          if (!el) return -1;
          const box = bridge._activeVmBox;
          if (!box) return -2;
          const key = sel + "\0" + evName;
          const prev = box.listeners.get(key);
          if (prev) prev.abort();
          const ac = new AbortController();
          box.listeners.set(key, ac);
          el.addEventListener(evName, (ev) => {
            if (evName === "submit" && ev.preventDefault) ev.preventDefault();
            if (!box.ptr) return;
            const passVal = (evName === "input" || evName === "change") && ev.target && ev.target.value !== undefined
              ? String(ev.target.value)
              : "";
            bridge.callVm(box.ptr, fnName, passVal);
          }, { signal: ac.signal });
          return 0;
        },
        ss_host_prompt: (pp, pl, outPtr, outCap) => {
          const res = window.prompt(readStr(pp, pl));
          if (res === null) return -1;
          return writeOut(res, outPtr, outCap);
        },
        ss_host_alert: (ptr, len) => {
          window.alert(readStr(ptr, len));
        },
      },
    };

    let result;
    if (WebAssembly.instantiateStreaming) {
      try {
        result = await WebAssembly.instantiateStreaming(fetch(wasmUrl), imports);
      } catch (_) {
        const bytes = await (await fetch(wasmUrl)).arrayBuffer();
        result = await WebAssembly.instantiate(bytes, imports);
      }
    } else {
      const bytes = await (await fetch(wasmUrl)).arrayBuffer();
      result = await WebAssembly.instantiate(bytes, imports);
    }

    bridge = new SpadeScriptWasm(result.instance);
    if (opts.onWrite) bridge.onWrite = opts.onWrite;
    if (opts.onError) bridge.onError = opts.onError;
    return bridge;
  }

  _withBytes(str, fn) {
    const bytes = this.enc.encode(str);
    const ptr = this.exp.ss_wasm_alloc(bytes.length);
    if (bytes.length > 0) {
      new Uint8Array(this.exp.memory.buffer, ptr, bytes.length).set(bytes);
    }
    try {
      return fn(ptr, bytes.length);
    } finally {
      this.exp.ss_wasm_free(ptr, bytes.length);
    }
  }

  check(src) {
    const errs = [];
    const prevE = this.onError;
    this.onError = (e) => errs.push(e);
    const rc = this._withBytes(src, (p, n) => this.exp.ss_wasm_check(p, n));
    this.onError = prevE;
    return { ok: rc === 0, errors: errs };
  }

  run(src) {
    const lines = [];
    const errs = [];
    const prevW = this.onWrite, prevE = this.onError;
    this.onWrite = (l) => { lines.push(l); prevW(l); };
    this.onError = (e) => { errs.push(e); prevE(e); };
    const t0 = performance.now();
    const rc = this._withBytes(src, (p, n) => this.exp.ss_wasm_run(p, n));
    const ms = performance.now() - t0;
    this.onWrite = prevW;
    this.onError = prevE;
    return { ok: rc === 0, lines, errors: errs, ms };
  }

  mountApp(src) {
    const box = { ptr: 0, listeners: new Map() };
    this._activeVmBox = box;
    let vmPtr = 0;
    try {
      vmPtr = this._withBytes(src, (p, n) => this.exp.ss_wasm_vm_new(p, n));
    } finally {
      this._activeVmBox = null;
    }
    if (!vmPtr) {
      for (const ac of box.listeners.values()) ac.abort();
      box.listeners.clear();
      return 0;
    }
    box.ptr = vmPtr;
    this._vmBoxes.set(vmPtr, box);
    return vmPtr;
  }

  callVm(vmPtr, fnName, arg = "") {
    if (!vmPtr) return false;
    const prevBox = this._activeVmBox;
    let box = this._vmBoxes.get(vmPtr);
    if (!box) {
      box = { ptr: vmPtr, listeners: new Map() };
      this._vmBoxes.set(vmPtr, box);
    }
    this._activeVmBox = box;
    try {
      return this._withBytes(fnName, (fp, fl) =>
        this._withBytes(arg, (ap, al) => this.exp.ss_wasm_vm_call(vmPtr, fp, fl, ap, al) === 0)
      );
    } finally {
      this._activeVmBox = prevBox;
    }
  }

  freeVm(vmPtr) {
    if (!vmPtr) return;
    const box = this._vmBoxes.get(vmPtr);
    if (box) {
      for (const ac of box.listeners.values()) ac.abort();
      box.listeners.clear();
      this._vmBoxes.delete(vmPtr);
    }
    this.exp.ss_wasm_vm_free(vmPtr);
  }
}

window.SpadeScriptWasm = SpadeScriptWasm;

// Mode 2 auto-boot: runs <script type="text/spadescript" data-autoboot="1"> automatically
document.addEventListener("DOMContentLoaded", async () => {
  const tags = Array.from(document.querySelectorAll('script[type="text/spadescript"][data-autoboot]'));
  if (!tags.length) return;
  const wasmUrl = tags[0].dataset.wasm || "/__spade/spadescript.wasm";
  try {
    const spade = await SpadeScriptWasm.load(wasmUrl, {
      onWrite: (line) => console.log("[spadescript]", line),
      onError: (err) => console.error("[spadescript]", err),
    });
    window.__spadeVms = [];
    for (const tag of tags) {
      if (tag.dataset.mode === "app") {
        window.__spadeVms.push(spade.mountApp(tag.textContent));
      } else {
        spade.run(tag.textContent);
      }
    }
  } catch (e) {
    console.error("Failed to boot SpadeScript WASM:", e);
  }
});
