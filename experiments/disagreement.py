"""A pre-specified challenger. Only prior feedback can activate extra protection."""

from knowtrace.guard import bounded_prediction
from knowtrace.refine import blend
from knowtrace.switch import TOL

LATER_SHARE = 0.12
SKILL_MIX = 0.70
MIX = 0.55


def adjustment(base, linear, tree, ahead):
    """Reduce the available loss budget when the two estimates straddle v2."""
    if not ahead or (tree - base) * (linear - base) > 0:
        return 1.0
    signal = abs(blend(linear, tree) - base)
    distance = abs(tree - linear)
    return 0.10 + 0.90 * signal / (signal + 1.50 * distance + 1e-10)


def serve(offer, linear, tree, changes, room, ahead):
    if 0.1 < offer.history < 0.9:
        share = 0.30 if not changes else LATER_SHARE
        weight = SKILL_MIX if offer.attempts >= 3 else MIX
        room *= adjustment(offer.base, linear, tree, ahead)
        corrected = share * offer.raw + (1 - share) * blend(linear, tree)
    else:
        weight = 0.50
        corrected = offer.raw
    q, actual, limited = bounded_prediction(offer.base, corrected, weight, room)
    if abs(q - offer.base) <= TOL:
        return offer.base, 0.0, False, corrected
    return q, actual, limited, corrected
