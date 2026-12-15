import assert from 'node:assert/strict';
import test from 'node:test';
import { renderReleaseView } from '../../tools/x28-flasher/gui/release-view.mjs';

test('release choices keep beta entries opt-in for both sources', () => {
  const state = {
    st: { build: { docker: true, backups: [] } },
    releases: [
      { tag: 'v2-beta', beta: true, signed: true, date: '' },
      { tag: 'v1', beta: false, signed: true, date: '' },
    ],
  };
  for (const source of ['release', 'backup']) {
    state.bdSource = source;
    state.bdBeta = false;
    let view = renderReleaseView(state, false);
    assert(view.includes('value="v1"'));
    assert(!view.includes('value="v2-beta"'));
    state.bdBeta = true;
    view = renderReleaseView(state, false);
    assert(view.includes('value="v1"'));
    assert(view.includes('value="v2-beta"'));
  }
  state.releases = state.releases.filter((release) => release.beta);
  state.bdBeta = false;
  const view = renderReleaseView(state, false);
  assert(!view.includes('value="v2-beta"'));
  assert(view.includes('id="bd-go" data-act="build" disabled'));
});
