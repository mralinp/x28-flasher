import { consoleHtml, esc, head, optionList } from "./html.mjs";
import { renderFlashForm } from "./flash-view.mjs";
import { renderReleaseView } from "./release-view.mjs";

const $ = (s) => document.querySelector(s);
const ICON = {
  home: "M3 11 12 3l9 8M5 9.5V21h14V9.5",
  backup: "M12 3v12m0 0-4-4m4 4 4-4M5 21h14",
  build:
    "M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.4 2.4-2.6-.6-.6-2.6z",
  boot: "M7 4 3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7",
  flash: "M13 2 4 14h7l-1 8 9-12h-7z",
  read: "M5 4h11l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6",
  test: "M9 3h6M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3",
  uart: "M3 12h4l3-8 4 16 3-8h4",
  access: "M4 5h16v14H4zM7 10l3 2-3 2M12 15h5",
};
const svg = (d, c = "currentColor", n = 18) =>
  `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="${c}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
const MENU = [
  [
    "backup",
    "Backup",
    "Save every partition on the board to this computer. Do this first.",
  ],
  [
    "access",
    "Root access",
    "Root SSH (key only, port 22) on the stock firmware in slot B, with the key you choose or a new one. Builds from a slot B image, rehearses, then writes.",
  ],
  [
    "build",
    "Get an image",
    "Downloads a release's signed image, or builds one from the release's assembly bundle and your backup.",
  ],
  [
    "flash",
    "Flash OpenWrt",
    "Write a built/downloaded image or restore a backup rootfs to either slot. Boot order stays unchanged.",
  ],
  [
    "boot",
    "Boot order",
    "Choose which slot the modem boots: A (OpenWrt) or B (vendor firmware). Over SSH on the running modem.",
  ],
  [
    "read",
    "Read & verify",
    "Read one partition from the board and compare it with your backup. Writes nothing.",
  ],
  [
    "uart",
    "UART monitor",
    "Capture the serial console to a log. A flash needs it unless you have no adapter.",
  ],
];
const state = {
  screen: "home",
  st: null,
  job: null,
  es: null,
  pw: null,
  uartTimer: null,
};

async function api(path, body) {
  const r = await fetch(
    path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
async function refresh() {
  state.st = await api("/api/state");
  document.getElementById("ver").textContent = /^\d/.test(state.st.version)
    ? "v" + state.st.version
    : state.st.version;
  drawSide();
}
const busy = () => !!(state.job && state.job.code === null);
/* The screen that shows a running job: the job's own view (Connect is "wizard"; Setup output sits on the home screen). */
const jobScreen = (kind) =>
  kind === "identify"
    ? "wizard"
    : kind === "setup" || kind === "libusb"
      ? "home"
      : kind;
/* Actions that start something: refused while a job runs (the server holds one job at a time). */
const STARTS = [
  "connect",
  "backup",
  "run",
  "write",
  "confirm-write",
  "setup",
  "libusb",
  "pw-next",
  "build",
  "read-go",
]; // UART is not a job: it runs alongside one

/* ---------- sidebar ---------- */
function mb(n) {
  return n ? Math.round(n / 1048576) + " MiB" : "?";
}
const IDLABEL = { mac: "MAC", imei: "IMEI", serial: "Serial no." };
function identityRows(list) {
  // productinfo values, told apart by shape; two serial-like ids are both shown
  const seen = {};
  return list
    .map(({ kind, value }) => {
      const n = (seen[kind] = (seen[kind] || 0) + 1);
      const label = IDLABEL[kind] + (n > 1 ? " " + n : "");
      return `<dt class="mut">${label}</dt><dd class="mono" style="font-size:11.5px">${esc(value)}</dd>`;
    })
    .join("");
}
function sessionNote() {
  const ss = state.st && state.st.session;
  return ss
    ? `<p style="font-size:12.5px;color:var(--ok)">● ${ss.state === "connected" ? "Connected: every action uses this connection, no power cycle needed. Disconnect, then power-cycle, to boot the modem." : "Connecting to the modem…"}</p>`
    : `<p class="mut" style="font-size:12px">Not connected. The next action asks for a power cycle and then keeps the connection open.</p>`;
}
function drawSide() {
  const i = state.st && state.st.info;
  let h;
  if (i) {
    const tc = i.target_config || {};
    h = `<div style="display:flex;align-items:center;gap:10px"><span class="dot" style="background:var(--ok)"></span><b style="font-size:15px">Device read</b></div>
    <dl>
      <dt class="mut">Hardware ID</dt><dd class="mono">${i.hwcode != null ? "0x" + Number(i.hwcode).toString(16) : "?"}</dd>
      <dt class="mut">MEID</dt><dd class="mono" style="font-size:11.5px">${esc(i.meid || "?")}</dd>
      <dt class="mut">Flash</dt><dd>${esc(i.flashtype || "?")} · ${mb(i.flashsize)}</dd>
      <dt class="mut">Boot slot</dt><dd>${i.boot_slot ? "Slot " + esc(i.boot_slot.toUpperCase()) : "Unknown (unreadable or ambiguous record)"}</dd>
      <dt class="mut">Mode</dt><dd>${esc(i.flashmode || "?")}</dd>
      <dt class="mut">USB</dt><dd>${esc(i.usb || "?")}</dd>
      <dt class="mut">Partitions</dt><dd>${(i.table || []).length}</dd>
      ${identityRows(i.identity || [])}
    </dl>
    <div style="display:flex;gap:6px;flex-wrap:wrap">${["sbc", "sla", "daa"].map((k) => `<span class="chip ${tc[k] ? "on" : ""}">${k.toUpperCase()} ${tc[k] ? "on" : "off"}</span>`).join("")}</div>
    ${sessionNote()}
    <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn" data-act="connect" ${busy() ? "disabled" : ""}>Read again</button>${state.st.session ? `<button class="btn" data-act="disconnect" ${busy() ? "disabled" : ""}>Disconnect</button>` : ""}</div>`;
  } else {
    h = `<div style="display:flex;align-items:center;gap:10px"><span class="dot" style="background:var(--dim)"></span><b style="font-size:15px">No device read yet</b></div>
    <p class="mut">Connect reads the hardware ID, MEID, flash and the partitions on the board.</p>
    <button class="primary" data-act="connect" ${busy() ? "disabled" : ""} style="height:42px">Connect device</button>`;
  }
  $("#device").innerHTML = h;
  $("#nav").innerHTML = [["home", "Home"], ...MENU.map((m) => [m[0], m[1]])]
    .map(
      ([id, label]) =>
        `<button class="mi ${state.screen === id ? "on" : ""}" data-go="${id}">${svg(ICON[id])}${label}</button>`,
    )
    .join("");
}

/* ---------- console for a running job ---------- */
function drawConsole() {
  const el = $("#console"),
    j = state.job;
  if (!el || !j) return;
  const text =
    j.lines.join("\n") + (j.tail ? (j.lines.length ? "\n" : "") + j.tail : "");
  const opts = [];
  for (let k = j.lines.length - 1; k >= 0; k--) {
    const m = /^\s*(\d+)\) (.+)$/.exec(j.lines[k]);
    if (!m) break;
    opts.unshift([m[1], m[2]]);
  }
  const yn = /\[(Y\/n|y\/N)\]:\s*$/.test(j.tail);
  const running = j.code === null;
  const log = el.querySelector("pre");
  const near =
    !log ||
    log.parentElement.scrollHeight -
      log.parentElement.scrollTop -
      log.parentElement.clientHeight <
      40;
  if (!log) {
    el.innerHTML = `<div style="display:flex;flex-direction:column;gap:12px">
      <div class="log" id="logbox"><pre id="logtext"></pre></div>
      <div id="ctl"></div></div>`;
  }
  $("#logtext").textContent = text;
  if (near) $("#logbox").scrollTop = $("#logbox").scrollHeight;
  const ctl = $("#ctl");
  const key = JSON.stringify([running, j.tail, opts, j.code]);
  if (ctl.dataset.key === key) return;
  ctl.dataset.key = key;
  const asking = /[:?\]]\s*$/.test(j.tail); // a question is pending (a progress bar is not one)
  if (running && !(WRITES.includes(j.kind) && asking)) {
    // only a flash or Root access ever asks for typing (the phrase, a key); the other steps take their settings from the page
    ctl.innerHTML = `<div style="display:flex;gap:8px;align-items:center"><span class="mut" style="flex:1">Working… nothing to answer.</span><button type="button" class="btn" data-act="stop" title="Same as Ctrl-C in the terminal">Stop</button></div>`;
  } else if (running) {
    ctl.innerHTML = `<form data-act="send" style="display:flex;gap:8px;flex-wrap:wrap">
      ${yn ? `<button type="button" class="btn" data-send="y">Yes</button><button type="button" class="btn" data-send="n">No</button>` : ""}
      ${opts.map(([n, l]) => `<button type="button" class="btn" data-send="${n}">${esc(n)}) ${esc(l)}</button>`).join("")}
      <input type="text" id="answer" autocomplete="off" placeholder="${j.tail ? "Type your answer, or press Enter for the default" : "The tool is working…"}" style="flex:1;min-width:200px;height:32px" ${j.tail ? "" : "disabled"}>
      <button class="btn" ${j.tail ? "" : "disabled"}>Send ⏎</button>
      <button type="button" class="btn" data-act="stop" title="Same as Ctrl-C in the terminal">Stop</button></form>`;
    if (j.tail) $("#answer").focus({ preventScroll: true });
  } else {
    ctl.innerHTML = `<div class="${j.code === 0 ? "note" : "warn bad"}">${j.code === 0 ? "Finished." : `Stopped with exit code ${j.code}.`} ${esc(doneHint(j))}</div>`;
  }
}
const doneHint = (j) =>
  j.kind === "identify" || j.kind === "backup"
    ? "Power-cycle the board before the next step."
    : "";

function watch({ id, kind, allow_incomplete }) {
  state.job = { id, kind, allow_incomplete, lines: [], tail: "", code: null };
  if (state.es) state.es.close();
  const es = (state.es = new EventSource(`/api/job/${id}/stream`));
  es.onmessage = async (e) => {
    const d = JSON.parse(e.data),
      j = state.job;
    if (!j || j.id !== id) return es.close();
    j.lines.push(...d.lines);
    j.tail = d.tail;
    j.code = d.code;
    powerStep(j);
    drawConsole();
    if (d.code !== null) {
      es.close();
      await refresh();
      const wasPw = state.pw;
      state.pw = null;
      if (wasPw && kind === "identify" && d.code === 0)
        setTimeout(() => go("backup"), 1500);
      else drawView();
    }
  };
  es.onerror = () => {
    if (state.job && state.job.id === id && state.job.code === null) {
      state.job.tail = "";
    }
  };
  drawSide();
  drawConsole();
}
async function start(action, params = {}) {
  try {
    watch(await api("/api/job", { action, ...params }));
    return true;
  } catch (e) {
    alert(e.message);
    return false;
  }
}

/* ---------- screens ---------- */
function go(id) {
  state.screen = id;
  if (!(state.pw && state.pw.step === 3 && busy())) state.pw = null; // the power wizard keeps its console while its job runs
  clearInterval(state.uartTimer);
  drawSide();
  drawView();
}
function setupPanel() {
  const st = state.st,
    s = st.setup;
  if (!s) return "";
  const ready =
    s.usbdk &&
    (st.frozen || (s.mtkclient && s.libusb && !s.restart)) &&
    st.loader.ok; // the packaged app already holds everything but the download agent
  const row = (ok, label, action) =>
    `<div style="display:flex;align-items:center;gap:12px;min-height:34px"><span style="color:${ok ? "var(--ok)" : "var(--warn)"}">${ok ? "✓" : "○"}</span><span style="flex:1">${label}</span>${action || ""}</div>`;
  const btn = (act, text, dis) =>
    `<button class="btn" data-act="${act}" ${dis || busy() ? "disabled" : ""}>${text}</button>`;
  const show =
    state.job && (state.job.kind === "setup" || state.job.kind === "libusb");
  if (ready && !show) return "";
  return `<div class="box" style="padding:18px;display:grid;gap:6px;max-width:760px"><b>Setup</b>
    ${s.usbdk ? "" : row(false, 'USB driver (UsbDk) is not installed, so Windows cannot see the modem. Install <span class="mono">UsbDk_1.0.22_x64.msi</span> from github.com/daynix/UsbDk/releases (or re-run setup and accept the admin prompt), then power-cycle the modem.')}
    ${
      st.frozen
        ? ""
        : `${row(s.python, s.python ? "Python 3.10 or newer" : "Python 3.10 or newer is missing. Install it from python.org, then restart this page.")}
    ${row(s.libusb, "libusb (talks to the modem over USB)", s.libusb ? "" : s.brew ? btn("libusb", "Install") : '<span class="mut">needs Homebrew: brew.sh</span>')}
    ${row(s.mtkclient, "mtkclient, pinned and patched for the X28", s.mtkclient ? "" : btn("setup", "Install", !s.python || !s.libusb))}
    ${s.restart ? row(false, "Installed. Restart the page to use it.", btn("restart", "Restart now")) : ""}`
    }
    ${row(st.loader.ok, st.loader.ok ? `Download agent: <span class="mono mut">${esc(st.loader.path)}</span>` : "Download agent file (DA_BR.bin): not found. It is not shipped with the tool.", btn("loader", st.loader.ok ? "Change…" : "Choose file…"))}
    ${show ? consoleHtml() : ""}</div>`;
}
function viewHome() {
  const i = state.st && state.st.info;
  return `${head("What do you want to do?", i ? "The board has been read. Back up before you change anything." : "Start with Connect device, then take a backup.")}
  ${setupPanel()}
  <div class="grid3">${MENU.map(([id, label, desc]) => {
    return `<button class="card ${id === "backup" ? "start" : ""}" data-go="${id}"><span style="color:var(--acc)">${svg(ICON[id], "currentColor", 24)}</span><b style="font-size:15px">${label}</b><span class="mut" style="font-size:12.5px;line-height:1.5">${desc}</span></button>`;
  }).join("")}</div>`;
}

function powerWizard(title) {
  const p = state.pw,
    c = (n) =>
      p.step === n ? "var(--acc)" : p.step > n ? "var(--ok)" : "var(--dim)";
  const body =
    p.step === 1
      ? `
      <svg width="72" height="72" viewBox="0 0 24 24" fill="none" stroke="currentColor" style="color:var(--acc)" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v9M6.3 6.8a8 8 0 1 0 11.4 0"/></svg>
      <h2>Power off the modem</h2>
      <p class="lead">Switch it off and unplug the power. Keep the USB cable to this computer connected, then press Enter.</p>
      <button class="primary" data-act="pw-next" id="pwgo">Continue ⏎</button>`
      : p.step === 2
        ? `
      <div style="position:relative;width:132px;height:132px"><svg width="132" height="132" viewBox="0 0 132 132" aria-hidden="true"><circle cx="66" cy="66" r="54" fill="none" style="stroke:var(--line)" stroke-width="8"/><circle cx="66" cy="66" r="54" fill="none" stroke="currentColor" style="color:var(--acc)" stroke-width="8" stroke-linecap="round" stroke-dasharray="339.3" stroke-dashoffset="${339.3 * (1 - p.count / 10)}" transform="rotate(-90 66 66)"/></svg>
      <span style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:40px">${p.count}</span></div>
      <h2>Keep the power off</h2><p class="lead">Wait 10 seconds. The next step starts by itself.</p>`
        : WRITES.includes(p.kind) && !p.plug
          ? `<svg width="72" height="72" viewBox="0 0 24 24" fill="none" stroke="currentColor" style="color:var(--acc)" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6h16v12H4zM8 10h8M8 14h5"/></svg>
      <h2>Type the confirmation phrase</h2><p class="lead">Type the exact phrase the tool shows below. Keep the modem unplugged: you plug it in at the next step.</p>`
          : `<svg class="spin" width="72" height="72" viewBox="0 0 72 72" fill="none" stroke-width="5" stroke-linecap="round" aria-hidden="true"><circle cx="36" cy="36" r="28" style="stroke:var(--line)"/><path d="M36 8a28 28 0 0 1 28 28" stroke="currentColor" style="color:var(--acc)"/></svg>
      <h2>Power on the modem now</h2><p class="lead">Plug the power in, no buttons. Looking for the device on USB.</p>`;
  return `<div style="display:flex;flex-direction:column;align-items:center;gap:24px;padding-top:12px">
    <ol class="steps">${["Power off", "Wait", "Power on"].map((l, k) => `<li style="color:${c(k + 1)}"><i>${k + 1}</i>${l}</li>${k < 2 ? '<li style="width:36px;height:1px;background:var(--line2)"></li>' : ""}`).join("")}</ol>
    <div class="box center" style="width:min(520px,100%);padding:36px;display:flex;flex-direction:column;align-items:center;gap:18px">${body}</div>
    <div style="width:min(760px,100%)">${consoleHtml()}</div>
    ${busy() ? "" : `<button class="btn" data-act="pw-cancel">Cancel</button>`}</div>`;
}
async function openPower(kind, params) {
  state.job = null;
  state.screen = kind === "identify" ? "wizard" : state.screen;
  if (state.st && state.st.session && state.st.session.state === "connected") {
    // the modem is already connected: no power cycle
    state.pw = null;
    if (await start(kind, params)) drawView();
    return;
  }
  state.pw = { step: 1, count: 10, kind, params, plug: true }; // the connection comes first now, so step 3 is "plug in"
  drawSide();
  drawView();
}
/* Flash, SSH access and Rescue run like Backup: Power off, 10 s, then the job starts. The tool asks for its typed phrase first (the modem stays off),
   and only when it says it needs the modem does the page say "plug in now". */
const POWER_OFF = "modem power must be OFF now",
  CONNECTED = /Preloader|DAXML|DA\d/;
function powerStep(j) {
  if (!state.pw || state.pw.kind !== j.kind) return;
  const at = j.lines.findIndex((l) => l.includes(POWER_OFF));
  if (
    at >= 0 &&
    state.pw.step === 3 &&
    j.lines.slice(at + 1).some((l) => CONNECTED.test(l))
  ) {
    state.pw = null;
    drawView();
    refresh();
  }
}
function pwNext() {
  const p = state.pw;
  p.step = 2;
  p.count = 10;
  drawView();
  p.timer = setInterval(async () => {
    if (!state.pw) return clearInterval(p.timer);
    p.count--;
    if (p.count > 0) return drawView();
    clearInterval(p.timer);
    p.step = 3;
    drawView();
    if (!(await start(p.kind, p.params))) {
      state.pw = null;
      drawView();
    } else drawView();
  }, 1000);
}

function viewBackup() {
  const running = busy() && state.job.kind === "backup";
  const st = state.st,
    i = st.info,
    rows = (i && i.table) || [];
  if (state.pw) return powerWizard();
  return `${head("Backup", "Reads every partition twice and keeps it only if both reads agree. Nothing is written to the board. The same folder resumes an unfinished backup.")}
  <div class="box" style="padding:18px;display:grid;gap:14px;max-width:760px">
    <label class="f"><span class="lbl">Save the backup in</span><span style="display:flex;gap:8px"><input type="text" id="bk-out" value="${esc(st.backup_out)}"><button type="button" class="btn" data-act="browse" data-target="bk-out" data-kind="folder" style="flex:none;height:40px">Browse…</button></span></label>
    ${
      st.loader.ok
        ? `<div class="mut">✓ Download agent for this chip (MT6890) is in place; nothing to choose.</div>`
        : `<label class="f"><span class="lbl">Vendor download agent (DA_BR.bin)</span><span style="display:flex;gap:8px"><input type="text" id="bk-loader" value="${esc(st.loader.path)}"><button type="button" class="btn" data-act="browse" data-target="bk-loader" data-kind="file" style="flex:none;height:40px">Browse…</button></span></label>
      <div class="warn">The download agent was not found. It is not shipped; choose your copy.</div>`
    }
    <label class="chk"><input class="sw" type="checkbox" id="bk-twice" checked><span>Read every partition twice (about twice as long, recommended)</span></label>
    <label class="chk"><input class="sw" type="checkbox" id="bk-incomplete" ${running ? "disabled" : ""} ${running && state.job.allow_incomplete ? "checked" : ""}><span>Allow an incomplete backup of optional partitions. Unread user data will not be recoverable from this backup.</span></label>
    ${st.backup_resume ? `<div class="mut">The last unfinished backup is selected. Keep this folder to resume it.</div>` : ""}
    <div><button class="primary" data-act="backup" ${busy() ? "disabled" : ""}>Start backup</button></div>
  </div>
  ${state.job && state.job.kind === "backup" ? consoleHtml() : ""}
  <div class="box" style="overflow:hidden"><div style="padding:14px 18px;display:flex;align-items:center;gap:12px"><b>On the board</b><span class="mut">${rows.length ? rows.length + " partitions" : ""}</span></div>
    ${
      rows.length
        ? `<div class="scroll"><table><thead><tr><th>Name</th><th>Offset</th><th>Size</th></tr></thead><tbody>${rows.map((r) => `<tr><td class="mono">${esc(r.name)}</td><td class="mono mut">${esc(r.start)}</td><td>${fmt(parseInt(r.size, 16))}</td></tr>`).join("")}</tbody></table></div>`
        : `<div style="padding:0 18px 18px" class="mut">Connect the device to list the partitions on it.</div>`
    }</div>`;
}
const fmt = (b) =>
  b >= 1048576
    ? Math.round(b / 104857.6) / 10 + " MiB"
    : Math.round(b / 1024) + " KiB";

function wizardRunner(title, sub, action, label, extra = "") {
  if (state.pw && state.pw.kind === action) return powerWizard(); // Read and Self-test: the same power steps as Backup
  return `${head(title, sub)}${extra}
  <div><button class="primary" data-act="run" data-run="${action}" ${busy() ? "disabled" : ""}>${label}</button></div>
  ${state.job && state.job.kind === action ? consoleHtml() : ""}`;
}
function viewRead() {
  if (state.pw && state.pw.kind === "read") return powerWizard();
  const st = state.st,
    b = st.build,
    table = (st.info && st.info.table) || [];
  return `${head("Read & verify", "Reads one partition from the modem, keeps a copy, and can compare it with your backup. Writes nothing.")}
  <div class="box" style="padding:18px;display:grid;gap:14px;max-width:760px">
    ${
      table.length
        ? `<div><span class="lbl">Partition</span><div class="box scroll" style="margin-top:6px;max-height:300px"><table><thead><tr><th></th><th>Name</th><th>Offset</th><th>Size</th></tr></thead><tbody>${table.map((r, k) => `<tr data-pick="rd-part-${k}" style="cursor:pointer"><td><input type="radio" name="rd-part" id="rd-part-${k}" value="${esc(r.name)}" ${r.name === (state.readPart || table[0].name) ? "checked" : ""}></td><td class="mono">${esc(r.name)}</td><td class="mono mut">${esc(r.start)}</td><td>${fmt(parseInt(r.size, 16))}</td></tr>`).join("")}</tbody></table></div></div>`
        : `<div class="warn">The partitions on the board are listed after the device is read. Connect the device first.</div><div><button class="primary" data-act="connect" ${busy() ? "disabled" : ""}>Connect device</button></div>`
    }
    <label class="chk"><input class="sw" type="checkbox" id="rd-compare" ${b.backups.length ? "checked" : "disabled"}><span>Compare with my backup${b.backups.length ? "" : " (no finished backup found)"}</span></label>
    ${b.backups.length ? `<label class="f"><span class="lbl">Backup to compare with</span><select id="rd-backup">${optionList(b.backups, (v) => v)}</select></label>` : ""}
    <label class="f"><span class="lbl">Keep a copy in</span><span style="display:flex;gap:8px"><input type="text" id="rd-save" value="${esc(b.reads_dir)}"><button type="button" class="btn" data-act="browse" data-target="rd-save" data-kind="folder" style="flex:none;height:40px">Browse…</button></span></label>
    ${st.session && st.session.state === "connected" ? `<div class="mut">✓ Connected: no power cycle needed.</div>` : ""}
    ${table.length ? `<div><button class="primary" data-act="read-go" ${busy() ? "disabled" : ""}>Read partition</button></div>` : ""}
  </div>
  ${state.job && state.job.kind === "read" ? consoleHtml() : ""}`;
}
const addr = () => {
  try {
    return localStorage.getItem("bootaddr") || "";
  } catch (e) {
    return "";
  }
};
function viewBoot() {
  const b = state.boot || (state.boot = { loading: false });
  if (!b.info && !b.error && !b.loading) {
    b.loading = true;
    fetch("/api/boot", { headers: { "X-Addr": addr(), "X-Pw": b.pw || "" } })
      .then(async (r) => {
        const j = await r.json();
        if (!r.ok) throw new Error(j.error);
        return j;
      })
      .then(
        (r) => {
          b.info = r;
        },
        (e) => {
          b.error = e.message;
        },
      )
      .finally(() => {
        b.loading = false;
        if (state.screen === "boot") drawView();
      });
  }
  const sel = b.sel || (b.info && b.info.boot),
    on = sel === "b",
    ready = b.info && !b.working,
    changed = ready && sel !== b.info.boot;
  return `${head("Boot order", "Which slot the modem boots at its next power-up: A is the OpenWrt image, B is the vendor firmware. Needs the modem running and reachable over SSH; the USB connection is not used.")}
  <div class="box" style="padding:18px;display:grid;gap:16px;max-width:760px">
    <label class="f"><span class="lbl">Modem address (empty: try 192.168.70.1, then the vendor's 192.168.0.1)</span><input type="text" id="boot-addr" value="${esc(addr())}" placeholder="192.168.70.1 or 192.168.1.1:22"></label>
    <label class="f"><span class="lbl">Root password (only if the modem has one and no key is installed; not saved)</span><input type="password" id="boot-pw" value="${esc(b.pw || "")}" autocomplete="off"></label>
    ${b.error ? `<div class="warn">${esc(b.error)}</div>` : b.info ? "" : `<div class="mut">Asking the modem…</div>`}
    <div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">
      <span style="font-weight:${on ? 400 : 700}">Slot A · OpenWrt</span>
      <button class="tog${on ? " on" : ""}" role="switch" aria-checked="${on}" data-act="boot-pick" ${ready ? "" : "disabled"}><i></i></button>
      <span style="font-weight:${on ? 700 : 400}">Slot B · vendor firmware</span>
      <button class="btn" data-act="boot-reload" ${b.working ? "disabled" : ""} style="margin-left:auto">Read again</button>
    </div>
    <div><button class="primary" data-act="boot-toggle" ${changed ? "" : "disabled"}>Change boot order</button></div>
    ${b.info ? `<div class="mut">Boots next: <b>slot ${b.info.boot.toUpperCase()}</b>. Running now: slot ${esc((b.info.running || "?").toUpperCase())}. A change applies at the next power-up; nothing reboots the modem for you.</div>` : ""}
    ${b.working ? `<div class="mut">Writing the boot record, one copy at a time…</div>` : ""}
    ${b.done ? `<div class="note">${esc(b.done)}</div>` : ""}
  </div>
  <dialog id="risk" style="max-width:560px;border:1px solid var(--line);border-radius:14px;background:var(--card);color:inherit;padding:24px">
    <h3 style="margin:0 0 12px">Change the boot order</h3>
    <div style="display:grid;gap:8px;line-height:1.5"><div>• Two priority bytes change in each of the four copies of the boot record; a copy of the whole partition is saved on this computer first.</div><div>• Keep the modem powered until this finishes. A power loss during a write can damage the boot record; the way back is a USB restore from your backup.</div></div>
    <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:20px"><button class="btn" data-act="risk-cancel" style="height:44px;padding:0 22px">Cancel</button><button class="primary" data-act="boot-go">I accept the risk, change it</button></div>
  </dialog>`;
}
function viewBuild() {
  if (!state.releases && !state.relError)
    api("/api/releases", {}).then(
      (r) => {
        state.releases = r.releases;
        if (state.screen === "build") drawView();
      },
      (e) => {
        state.relError = "Could not load the release list: " + e.message;
        if (state.screen === "build") drawView();
      },
    );
  return renderReleaseView(state, busy());
}

const WRITES = ["flash", "access"];
const RISK = {
  flash: [
    "Flash OpenWrt",
    "Choose a built/downloaded image or a verified backup rootfs, then write the selected slot.",
    [
      "I have a finished, verified backup of this unit (if not, cancel and take one first with Backup)",
      "I will keep the modem powered and the USB cable connected until it finishes",
      "The tool will ask you to type an exact phrase and to power-cycle the modem; I will do both myself",
      "No UART log is kept during a flash; start the UART monitor separately to watch the boot",
      "Without a rehearsal the first write to the selected slot is the real one",
      "The flash checks only the slot it writes (read back and compared); it does not read the rest of the board before or after",
    ],
  ],
  access: [
    "Root access",
    "Reads a fresh snapshot of slot B from the modem (about 130 MiB), builds a key-only SSH image from it, rehearses, then writes it. Only the overlay tail of rootfs_b changes.",
    [
      "The modem is idle and stays on stable power; the snapshot is read just before the write",
      "I will keep the modem powered and the USB cable connected until it finishes",
    ],
  ],
};
function viewWrite(action) {
  if (state.pw && state.pw.kind === action) return powerWizard(); // Power off, wait, then the job: the same steps as Backup
  const st = state.st,
    [title, sub, items] = RISK[action];
  const uart = st.uart && st.uart.running;
  const started = state.job && state.job.kind === action;
  return `${head(title, sub)}
  ${
    started
      ? ""
      : `${
          action === "flash"
            ? renderFlashForm(state, busy())
            : `<div class="mut">${uart ? "✓ UART monitor is running; its log is used." : "UART monitor is off. A write needs its log unless you tell the tool you have no adapter."}</div>
  <div><button class="primary" data-act="confirm-write">Start…</button></div>`
        }
  <dialog id="risk" style="max-width:560px;border:1px solid var(--line);border-radius:14px;background:var(--card);color:inherit;padding:24px">
    <h3 style="margin:0 0 12px">Risk of writing to the modem</h3>
    <div style="display:grid;gap:8px;line-height:1.5">
      <div>${esc(title)} writes to the modem's flash. Read this before you accept:</div>
      ${items.map((t) => `<div>• ${esc(t)}</div>`).join("")}
      <div>• This can leave the modem unbootable, and Stop cannot undo a write.</div>
      <div>• The way back from a failed write is a USB restore from your backup.</div>
      <div>• The tool still asks for its exact confirmation phrase, which you type yourself.</div>
    </div>
    <div style="display:flex;gap:10px;justify-content:flex-end;align-items:center;margin-top:20px"><button class="btn" data-act="risk-cancel" style="height:44px;padding:0 22px">Cancel</button><button class="primary" data-act="write" data-run="${action}">I accept the risk, start</button></div>
  </dialog>`
  }
  ${started ? consoleHtml() : ""}`;
}
function viewUart() {
  const st = state.st,
    u = st.uart && st.uart.running ? st.uart : null;
  state.uartTimer = setInterval(pollUart, 1000);
  pollUart();
  return `${head("UART monitor", "Captures the serial console to a log file. The guarded tools refuse a log that was not updated in the last minute.")}
  <div style="display:flex;gap:12px;align-items:flex-end;flex-wrap:wrap">
    <label class="f" style="min-width:260px"><span class="lbl">Adapter</span><select id="u-port" ${u ? "disabled" : ""}>${st.ports.length ? st.ports.map((p) => `<option value="${esc(p.device)}" ${u && u.port === p.device ? "selected" : ""}>${esc(p.device)} ${esc(p.desc)}</option>`).join("") : "<option value=''>No adapter found</option>"}</select></label>
    <label class="f"><span class="lbl">Baud</span><select id="u-baud" ${u ? "disabled" : ""}><option value="921600">921600 (X28 console)</option><option value="115200">115200</option><option value="0">Auto-detect</option></select></label>
    <button class="primary" data-act="uart" style="height:40px">${u ? "Disable UART" : "Enable UART"}</button>
  </div>
  <div class="mut" id="u-status">${u ? `Listening on ${esc(u.port)} @ ${u.baud}` : "UART monitoring is off."}</div>
  <div class="log" style="flex:1;min-height:220px"><pre id="u-text"></pre></div>`;
}
async function pollUart() {
  if (state.screen !== "uart") return clearInterval(state.uartTimer);
  try {
    const d = await api("/api/uart/tail");
    const t = $("#u-text");
    if (!t) return;
    t.textContent = d.text || (d.status ? "[waiting for output]" : "");
    t.parentElement.scrollTop = t.parentElement.scrollHeight;
    state.st.uart = d.status;
    const s = $("#u-status");
    if (s)
      s.textContent =
        d.status && d.status.running
          ? `Listening on ${d.status.port} @ ${d.status.baud} · ${d.status.bytes} bytes → ${d.status.path}`
          : "UART monitoring is off.";
  } catch (e) {
    /* page closed or server stopped */
  }
}
function viewWizard() {
  return state.pw
    ? powerWizard()
    : `${head("Connect device", "")}${state.job ? consoleHtml() : ""}<div><button class="btn" data-go="home">Back</button></div>`;
}

function drawView() {
  const v = {
    home: viewHome,
    wizard: viewWizard,
    backup: viewBackup,
    uart: viewUart,
    flash: () => viewWrite("flash"),
    access: () => viewWrite("access"),
    build: viewBuild,
    boot: viewBoot,
    read: viewRead,
  }[state.screen];
  const away = busy() && state.screen !== jobScreen(state.job.kind);
  $("#view").innerHTML =
    (away
      ? `<div class="warn" style="display:flex;align-items:center;gap:12px"><span style="flex:1">A job is running (${esc(state.job.kind)}). Other actions wait until it finishes.</span><button class="btn" data-go="${jobScreen(state.job.kind)}">Show it</button></div>`
      : "") + v();
  if (away)
    document
      .querySelectorAll(STARTS.map((a) => `#view [data-act=${a}]`).join(","))
      .forEach((b) => {
        b.disabled = true;
      });
  if (state.job && $("#console")) drawConsole();
  const next = $("#pwgo");
  if (next) next.focus();
}

/* ---------- events ---------- */
document.addEventListener("click", (e) => {
  const row = e.target.closest("[data-pick]");
  if (row && e.target.tagName !== "INPUT") {
    const r = document.getElementById(row.dataset.pick);
    if (r) {
      r.checked = true;
      state.readPart = r.value;
    }
  }
});
document.addEventListener("click", async (e) => {
  const t = e.target.closest("[data-go],[data-act],[data-send]");
  if (!t) return;
  if (t.dataset.go) return go(t.dataset.go);
  if (t.dataset.send !== undefined)
    return api(`/api/job/${state.job.id}/input`, { text: t.dataset.send });
  const a = t.dataset.act;
  if (busy() && STARTS.includes(a)) return;
  if (a === "connect") {
    state.screen = "wizard";
    return openPower("identify", {});
  }
  if (a === "quit") {
    try {
      await api("/api/quit", {});
    } catch (er) {
      return alert(er.message);
    }
    document.body.innerHTML = `<div style="padding:64px;text-align:center"><h2>X28 Flasher has stopped</h2><p class="lead" style="margin-top:8px">Open the app again to continue. You can close this tab.</p></div>`;
    return;
  }
  if (a === "setup" || a === "libusb") {
    state.job = null;
    if (await start(a)) drawView();
    return;
  }
  if (a === "restart") {
    try {
      await api("/api/restart", {});
    } catch (er) {
      return alert(er.message);
    }
    t.disabled = true;
    t.textContent = "Restarting…";
    for (let n = 0; n < 60; n++) {
      // same port and token: wait for it to answer, then reload
      await new Promise((r) => setTimeout(r, 1000));
      try {
        await api("/api/state");
        return location.reload();
      } catch (er) {
        /* still starting */
      }
    }
    return;
  }
  if (a === "browse" || a === "loader") {
    const kind = a === "loader" ? "file" : t.dataset.kind;
    try {
      const { path } = await api("/api/pick", {
        kind,
        prompt:
          kind === "file"
            ? "Choose the download agent (DA_BR.bin)"
            : "Choose a folder",
      });
      if (!path) return;
      if (a === "loader") {
        await api("/api/loader", { path });
        await refresh();
        return drawView();
      }
      const el = $("#" + t.dataset.target);
      if (
        el.tagName === "SELECT" &&
        ![...el.options].some((o) => o.value === path)
      )
        el.add(new Option(path, path));
      el.value = path;
      if (t.dataset.target === "bd-backup") {
        // a chosen folder must be a finished backup before Build is allowed
        const { problem } = await api("/api/check_backup", { path });
        if (problem) alert(problem);
        if ($("#bd-go"))
          $("#bd-go").disabled = !!problem || busy() || !state.st.build.docker;
      }
    } catch (er) {
      alert(er.message);
    }
    return;
  }
  if (a === "disconnect") {
    try {
      await api("/api/session", {});
    } catch (er) {
      alert(er.message);
    }
    await refresh();
    return drawView();
  }
  if (a === "copy-donate") {
    const addr = $("#donate").textContent;
    try {
      await navigator.clipboard.writeText(addr);
      t.textContent = "Copied";
    } catch (er) {
      const r = document.createRange();
      r.selectNodeContents($("#donate"));
      const sel = getSelection();
      sel.removeAllRanges();
      sel.addRange(r);
      t.textContent = "Selected: press copy";
    }
    setTimeout(() => {
      t.textContent = "Copy address";
    }, 2000);
    return;
  }
  if (a === "boot-reload") {
    try {
      localStorage.setItem("bootaddr", $("#boot-addr").value.trim());
    } catch (e) {
      /* not saved */
    }
    const pw = $("#boot-pw").value;
    state.boot = { pw };
    return drawView();
  }
  if (a === "boot-pick") {
    state.boot.sel =
      (state.boot.sel || state.boot.info.boot) === "a" ? "b" : "a";
    return drawView();
  }
  if (a === "boot-toggle") {
    state.boot.pw = $("#boot-pw").value;
    try {
      localStorage.setItem("bootaddr", $("#boot-addr").value.trim());
    } catch (e) {
      /* not saved */
    }
    return $("#risk").showModal();
  }
  if (a === "boot-go") {
    $("#risk").close();
    const b = state.boot,
      want = b.sel;
    b.working = true;
    b.done = null;
    drawView();
    try {
      b.info = await api("/api/boot", {
        slot: want,
        addr: addr(),
        pw: b.pw || "",
      });
      b.error = null;
      b.done = `Slot ${want.toUpperCase()} will boot at the next power-up.`;
    } catch (er) {
      b.error = er.message;
    }
    b.working = false;
    b.sel = null;
    return drawView();
  }
  if (a === "pw-next") return pwNext();
  if (a === "pw-cancel") {
    if (state.pw && state.pw.timer) clearInterval(state.pw.timer);
    state.pw = null;
    return go("home");
  }
  if (a === "backup")
    return openPower("backup", {
      out: $("#bk-out").value,
      loader: $("#bk-loader")?.value,
      twice: $("#bk-twice").checked,
      allow_incomplete: $("#bk-incomplete").checked,
    });
  if (a === "bd-beta") {
    state.bdBeta = t.checked;
    return drawView();
  }
  if (a === "fl-source") {
    state.flSlot =
      document.querySelector('input[name="fl-slot"]:checked')?.value || "a";
    state.flBackup = $("#fl-backup").value;
    state.flImage = $("#fl-image")?.value || state.flImage;
    state.flBackupRootfs =
      $("#fl-backup-rootfs")?.value || state.flBackupRootfs;
    state.flSource = t.value;
    return drawView();
  }
  if (a === "bd-source") {
    state.bdSource = t.value;
    return drawView();
  }
  if (a === "build") {
    const source =
      document.querySelector('input[name="bd-source"]:checked')?.value ||
      "backup";
    const params = {
      source,
      backup: $("#bd-backup")?.value || "",
      tag: $("#bd-tag")?.value,
    };
    if (!params.tag) return alert("The release list is not loaded yet.");
    if (source === "release") {
      state.job = null;
      if (await start("build", params)) drawView();
      return;
    }
    try {
      const { problem } = await api("/api/check_backup", {
        path: params.backup,
      });
      if (problem) return alert(problem);
    } catch (er) {
      return alert(er.message);
    }
    state.job = null;
    if (await start("build", params)) drawView();
    return;
  }
  if (a === "read-go") {
    const part = document.querySelector('input[name="rd-part"]:checked')?.value;
    if (!part) return alert("Choose a partition.");
    return openPower("read", {
      partition: part,
      compare: $("#rd-compare").checked,
      backup: $("#rd-backup")?.value,
      save: $("#rd-save").value,
    });
  }
  if (a === "run") {
    if (t.dataset.run === "read" || t.dataset.run === "test")
      return openPower(t.dataset.run, {}); // these talk to the modem: power steps, or the open connection
    state.job = null;
    if (await start(t.dataset.run)) drawView();
    return;
  }
  if (a === "write") {
    $("#risk")?.close(); // the dialog is the user's accept; the server refuses without accept: true too
    state.job = null;
    const params = { accept: true };
    if (t.dataset.run === "flash") {
      Object.assign(params, {
        slot:
          document.querySelector('input[name="fl-slot"]:checked')?.value || "a",
        candidate: $("#fl-image")?.value || "",
        backup_rootfs: $("#fl-backup-rootfs")?.value || null,
        backup: $("#fl-backup").value.trim(),
        mode: $("#fl-rehearse")?.checked ? "identical" : "write",
        prior: $("#fl-prior")?.value || "",
      });
      try {
        const { problem } = await api("/api/check_backup", {
          path: params.backup,
        });
        if (problem) return alert(problem);
      } catch (er) {
        return alert(er.message);
      }
    }
    return openPower(t.dataset.run, params); // Power off and 10 s first; the job starts when they end
  }
  if (a === "refresh-releases") {
    state.releases = null;
    state.relError = "";
    return drawView();
  } // viewBuild fetches the list again
  if (a === "confirm-write") return $("#risk").showModal();
  if (a === "risk-cancel") return $("#risk").close();
  if (a === "stop") {
    const j = state.job;
    await api(`/api/job/${j.id}/stop`, { force: false });
    return;
  }
  if (a === "uart") {
    const on = !(state.st.uart && state.st.uart.running);
    try {
      await api("/api/uart", {
        on,
        port: $("#u-port").value,
        baud: Number($("#u-baud").value),
      });
    } catch (er) {
      alert(er.message);
    }
    await refresh();
    drawView();
  }
});
document.addEventListener("change", (e) => {
  if (e.target.name === "rd-part") state.readPart = e.target.value; // the Read list survives a redraw
});
document.addEventListener("change", (e) => {
  // the rehearsal switch: off means the real write, which builds on a verified rehearsal
  if (e.target.id === "fl-rehearse" && $("#fl-prior-row"))
    $("#fl-prior-row").style.display = e.target.checked ? "none" : "";
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const el = $("#answer");
  if (el && state.job) {
    const text = el.value;
    el.value = "";
    await api(`/api/job/${state.job.id}/input`, { text });
  }
});
(async () => {
  await refresh();
  const j = state.st.job; // the server holds the job: a reloaded page picks a running one up again
  if (j && j.running) {
    state.screen = jobScreen(j.kind);
    watch(j);
  }
  drawView();
})();
