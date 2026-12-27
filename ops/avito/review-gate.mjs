// The adapter must supply trusted platform records, not user-provided chat text.
// No messenger fallback. A buyer review is distinct from a reply to a review.
const valid = s => typeof s === 'string' && s.length > 0 && s.trim() === s;
const parties = (i, v) => i.seller === v?.seller && i.buyer === v?.buyer;
const matches = (i, v) => parties(i, v) && i.order === v.order;
function current(i, api) {
  const now = api.now();
  return Number.isSafeInteger(now) && now > 0 && Number.isSafeInteger(i.expires) &&
    now < i.expires;
}

// The seller authorizes a positive review on an authentic live invitation.
// Order details can veto a conflicting invitation; missing details do not.
const excluded = value => value?.returned === true || value?.disputed === true ||
  value?.cancelled === true || value?.canceled === true ||
  ['returned', 'disputed', 'cancelled', 'canceled', 'refunded'].includes(value?.status);

async function conflicts(i, api) {
  if (excluded(i)) return true;
  if (typeof api.order !== 'function') return false;
  let order;
  try { order = await api.order(i); }
  catch { return false; }
  if (order == null) return false;
  return excluded(order) || (order.id != null && order.id !== i.order) ||
    (order.seller != null && order.seller !== i.seller) ||
    (order.buyer != null && order.buyer !== i.buyer);
}

// Called only by the seller's authenticated adapter. One durable unique claim per
// seller/order across workers and invitation IDs, retained even on ambiguous POST.
// Persist the request, receipt and job state inside the adapter. A pending job
// is reconciled with confirmReview by a read only, never by another submission.
export async function processReview(input, api) {
  if (input?.source !== 'system' || input.type !== 'buyer_review' ||
      ![input.id, input.seller, input.buyer, input.order].every(valid) ||
      input.seller === input.buyer || typeof api?.now !== 'function') return 'held';
  const i = Object.freeze({ ...input });
  let operation;
  try {
    if (!current(i, api) || excluded(i) || i.revoked === true) return 'held';
    if (i.reviewed === true) return 'existing';
    const text = api.authorizedText;
    if (!valid(text) || typeof api.publishBuyerReview !== 'function' ||
        typeof api.lookup !== 'function' || typeof api.claimOnce !== 'function') return 'manual';
    if (await conflicts(i, api)) return 'held';
    const prior = await api.lookup(i);
    if (!matches(i, prior) || excluded(prior) || prior.revoked === true) return 'held';
    if (['submitted', 'published', 'existing'].includes(prior.state)) return 'existing';
    if (prior.state !== 'absent' || !current(i, api)) return 'held';
    operation = Object.freeze({ seller: i.seller, order: i.order, buyer: i.buyer,
      invitation: i.id, rating: 5, text });
    const key = JSON.stringify(['buyer-review', i.seller, i.order]);
    if (await api.claimOnce(key) !== true) return 'pending';
    // Recheck newly reported exceptions and deadline after claiming the target.
    if (await conflicts(i, api) || !current(i, api)) return 'held';
  } catch { return 'held'; }
  try {
    const receipt = await api.publishBuyerReview(operation);
    return await confirmReview(i, operation, receipt, api);
  } catch { return 'pending'; }
}

export async function confirmReview(i, operation, receipt, api) {
  if (!valid(receipt?.id) || !matches(i, operation) ||
      operation.invitation !== i.id || operation.rating !== 5 ||
      !valid(operation.text)) return 'pending';
  try {
    const fact = await api.lookup(i);
    if (!matches(i, fact) || fact.id !== receipt.id || fact.rating !== 5 ||
        fact.text !== operation.text) return 'pending';
    if (fact.state === 'published') return 'published';
    if (fact.state === 'submitted') return 'submitted';
  } catch { /* Leave the job pending for a read-only reconciliation. */ }
  return 'pending';
}
