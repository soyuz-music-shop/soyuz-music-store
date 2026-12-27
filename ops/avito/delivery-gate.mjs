// Gate for the operator's private Telegram message only. No sending capability.
// Snapshots must come from trusted storage and an independent Avito history GET.
// Use string identifiers, whole epoch seconds and unmodified message text.
const id = value => typeof value === 'string' && value.trim() === value && value.length > 0;
const positive = value => Number.isSafeInteger(value) && value > 0;
const linkage = ['owner', 'tgChat', 'tgMessage', 'chat', 'question', 'rev', 'attempt', 'out'];

export function canRemove(card, proof) {
  if (!card || !proof || card.kind !== 'operator' || card.state !== 'verified' ||
      card.fromBot !== true || card.private !== true || card.pinned !== false ||
      card.closed !== true || card.needsAction !== false || card.waiting === true ||
      card.awaitingApproval === true || card.sending === true ||
      typeof card.text !== 'string' || !card.text.trim()) return false;
  if (!id(card.owner) || !/^[1-9]\d*$/.test(card.owner) || card.owner !== card.tgChat ||
      !positive(card.tgMessage) || !positive(card.rev) ||
      ![card.chat, card.question, card.attempt, card.out, proof.seller].every(id) ||
      card.question === card.out || proof.seller === '0' ||
      !linkage.every(k => card[k] === proof[k])) return false;
  // Complete means all pages from the anchor through the most recent event.
  if (proof.complete !== true || !Array.isArray(proof.history)) return false;
  const seen = new Set();
  let question, reply;
  for (const msg of proof.history) {
    if (!msg || !id(msg.id) || !positive(msg.created) || seen.has(msg.id) ||
        (msg.chat_id !== undefined && msg.chat_id !== card.chat)) return false;
    seen.add(msg.id);
    if (msg.id === card.question) question = msg;
    if (msg.id === card.out) reply = msg;
  }
  if (!question || !reply || !id(question.author_id) || question.author_id === '0' ||
      question.author_id === proof.seller || question.direction !== 'in' ||
      !id(question.type) || ['system', 'deleted'].includes(question.type) ||
      reply.direction !== 'out' || reply.author_id !== proof.seller ||
      reply.type !== 'text' || reply.content?.text !== card.text ||
      reply.created <= question.created) return false;
  // Never assume a later or simultaneous inbound was covered by this answer.
  return proof.history.every(m => m.id === question.id || m.id === reply.id ||
    m.created < question.created ||
    (m.direction === 'out' && m.author_id === proof.seller && m.type === 'text'));
}

// reserve atomically checks the full immutable binding and latest revision, locks
// cleanup and retires this Telegram id. Future questions must get a different id.
// finish persists an idempotent result and releases the lease. A failed write
// leaves the lease recoverable. Retry cleanup only, with a new read of history.
export async function cleanup(card, proof, io) {
  if (!canRemove(card, proof)) return 'held';
  const locked = await io.reserve(card, proof);
  if (!canRemove(locked, proof)) return 'held';
  let result;
  try { result = await io.remove(locked.tgChat, locked.tgMessage); }
  catch { result = null; }
  let state = 'retry';
  if (result?.ok === true && result.result === true) state = 'deleted';
  else if (result?.ok === false && result.error_code === 400 &&
    result.description === 'Bad Request: message to delete not found') state = 'absent';
  else if (result?.ok === false && result.error_code >= 400 && result.error_code < 500 &&
    ![408, 429].includes(result.error_code)) state = 'blocked';
  await io.finish(locked, state, state === 'retry' && positive(result?.parameters?.retry_after)
    ? result.parameters.retry_after : undefined);
  return state;
}

// For all send buttons, including edited replies. The unique database key must
// cover (seller, chat, question) across cards, revisions, buttons and workers.
// claimOnce checks owner, fresh question and revision and creates a durable
// pending entry *before* POST. Never release this entry on a timeout.
export async function submitOnce(intent, io) {
  if (!intent || ![intent.seller, intent.chat, intent.question, intent.attempt, intent.owner].every(id) ||
      intent.seller === '0' || intent.tgChat !== intent.owner || !/^[1-9]\d*$/.test(intent.owner) ||
      !positive(intent.tgMessage) || !positive(intent.rev) ||
      typeof intent.text !== 'string' || !intent.text.trim()) return 'held';
  const request = Object.freeze({ ...intent });
  if (await io.claimOnce(request) !== true) return 'held';
  let ack;
  try { ack = await io.postApproved(request); }
  catch { return 'uncertain'; } // Durable pending state doubles as a reconciliation queue.
  if (!id(ack?.id) || ack.id === request.question) return 'uncertain';
  await io.rememberAck(request, ack.id);
  return 'verify'; // The receipt alone is not delivery confirmation.
}
