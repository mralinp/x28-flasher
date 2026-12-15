import assert from 'node:assert/strict';
import test from 'node:test';
import { renderFlashForm } from '../../tools/x28-flasher/gui/flash-view.mjs';

test('the source controls and disables the flash form appropriately', () => {
  const state = { st: { build: { images: [], backups: ['/backup'], rehearsals: [], stale_rehearsals: 0 } } };
  const draw = (busy = false) => renderFlashForm(state, busy);
  const disabled = 'data-act="confirm-write" disabled';
  assert(draw().includes(disabled));

  Object.assign(state, { flSource: 'backup', flSlot: 'b', flBackupRootfs: 'a' });
  let view = draw();
  assert(!view.includes(disabled));
  assert(draw(true).includes(disabled));
  assert(view.includes('id="fl-backup-rootfs"'));
  assert(view.includes('name="fl-slot" value="b" checked'));
  assert(!view.includes('id="fl-image"'));
  assert(!view.includes('id="fl-rehearse"'));
  assert(view.includes('not a full-device restore'));

  state.flBackup = '/backup/"quoted"';
  assert(draw().includes('value="/backup/&quot;quoted&quot;"'));
  state.st.build.backups = [];
  state.flBackup = '';
  assert(draw().includes('placeholder="Folder of your complete verified backup"'));
  assert(!draw().includes(disabled));

  state.flSource = 'image';
  state.st.build.images = ['/built'];
  view = draw();
  assert(view.includes('id="fl-image"'));
  assert(view.includes('id="fl-rehearse"'));
  assert(!view.includes('id="fl-backup-rootfs"'));
  assert(!view.includes(disabled));
});
