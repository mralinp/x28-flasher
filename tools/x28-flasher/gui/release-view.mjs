import { consoleHtml, esc, head } from "./html.mjs";

export function renderReleaseView(state, isBusy) {
  const releases = (state.releases || []).filter(
    (r) => state.bdBeta || !r.beta,
  );
  const signed = releases.filter((r) => r.signed);
  const src =
    state.bdSource || (state.releases && !signed.length ? "backup" : "release"); // the signed download when a release has one
  const list = src === "release" ? signed : releases;
  const pick = Math.max(
    0,
    list.findIndex((r) => !r.beta),
  ); // the newest stable release, else the newest
  const st = state.st,
    b = st.build,
    sel = (id, items, empty) =>
      items.length
        ? `<select id="${id}">${items.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("")}</select>`
        : `<input type="text" id="${id}" placeholder="${empty}">`;
  const blocked =
    src === "release"
      ? state.releases && !signed.length
        ? "No release carries a signed image yet. Build one from your backup instead."
        : ""
      : !b.docker
        ? "Docker is not installed. Install and start Docker Desktop, then reload."
        : !b.backups.length
          ? "Build needs a finished backup. Run Backup to the end first, or choose a backup folder below."
          : "";
  const opt = (v, title, text) =>
    `<label class="chk" style="border:1px solid var(--${src === v ? "acc" : "line"});border-radius:10px;padding:10px 14px"><input type="radio" name="bd-source" value="${v}" data-act="bd-source" ${src === v ? "checked" : ""}><span><b>${title}</b> · ${text}</span></label>`;
  return `${head("Get an image", "Either download a release's signed image, or build one from the release's assembly bundle and your backup. Writes only under private/build; nothing touches the modem.")}
  <div class="box" style="padding:18px;display:grid;gap:14px;max-width:760px">
    <div style="display:grid;gap:8px">
      ${opt("release", "Download the signed image", "the image GitHub built for that release, checked against the X28 signing key before it is kept. No Docker needed.")}
      ${opt("backup", "Build from my backup", "assembles the image here from the release's assembly bundle and the stock files of your own backup. Needs Docker.")}
    </div>
    ${src === "backup" ? `<label class="f"><span class="lbl">Backup to build from</span><span style="display:flex;gap:8px">${sel("bd-backup", b.backups, "Folder of a finished backup")}<button type="button" class="btn" data-act="browse" data-target="bd-backup" data-kind="folder" style="flex:none;height:40px">Browse…</button></span></label>` : ""}
    <label class="chk"><input type="checkbox" data-act="bd-beta" ${state.bdBeta ? "checked" : ""}><span>Include beta releases</span></label>
    <label class="f"><span class="lbl">Version</span>${state.releases ? (list.length ? `<select id="bd-tag">${list.map((r, i) => `<option value="${esc(r.tag)}" ${i === pick ? "selected" : ""}>${esc(r.tag)}  ${r.beta ? "beta" : "stable"}  ·  ${esc(r.date)}${i === 0 ? "  ·  newest" : ""}${i === pick && !r.beta ? "  ·  recommended" : ""}</option>`).join("")}</select><span class="mut" style="font-size:12.5px">${list.some((r) => !r.beta) ? "Stable releases are tested; beta ones are pre-releases. The newest stable one is selected." : "Showing beta releases; the newest is selected."}</span>` : `<span class="mut">No matching release. Enable beta releases or refresh versions.</span>`) : `<span class="mut">${state.relError ? esc(state.relError) : "Loading the release list from GitHub…"}</span>`}</label>
    <div><button type="button" class="btn" data-act="refresh-releases">Refresh versions</button></div>
    ${blocked ? `<div class="warn">${esc(blocked)}</div>` : ""}
    <div><button class="primary" id="bd-go" data-act="build" ${isBusy || blocked || !list.length ? "disabled" : ""}>${src === "release" ? "Download image" : "Build image"}</button></div>
  </div>
  ${state.job && state.job.kind === "build" ? consoleHtml() : ""}`;
}
