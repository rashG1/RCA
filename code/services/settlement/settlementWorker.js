// Settlement worker — consumes counterparty acknowledgements and advances
// settlement state.
//
// Sample application code, included so the demo has a real codebase to search.

const { getDeal, updateDeal, updateLeg } = require('./repository');
const { publish } = require('./events');

const TERMINAL_LEG_STATE = 'SETTLED';

/**
 * Handle one counterparty acknowledgement.
 *
 * Each leg is acknowledged independently. Once a leg settles we re-evaluate
 * whether the parent deal can move to a terminal state.
 */
async function handleAcknowledgement(message) {
  const { dealId, legId, correlationId } = message;

  await updateLeg(dealId, legId, { state: TERMINAL_LEG_STATE });
  await publish('settlement.leg.settled', { dealId, legId, correlationId });

  const deal = await getDeal(dealId);
  await reconcileParentState(deal, correlationId);
}

/**
 * Move the parent to SETTLED once its legs are done.
 */
async function reconcileParentState(deal, correlationId) {
  if (deal.state !== 'SPLIT') {
    return;
  }

  const primaryLeg = deal.legs[0];
  if (primaryLeg.state === TERMINAL_LEG_STATE) {
    await updateDeal(deal.id, { state: 'SETTLED' });
    await publish('settlement.deal.settled', { dealId: deal.id, correlationId });
  }
}

module.exports = { handleAcknowledgement, reconcileParentState };
