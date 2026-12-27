import test from 'node:test';
import assert from 'node:assert/strict';
import { canRemove, cleanup, submitOnce } from './delivery-gate.mjs';

function fixture() {
  const key = { owner: '1', tgChat: '1', tgMessage: 42, chat: 'c', question: 'q', rev: 1, attempt: 'a', out: 'm' };
  const card = { ...key, kind: 'operator', text: 'Approved', state: 'verified', closed: true,
    fromBot: true, private: true, needsAction: false, pinned: false };
  const inbound = { id: 'q', author_id: 'b', direction: 'in', type: 'text', created: 10, content: { text: 'Hi' } };
  const outbound = { id: 'm', author_id: 's', direction: 'out', type: 'text', created: 11, content: { text: 'Approved' } };
  const proof = { ...key, seller: 's', complete: true, history: [inbound, outbound] };
  return { card, proof, inbound, outbound };
}

test('only an exact verified reply permits cleanup', () => {
  const { card, proof } = fixture();
  assert.equal(canRemove(card, proof), true);
  for (const change of [{ kind: 'report' }, { state: 'sent' }, { state: 'sending' }, { closed: false },
    { fromBot: false }, { private: false }, { pinned: true }, { needsAction: true }, { text: '' }]) {
    assert.equal(canRemove({ ...card, ...change }, proof), false, JSON.stringify(change));
  }
});

test('reject stale identifiers and wrong recipient even if both records match', () => {
  const { card, proof } = fixture();
  for (const key of ['owner', 'tgChat', 'tgMessage', 'chat', 'question', 'rev', 'attempt', 'out']) {
    const changed = typeof proof[key] === 'number' ? proof[key] + 1 : 'other';
    assert.equal(canRemove(card, { ...proof, [key]: changed }), false, key);
    assert.equal(canRemove({ ...card, [key]: '' }, { ...proof, [key]: '' }), false, key);
  }
  assert.equal(canRemove({ ...card, tgChat: '2' }, { ...proof, tgChat: '2' }), false);
  assert.equal(canRemove(card, { ...proof, complete: false }), false);
});

test('outgoing id, sender, content and strict chronology are required', () => {
  const { card, proof, inbound, outbound } = fixture();
  for (const change of [{ id: 'older' }, { author_id: 'b' }, { direction: 'in' }, { type: 'deleted' },
    { content: { text: 'Other' } }, { created: 9 }, { created: 10 }]) {
    const history = [inbound, { ...outbound, ...change }];
    assert.equal(canRemove(card, { ...proof, history }), false, JSON.stringify(change));
  }
  for (const history of [[], [outbound], [inbound], [inbound, outbound, { ...inbound, id: 'q2', created: 12 }],
    [{ ...outbound, id: 'prev', created: 9 }, inbound, { ...outbound, content: { text: 'Other' } }]]) {
    assert.equal(canRemove(card, { ...proof, history }), false, JSON.stringify(history));
  }
});

function fakeIO(current, result) {
  const calls = [], finishes = [];
  return { calls, finishes, async reserve() { return current; },
    async remove(chat, message) {
      calls.push([chat, message]);
      if (result instanceof Error) throw result;
      return result;
    },
    async finish(card, state) { finishes.push([card.tgMessage, state]); },
    async send() { assert.fail('cleanup must never send a buyer message'); } };
}

test('double tap and concurrent choice produce only one post, pending verification', async () => {
  const { card } = fixture();
  const intent = { ...card, seller: 's' };
  const keys = new Set(), posts = [], receipts = [];
  const io = {
    async claimOnce(request) {
      const key = JSON.stringify([request.seller, request.chat, request.question]);
      if (keys.has(key)) return false;
      keys.add(key); return true;
    },
    async postApproved(request) { posts.push(request.text); return { id: 'm' }; },
    async rememberAck(request, out) { receipts.push([request.attempt, out]); },
  };
  const results = await Promise.all([submitOnce(intent, io), submitOnce(intent, io),
    submitOnce({ ...intent, attempt: 'b', text: 'Different draft' }, io)]);
  assert.deepEqual(results, ['verify', 'held', 'held']);
  assert.deepEqual(posts, ['Approved']);
  assert.deepEqual(receipts, [['a', 'm']]);
});

test('timeout or no message ID never confirms a send and never posts again', async () => {
  const { card } = fixture();
  for (const result of [null, { ok: true }, new Error('timeout')]) {
    let posts = 0, claimed = false;
    const intent = { ...card, seller: 's' };
    const io = {
      async claimOnce() { if (claimed) return false; claimed = true; return true; },
      async postApproved() { posts++; if (result instanceof Error) throw result; return result; },
      async rememberAck() { assert.fail('missing receipt'); },
    };
    assert.equal(await submitOnce(intent, io), 'uncertain');
    assert.equal(await submitOnce(intent, io), 'held');
    assert.equal(posts, 1);
  }
});

test('preserve pinned items, ongoing work, and ambiguous or partial histories', () => {
  const { card, proof, inbound, outbound } = fixture();
  for (const change of [{ waiting: true }, { awaitingApproval: true }, { sending: true }, { pinned: true }])
    assert.equal(canRemove({ ...card, ...change }, proof), false);
  for (const history of [[inbound, outbound, outbound], [inbound, { ...outbound, chat_id: 'other' }],
    [inbound, outbound, { ...inbound, id: 'other', created: 10 }], [inbound, outbound, null]])
    assert.equal(canRemove(card, { ...proof, history }), false);
});

test('a concurrent edit or lost reservation prevents deletion', async () => {
  const { card, proof } = fixture();
  for (const current of [null, { ...card, rev: 2 }, { ...card, needsAction: true }, { ...card, tgMessage: 43 }]) {
    const io = fakeIO(current, { ok: true, result: true });
    assert.equal(await cleanup(card, proof, io), 'held');
    assert.deepEqual(io.calls, []);
  }
});

test('invalid proof never calls Telegram and malformed success never confirms deletion', async () => {
  const { card, proof } = fixture();
  const io = fakeIO(card, { ok: true, result: true });
  assert.equal(await cleanup(card, { ...proof, history: [] }, io), 'held');
  assert.deepEqual(io.calls, []);
  for (const result of [{ ok: true }, { ok: true, result: false }, { ok: false, result: true }]) {
    const invalid = fakeIO(card, result);
    const state = await cleanup(card, proof, invalid);
    assert.ok(['retry', 'blocked'].includes(state));
    assert.deepEqual(invalid.finishes, [[42, state]]);
  }
});

for (const [label, result, expected] of [
  ['explicit success', { ok: true, result: true }, 'deleted'],
  ['already absent', { ok: false, error_code: 400, description: 'Bad Request: message to delete not found' }, 'absent'],
  ['timeout', new Error('timeout'), 'retry'],
  ['rate limit', { ok: false, error_code: 429, parameters: { retry_after: 3 } }, 'retry'],
  ['forbidden', { ok: false, error_code: 403, description: 'Forbidden' }, 'blocked'],
]) {
  test('Telegram cleanup: ' + label, async () => {
    const { card, proof } = fixture();
    const io = fakeIO(card, result);
    assert.equal(await cleanup(card, proof, io), expected);
    assert.deepEqual(io.calls, [['1', 42]]);
    assert.deepEqual(io.finishes, [[42, expected]]);
  });
}
