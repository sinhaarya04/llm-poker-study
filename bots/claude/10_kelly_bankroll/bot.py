"""
E[X] Showdown bot: fractional-Kelly bankroll management for 6-max NLHE.

How it decides:
  1. Estimate the probability of winning the hand with Monte Carlo equity
     (eval7 if available, then treys, then a pure-python evaluator). Each
     opponent's hand is sampled from a range that narrows when they call
     or raise.
  2. For each candidate raise size, estimate the EV it adds over the passive
     line (check, or the better of call/fold). Turn that into a Kelly
     fraction f = edge / odds = dEV / W, where W is what we win when called.
  3. Allow a bet b only if b <= KELLY_MULT * f * stack (fractional Kelly).
     Don't bet when the edge is not positive, and don't put the whole stack
     in unless the edge is very large.
"""

import math
import random
import time

# --------------------------------------------------------------------------
# Parameters
# --------------------------------------------------------------------------
BIG_BLIND = 100
KELLY_MULT = 0.5          # half-Kelly for safety
ALLIN_F = 0.30            # Kelly fraction treated as a "very large" edge
ALLIN_P = 0.80            # equity treated as a "very large" edge
SMALL_CALL_FRAC = 0.02    # always allow +EV calls this small (share of stack)
NEAR_ALLIN_FRAC = 0.85    # bets this big (share of stack) become shoves
EQUITY_BUDGET = 0.60      # seconds of Monte Carlo per decision
MAX_ITERS = 20000
MAX_RANGE_TRIES = 8

RANKS = "23456789TJQKA"
SUITS = "shdc"
ALL_CARDS = [r + s for r in RANKS for s in SUITS]
IDX = {c: i for i, c in enumerate(ALL_CARDS)}
RV = [i // 4 + 2 for i in range(52)]
SV = [i % 4 for i in range(52)]

AGGRESSIVE = ("raise", "bet", "all_in", "allin", "all-in", "reraise")
PASSIVE = ("call",)

# --------------------------------------------------------------------------
# Hand evaluator backend
# --------------------------------------------------------------------------
_BACKEND = "py"
try:
    import eval7 as _eval7
    _E7 = [_eval7.Card(c) for c in ALL_CARDS]
    _BACKEND = "eval7"
except Exception:
    try:
        from treys import Card as _TCard, Evaluator as _TEvaluator
        _TC = [_TCard.new(c) for c in ALL_CARDS]
        _TEV = _TEvaluator()
        _BACKEND = "treys"
    except Exception:
        _BACKEND = "py"


def _straight_top(ranks):
    rs = set(ranks)
    if 14 in rs:
        rs.add(1)
    for top in range(14, 4, -1):
        if all((top - k) in rs for k in range(5)):
            return top
    return 0


def _py_eval(ids):
    ranks = [RV[i] for i in ids]
    suits = [SV[i] for i in ids]
    cnt = {}
    for r in ranks:
        cnt[r] = cnt.get(r, 0) + 1
    scnt = {}
    for s in suits:
        scnt[s] = scnt.get(s, 0) + 1
    flush_suit = None
    for s, c in scnt.items():
        if c >= 5:
            flush_suit = s
    fr = None
    if flush_suit is not None:
        fr = sorted([r for r, s in zip(ranks, suits) if s == flush_suit], reverse=True)
        sf = _straight_top(fr)
        if sf:
            return (8, sf)
    groups = sorted(cnt.items(), key=lambda x: (x[1], x[0]), reverse=True)
    if groups[0][1] == 4:
        q = groups[0][0]
        return (7, q, max(r for r in ranks if r != q))
    if groups[0][1] == 3:
        t = groups[0][0]
        others = [r for r, c in cnt.items() if r != t and c >= 2]
        if others:
            return (6, t, max(others))
    if fr is not None:
        return (5,) + tuple(fr[:5])
    st = _straight_top(ranks)
    if st:
        return (4, st)
    if groups[0][1] == 3:
        t = groups[0][0]
        ks = sorted([r for r in cnt if r != t], reverse=True)[:2]
        return (3, t) + tuple(ks)
    pairs = sorted([r for r, c in cnt.items() if c == 2], reverse=True)
    if len(pairs) >= 2:
        p1, p2 = pairs[0], pairs[1]
        k = max(r for r in cnt if r not in (p1, p2))
        return (2, p1, p2, k)
    if len(pairs) == 1:
        p = pairs[0]
        ks = sorted([r for r in cnt if r != p], reverse=True)[:3]
        return (1, p) + tuple(ks)
    return (0,) + tuple(sorted(cnt.keys(), reverse=True)[:5])


if _BACKEND == "eval7":
    def _score(ids):
        return _eval7.evaluate([_E7[i] for i in ids])
elif _BACKEND == "treys":
    def _score(ids):
        return -_TEV.evaluate([_TC[i] for i in ids[2:]], [_TC[i] for i in ids[:2]])
else:
    _score = _py_eval

# --------------------------------------------------------------------------
# Preflop strength (Chen formula) used to model opponent ranges
# --------------------------------------------------------------------------


def _chen(a, b):
    ra, rb = RV[a], RV[b]
    hi, lo = max(ra, rb), min(ra, rb)
    pts = {14: 10.0, 13: 8.0, 12: 7.0, 11: 6.0}.get(hi, hi / 2.0)
    if ra == rb:
        return max(5.0, pts * 2)
    s = pts
    if SV[a] == SV[b]:
        s += 2
    gap = hi - lo - 1
    s -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
    if gap <= 1 and hi < 12:
        s += 1
    return s


CHEN = [[_chen(a, b) if a != b else 0.0 for b in range(52)] for a in range(52)]
_SORTED_CHEN = sorted(
    (CHEN[a][b] for a in range(52) for b in range(a + 1, 52)), reverse=True
)


def _range_cut(width):
    """Lowest Chen score inside the top `width` fraction of hands."""
    if width >= 0.999:
        return -99.0
    k = max(1, int(width * len(_SORTED_CHEN))) - 1
    return _SORTED_CHEN[k]


# --------------------------------------------------------------------------
# Monte Carlo equity
# --------------------------------------------------------------------------


def _equity(hero, board, widths, budget=EQUITY_BUDGET):
    known = set(hero) | set(board)
    deck = [i for i in range(52) if i not in known]
    need_board = 5 - len(board)
    n = len(widths)
    cuts = [_range_cut(w) for w in widths]
    L = len(deck)
    if L < need_board + 2 * n:
        return 0.5
    t_end = time.time() + budget
    wins = 0.0
    it = 0
    while it < MAX_ITERS:
        if (it & 63) == 0 and it > 0 and time.time() > t_end:
            break
        random.shuffle(deck)
        pos = 0
        opps = []
        for k, cut in enumerate(cuts):
            reserve = need_board + 2 * (n - k - 1)
            tries = 0
            while True:
                a, b = deck[pos], deck[pos + 1]
                pos += 2
                if (CHEN[a][b] >= cut or tries >= MAX_RANGE_TRIES
                        or pos + 2 > L - reserve):
                    break
                tries += 1
            opps.append((a, b))
        brd = board + deck[pos:pos + need_board]
        hs = _score(hero + brd)
        best = True
        ties = 0
        for a, b in opps:
            s = _score([a, b] + brd)
            if s > hs:
                best = False
                break
            if s == hs:
                ties += 1
        if best:
            wins += 1.0 / (ties + 1)
        it += 1
    return wins / it if it else 0.5


# --------------------------------------------------------------------------
# Game-state parsing helpers
# --------------------------------------------------------------------------


def _norm_card(c):
    c = str(c).strip()
    if c[:2] == "10":
        c = "T" + c[2:]
    return c[0].upper() + c[1].lower()


def _to_ids(cards):
    out = []
    for c in cards or []:
        try:
            out.append(IDX[_norm_card(c)])
        except Exception:
            pass
    return out


def _player_folded(pl):
    try:
        if pl.get("folded") or pl.get("has_folded") or pl.get("is_folded"):
            return True
        for key in ("active", "is_active", "in_hand"):
            if key in pl and pl.get(key) is False:
                return True
        status = str(pl.get("status", "")).lower()
        if status in ("folded", "busted", "out", "sitting_out", "eliminated", "inactive"):
            return True
    except Exception:
        pass
    return False


def _opponents(gs):
    """Return a list of active opponents as dicts {seat, calls, aggr, acted}."""
    me = gs.get("seat_to_act")
    log = gs.get("action_log") or []
    stats = {}
    folded = set()
    for entry in log:
        try:
            seat = entry.get("seat")
            act = str(entry.get("action", "")).lower()
        except Exception:
            continue
        st = stats.setdefault(seat, {"calls": 0, "aggr": 0, "acted": False})
        if act == "fold":
            folded.add(seat)
        elif act in AGGRESSIVE:
            st["aggr"] += 1
            st["acted"] = True
        elif act in PASSIVE:
            st["calls"] += 1
            st["acted"] = True

    opps = []
    players = gs.get("players") or []
    for idx, pl in enumerate(players):
        if not isinstance(pl, dict):
            continue
        seat = pl.get("seat", pl.get("seat_id", pl.get("id", idx)))
        if seat == me or seat in folded or _player_folded(pl):
            continue
        st = stats.get(seat, {"calls": 0, "aggr": 0, "acted": False})
        opps.append({"seat": seat, **st})

    if not players:
        for seat, st in stats.items():
            if seat != me and seat not in folded:
                opps.append({"seat": seat, **st})
        n_unknown = max(0, 5 - len(folded) - len(opps))
        for k in range(n_unknown):
            opps.append({"seat": None, "calls": 0, "aggr": 0, "acted": False})
    return opps


def _width(opp):
    w = 1.0
    if opp["calls"] > 0:
        w = 0.55
    w *= 0.5 ** opp["aggr"]
    return max(0.05, w)


def _passive_action(gs):
    if gs.get("can_check"):
        return {"action": "check"}
    return {"action": "fold"}


# --------------------------------------------------------------------------
# Decision logic
# --------------------------------------------------------------------------


def _decide(gs):
    hero = _to_ids(gs.get("your_cards"))
    board = _to_ids(gs.get("community_cards"))
    if len(hero) != 2:
        return _passive_action(gs)

    street = str(gs.get("street", "preflop")).lower()
    pre = street == "preflop"
    stack = max(0, int(gs.get("your_stack", 0)))
    owed = max(0, int(gs.get("amount_owed", 0)))
    pot = max(1, int(gs.get("pot", 0)))
    cur = max(0, int(gs.get("current_bet", 0)))
    mine = max(0, int(gs.get("your_bet_this_street", 0)))
    mrt = int(gs.get("min_raise_to", cur + BIG_BLIND))
    can_check = bool(gs.get("can_check")) and owed == 0
    max_total = mine + stack

    if stack <= 0:
        return {"action": "check"} if can_check else {"action": "call"}

    # ---- Opponent model ----------------------------------------------------
    opps = _opponents(gs)
    n_active = max(1, len(opps))
    if pre:
        voluntary = [o for o in opps if o["acted"]]
        widths = [_width(o) for o in voluntary]
        if len(voluntary) < len(opps) and len(widths) < 2:
            widths.append(0.45 if not widths else 0.35)
        widths = widths[:4] or [0.5]
    else:
        widths = [_width(o) for o in opps][:5] or [1.0]

    p = _equity(hero, board, widths)

    # ---- Baseline: the best passive line ----------------------------------
    if owed == 0:
        base_ev = p * pot                      # check and realise equity
        call_ok = False
        ev_call = base_ev
    else:
        call_amt = min(owed, stack)
        ev_call = p * pot - (1 - p) * call_amt
        f_call = ev_call / pot
        committed = mine >= 0.5 * stack
        if call_amt >= stack:
            call_ok = ev_call > 0 and (
                f_call >= ALLIN_F or p >= ALLIN_P or (committed and f_call > 0.05))
        else:
            kelly_cap = KELLY_MULT * f_call * stack
            call_ok = ev_call > 0 and (
                call_amt <= kelly_cap
                or call_amt <= SMALL_CALL_FRAC * stack
                or (committed and ev_call > 0))
        base_ev = ev_call if call_ok else 0.0

    # ---- Raise candidates sized by fractional Kelly -----------------------
    best = None
    facing_raise = cur > (BIG_BLIND if pre else 0)
    n_eff = len(widths)
    value_threshold = max(0.35, 0.55 - 0.07 * (n_eff - 1))
    can_raise = max_total > cur and max_total > mine

    if can_raise:
        seen = set()
        for k in (0.33, 0.5, 0.75, 1.0, 1.25):
            rt = int(cur + k * (pot + owed))
            rt = max(rt, mrt)
            if rt - mine >= NEAR_ALLIN_FRAC * stack:
                rt = max_total
            rt = min(rt, max_total)
            if rt in seen or rt <= cur:
                continue
            seen.add(rt)
            b = rt - mine
            if b <= 0:
                continue
            is_allin = rt >= max_total
            W = pot + (rt - cur)                       # won if called
            pc = p - 0.03 * min(k, 2.0) - (0.05 if facing_raise else 0.0)
            if pc < value_threshold:
                continue                               # no edge when called

            if pre and not facing_raise:
                single = 0.45 + 0.10 * k
            else:
                single = 0.15 + 0.15 * k
            if facing_raise:
                single *= 0.6
            single = min(single, 0.6)
            pf = single ** min(n_active, 3)

            ev_called = pc * W - (1 - pc) * b
            if ev_called <= 0:
                continue
            ev = pf * pot + (1 - pf) * ev_called
            delta = ev - base_ev
            if delta <= 0:
                continue
            f = delta / W                               # Kelly: edge / odds

            if is_allin:
                feasible = f >= ALLIN_F or pc >= ALLIN_P
            else:
                feasible = b <= KELLY_MULT * f * stack
            if not feasible:
                continue
            if best is None or delta > best[0]:
                best = (delta, rt, is_allin)

    if best is not None:
        _, rt, is_allin = best
        if is_allin:
            return {"action": "all_in"}
        if rt >= mrt and rt > cur:
            return {"action": "raise", "amount": int(rt)}

    # ---- Passive line ------------------------------------------------------
    if owed == 0:
        if can_check:
            return {"action": "check"}
        return {"action": "call"}
    if call_ok:
        if owed >= stack:
            return {"action": "all_in"}
        return {"action": "call"}
    return {"action": "fold"}


def decide(game_state: dict) -> dict:
    try:
        action = _decide(game_state)
        if action.get("action") == "check" and not game_state.get("can_check"):
            return {"action": "fold"}
        return action
    except Exception:
        try:
            return _passive_action(game_state)
        except Exception:
            return {"action": "fold"}
