import test from 'node:test';
import assert from 'node:assert/strict';
import { processReview } from './review-gate.mjs';

function fixture() {
  const parties = { seller: 's', buyer: 'b' };
  const deal = { ...parties, order: 'o' };
  const invite = { ...deal, id: 'i', source: 'system', type: 'buyer_review', expires: 30 };
  const order = { ...parties, id: 'o', completed: true, returned: false, disputed: false, cancelled: false };
  const before = { ...deal, state: 'absent' };
  const after = { ...deal, state: 'submitted', id: 'r', rating: 5, text: 'Approved' };
  const calls = { lookups: 0, posts: [], messages: 0 };
  const claims = new Set();
  const api = {
    now: () => 20,
    authorizedText: 'Approved',
    order: async () => ({ ...order }),
    async lookup() {
      calls.lookups++;
      return { ...(calls.posts.length ? after : before) };
    },
    async claimOnce(key) {
      const k = JSON.stringify(key);
      if (claims.has(k)) return false;
      claims.add(k);
      return true;
    },
    async publishBuyerReview(request) {
      calls.posts.push(request);
      return { id: 'r' };
    },
    async sendMessage() { calls.messages++; throw new Error('Chat is not a review channel'); },
  };
  return { invite, order, before, after, api, calls };
}

for (const state of ['submitted', 'published']) {
  test('independent lookup confirms ' + state, async () => {
    const { invite, api, after, calls } = fixture();
    after.state = state;
    assert.equal(await processReview(invite, api), state);
    assert.equal(calls.lookups, 2);
    assert.deepEqual(calls.posts, [
      { order: 'o', buyer: 'b', seller: 's', invitation: 'i', rating: 5, text: 'Approved' },
    ]);
    assert.equal(calls.messages, 0);
  });
}

test('missing review method leaves manual work and never sends chat text', async () => {
  const { invite, api, calls } = fixture();
  delete api.publishBuyerReview;
  assert.equal(await processReview(invite, api), 'manual');
  assert.equal(calls.posts.length, 0);
  assert.equal(calls.messages, 0);
});

test('only current system invitations for buyer reviews qualify', async () => {
  for (const patch of [{ source: 'buyer' }, { type: 'seller_review' }, { expires: 19 },
    { expires: 20 }, { expires: undefined }, { id: '' }, { order: '' }, { seller: '' }, { buyer: '' }]) {
    const { invite, api, calls } = fixture();
    assert.equal(await processReview({ ...invite, ...patch }, api), 'held', JSON.stringify(patch));
    assert.equal(calls.posts.length, 0);
  }
});

test('a live platform invitation is sufficient when order details are unavailable', async () => {
  for (const [label, lookup] of [
    ['missing method', undefined],
    ['no match', async () => null],
    ['unavailable', async () => ({ state: 'unavailable' })],
    ['unknown status', async () => ({ seller: 's', buyer: 'b', id: 'o', status: 'unknown' })],
    ['completion unconfirmed', async () => ({ seller: 's', buyer: 'b', id: 'o', completed: false })],
    ['timeout', async () => { throw new Error('timeout'); }],
  ]) {
    const { invite, api, calls } = fixture();
    if (lookup) api.order = lookup;
    else delete api.order;
    assert.equal(await processReview(invite, api), 'submitted', label);
    assert.equal(calls.posts.length, 1, label);
    assert.equal(calls.lookups, 2, label);
    assert.equal(calls.messages, 0, label);
  }
});

test('explicit disputes, cancellations, returns and mismatched orders block submission', async () => {
  for (const patch of [{ returned: true }, { disputed: true }, { cancelled: true },
    { id: 'other' }, { seller: 'other' }, { buyer: 'other' }]) {
    const { invite, api, order, calls } = fixture();
    Object.assign(order, patch);
    assert.equal(await processReview(invite, api), 'held', JSON.stringify(patch));
    assert.equal(calls.posts.length, 0);
  }
});

test('a return discovered after the claim blocks a previously eligible invitation', async () => {
  const { invite, order, api, calls } = fixture();
  const claimOnce = api.claimOnce;
  api.claimOnce = async key => {
    order.returned = true;
    return claimOnce(key);
  };
  assert.equal(await processReview(invite, api), 'held');
  assert.equal(calls.posts.length, 0);
});

test('an order lookup failure cannot waive the independent prior review check', async () => {
  for (const result of [null, { state: 'absent' }, new Error('timeout')]) {
    const { invite, api, calls } = fixture();
    delete api.order;
    api.lookup = async () => {
      if (result instanceof Error) throw result;
      return result;
    };
    assert.equal(await processReview(invite, api), 'held');
    assert.equal(calls.posts.length, 0);
    assert.equal(calls.messages, 0);
  }
});

test('unknown or unrelated prior review status is not permission to publish', async () => {
  for (const patch of [{ state: 'unknown' }, { order: 'other' }, { seller: 'other' }, { buyer: 'other' }]) {
    const { invite, api, before, calls } = fixture();
    Object.assign(before, patch);
    assert.equal(await processReview(invite, api), 'held');
    assert.equal(calls.posts.length, 0);
    assert.ok(calls.lookups <= 1);
  }
});

test('an existing review is never overwritten', async () => {
  for (const state of ['submitted', 'published']) {
    const { invite, api, before, after, calls } = fixture();
    Object.assign(before, after, { state, text: 'Earlier', rating: 4 });
    assert.equal(await processReview(invite, api), 'existing');
    assert.equal(calls.lookups, 1);
    assert.equal(calls.posts.length, 0);
  }
});

test('concurrent invitations for one order can only post once', async () => {
  const { invite, api, calls } = fixture();
  await Promise.all([invite, invite, { ...invite, id: 'new' }].map(item => processReview(item, api)));
  assert.equal(calls.posts.length, 1);
});

test('an ambiguous post never causes another send even if the lookup still says absent', async () => {
  for (const outcome of [null, {}, new Error('timeout')]) {
    const { invite, api, before, calls } = fixture();
    api.lookup = async () => ({ ...before });
    api.publishBuyerReview = async request => {
      calls.posts.push(request);
      if (outcome instanceof Error) throw outcome;
      return outcome;
    };
    assert.equal(await processReview(invite, api), 'pending');
    await processReview({ ...invite, id: 'second' }, api);
    assert.equal(calls.posts.length, 1);
    assert.equal(calls.messages, 0);
  }
});

test('receipt alone or wrong review in follow-up lookup never proves publication', async () => {
  for (const patch of [{ state: 'absent' }, { state: 'unknown' }, { id: 'different' },
    { seller: 'different' }, { buyer: 'different' }, { order: 'different' },
    { rating: 4 }, { text: 'Different' }]) {
    const { invite, api, after, calls } = fixture();
    Object.assign(after, patch);
    assert.equal(await processReview(invite, api), 'pending', JSON.stringify(patch));
    assert.equal(calls.lookups, 2);
    assert.equal(calls.posts.length, 1);
  }
});
