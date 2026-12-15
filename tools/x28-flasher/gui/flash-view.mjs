import { esc, leaf, optionList } from "./html.mjs";

const imageLabel = (p, i) => {
  const m = leaf(p).match(/(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)$/);
  return m
    ? `Built ${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}${i === 0 ? "  ·  newest" : ""}`
    : leaf(p);
};

export function renderFlashForm(state, isBusy) {
  const st = state.st,
    b = st.build,
    saved = state.flSource === "backup";
  const blocked =
    !saved && !b.images.length
      ? "No built/downloaded image yet. Get an image first, or choose a backup rootfs."
      : "";
  return `<div class="box" style="padding:18px;display:grid;gap:14px;max-width:760px">
    <div><span class="lbl">Image source</span>
      <label class="chk"><input type="radio" name="fl-source" value="image" data-act="fl-source" ${saved ? "" : "checked"}><span>Built / downloaded image</span></label>
      <label class="chk"><input type="radio" name="fl-source" value="backup" data-act="fl-source" ${saved ? "checked" : ""}><span>Rootfs from a verified backup (restore saved firmware)</span></label>
    </div>
    <div><span class="lbl">Target slot to write</span>
      <div style="display:flex;gap:10px;margin-top:6px;flex-wrap:wrap">
        <label class="chk" style="border:1px solid var(--acc);border-radius:10px;padding:10px 14px"><input type="radio" name="fl-slot" value="a" ${state.flSlot === "b" ? "" : "checked"}><span><b>Slot A</b> · replaces the image in A, even if A is selected to boot. Slot B and boot order stay unchanged.</span></label>
        <label class="chk" style="border:1px solid var(--line);border-radius:10px;padding:10px 14px"><input type="radio" name="fl-slot" value="b" ${state.flSlot === "b" ? "checked" : ""}><span><b>Slot B</b> · replaces the image in B, even if A is selected to boot. Slot A and boot order stay unchanged. Select B in Boot order afterwards if needed.</span></label>
      </div></div>
    ${
      saved
        ? `<label class="f"><span class="lbl">Source rootfs in the backup</span><select id="fl-backup-rootfs"><option value="a" ${state.flBackupRootfs === "b" ? "" : "selected"}>rootfs_a</option><option value="b" ${state.flBackupRootfs === "b" ? "selected" : ""}>rootfs_b</option></select></label>
      <p class="mut">Writes the exact saved rootfs and its settings. To return to vendor firmware, use this unit's original vendor backup. This is not a full-device restore; boot order and other partitions stay unchanged.</p>`
        : `<label class="f"><span class="lbl">Image to flash</span><select id="fl-image">${optionList(b.images, imageLabel, state.flImage)}</select></label>`
    }
    <label class="f"><span class="lbl">Verified backup of this unit${saved ? " (image source)" : ""}</span><span style="display:flex;gap:8px"><input type="text" id="fl-backup" list="fl-backups" value="${esc(state.flBackup ?? b.backups[0] ?? "")}" placeholder="Folder of your complete verified backup"><datalist id="fl-backups">${optionList(b.backups, (v) => v)}</datalist><button type="button" class="btn" data-act="browse" data-target="fl-backup" data-kind="folder" style="flex:none;height:40px">Browse…</button></span></label>
    ${saved ? "" : `<label class="chk"><input class="sw" type="checkbox" id="fl-rehearse" checked><span><b>Rehearsal</b> · write the unit's own original back, read it back and compare: it proves the path before the real write. Optional; turn it off for the real write${b.stale_rehearsals && !b.rehearsals.length ? " (your last rehearsal was made with an older version of the app)" : ""}.</span></label>`}
    ${!saved && b.rehearsals.length ? `<label class="f" id="fl-prior-row" style="display:none"><span class="lbl">Rehearsal the write builds on (verified, from the last 24 h)</span><select id="fl-prior"><option value="">None: write without a rehearsal</option>${optionList(b.rehearsals)}</select></label>` : ""}
    ${blocked ? `<div class="warn">${esc(blocked)}</div>` : ""}
    <div><button class="primary" data-act="confirm-write" ${blocked || isBusy ? "disabled" : ""}>Start…</button></div>
  </div>`;
}
