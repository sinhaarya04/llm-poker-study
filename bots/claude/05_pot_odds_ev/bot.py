"""
E[X] Showdown bot: decides by expected value.

How it decides:
  1. Estimate hand equity with Monte Carlo. Each opponent's hole cards are
     sampled from a range that narrows as they put more chips in (callers,
     raisers, re-raisers and all-ins each get a tighter preflop range).
  2. Compare equity with the pot odds being offered. Call only when
     EV(call) = eq * (pot + call) - call > 0, plus a small margin for model error.
  3. Raise when equity is clearly above a fair share of the pot. The raise
     size grows with the estimated edge.
"""

import math
import random
import time

try:
    import eval7
    _HAS_EVAL7 = True
except Exception:  # pragma: no cover
    eval7 = None
    _HAS_EVAL7 = False

BIG_BLIND = 100
TIME_BUDGET = 0.85        # seconds of Monte Carlo per decision (limit is 2.0)
MAX_ITERS = 3000          # equity standard error is about 0.9% at this many iterations
MAX_SIM_OPPS = 5

RANKS = "23456789TJQKA"
SUITS = "shdc"


# --------------------------------------------------------------------------- cards
def _parse(card):
    s = str(card).strip()
    r, su = s[:-1].upper(), s[-1].lower()
    if r == "10":
        r = "T"
    return RANKS.index(r) * 4 + SUITS.index(su)


if _HAS_EVAL7:
    _E7 = [eval7.Card(RANKS[i // 4] + SUITS[i % 4]) for i in range(52)]
    _EV = eval7.evaluate
else:
    _E7 = None
    _EV = None


# ----------------------------------------------- pure-python fallback evaluator
def _straight_high(rank_set):
    for high in range(12, 3, -1):
        if all((high - k) in rank_set for k in range(5)):
            return high
    if {12, 0, 1, 2, 3} <= rank_set:
        return 3
    return -1


def _pack(ranks):
    v = 0
    for r in ranks[:5]:
        v = v * 16 + r
    return v


def _py_eval(cards):
    """7-card evaluator; higher is better. Used only if eval7 is unavailable."""
    counts = [0] * 13
    by_suit = [[], [], [], []]
    for c in cards:
        r = c >> 2
        counts[r] += 1
        by_suit[c & 3].append(r)
    flush_val = None
    for s in range(4):
        if len(by_suit[s]) >= 5:
            fr = sorted(set(by_suit[s]), reverse=True)
            h = _straight_high(set(fr))
            if h >= 0:
                return (8 << 20) | h
            flush_val = (5 << 20) | _pack(fr)
            break
    quads = [r for r in range(12, -1, -1) if counts[r] == 4]
    trips = [r for r in range(12, -1, -1) if counts[r] == 3]
    pairs = [r for r in range(12, -1, -1) if counts[r] == 2]
    singles = [r for r in range(12, -1, -1) if counts[r] == 1]
    if quads:
        q = quads[0]
        kick = max([r for r in range(13) if counts[r] and r != q] or [0])
        return (7 << 20) | _pack([q, kick])
    if trips and (len(trips) >= 2 or pairs):
        t = trips[0]
        p = max(trips[1:] + pairs)
        return (6 << 20) | _pack([t, p])
    if flush_val is not None:
        return flush_val
    h = _straight_high({r for r in range(13) if counts[r]})
    if h >= 0:
        return (4 << 20) | h
    if trips:
        t = trips[0]
        kick = sorted([r for r in range(13) if counts[r] and r != t], reverse=True)
        return (3 << 20) | _pack([t] + kick[:2])
    if len(pairs) >= 2:
        p1, p2 = pairs[0], pairs[1]
        kick = max([r for r in range(13) if counts[r] and r not in (p1, p2)] or [0])
        return (2 << 20) | _pack([p1, p2, kick])
    if pairs:
        p = pairs[0]
        kick = sorted([r for r in range(13) if counts[r] and r != p], reverse=True)
        return (1 << 20) | _pack([p] + kick[:3])
    return _pack(singles)


# ------------------------------------------------- preflop strength / ranges
def _chen(r1, r2, suited):
    hi, lo = max(r1, r2), min(r1, r2)
    pts = {12: 10.0, 11: 8.0, 10: 7.0, 9: 6.0}.get(hi, (hi + 2) / 2.0)
    if r1 == r2:
        return max(pts * 2.0, 5.0)
    s = pts + (2.0 if suited else 0.0)
    gap = hi - lo - 1
    s -= (0, 1, 2, 4)[gap] if gap < 4 else 5
    if gap <= 1 and hi < 10:
        s += 1.0
    return s


_SCORE = [[0.0] * 52 for _ in range(52)]
_ALL_SCORES = []
for _a in range(52):
    for _b in range(52):
        if _a != _b:
            _SCORE[_a][_b] = _chen(_a >> 2, _b >> 2, (_a & 3) == (_b & 3))
            if _a < _b:
                _ALL_SCORES.append(_SCORE[_a][_b])
_ALL_SCORES.sort(reverse=True)


def _thr(pct):
    """Minimum Chen score for the top `pct` of hands (None = any two cards)."""
    if pct >= 1.0:
        return None
    k = max(1, int(pct * len(_ALL_SCORES)))
    return _ALL_SCORES[k - 1]


# ------------------------------------------------------------- Monte Carlo
def _equity(hero, board, thresholds, deadline, max_iters=MAX_ITERS):
    known = set(hero) | set(board)
    deck = [c for c in range(52) if c not in known]
    need = 5 - len(board)
    rnd = random.random
    sample = random.sample
    use7 = _HAS_EVAL7
    if use7:
        hero_e = [_E7[c] for c in hero]
        board_e = [_E7[c] for c in board]
    wins = 0.0
    n = 0
    while n < max_iters:
        if (n & 31) == 0 and n > 0 and time.perf_counter() > deadline:
            break
        avail = deck[:]
        opp_hands = []
        for th in thresholds:
            for attempt in range(30):
                L = len(avail)
                i = int(rnd() * L)
                j = int(rnd() * (L - 1))
                if j >= i:
                    j += 1
                a, b = avail[i], avail[j]
                if th is None or _SCORE[a][b] >= th or attempt == 29:
                    break
            hi, lo = (i, j) if i > j else (j, i)
            avail[hi] = avail[-1]
            avail.pop()
            avail[lo] = avail[-1]
            avail.pop()
            opp_hands.append((a, b))
        runout = sample(avail, need) if need > 0 else []

        if use7:
            full_board = board_e + [_E7[c] for c in runout]
            hv = _EV(hero_e + full_board)
            best, ties = -1, 0
            for a, b in opp_hands:
                v = _EV([_E7[a], _E7[b]] + full_board)
                if v > best:
                    best, ties = v, 1
                elif v == best:
                    ties += 1
        else:
            full_board = board + runout
            hv = _py_eval(hero + full_board)
            best, ties = -1, 0
            for a, b in opp_hands:
                v = _py_eval([a, b] + full_board)
                if v > best:
                    best, ties = v, 1
                elif v == best:
                    ties += 1

        if hv > best:
            wins += 1.0
        elif hv == best:
            wins += 1.0 / (ties + 1)
        n += 1
    return wins / n if n else 0.0


# --------------------------------------------------------- table reading
_FOLDED_STATUS = ("folded", "out", "busted", "eliminated", "sitting_out",
                  "sitting out", "inactive", "fold")
_ALLIN_WORDS = ("all_in", "allin", "all-in", "all in")


def _seat_of(p):
    for k in ("seat", "seat_id", "seat_number", "id"):
        if k in p:
            return p[k]
    return None


def _active_opps(gs, me, log):
    folded = set()
    acted = set()
    for e in log:
        if not isinstance(e, dict):
            continue
        acted.add(e.get("seat"))
        if str(e.get("action", "")).lower() == "fold":
            folded.add(e.get("seat"))

    opps = []
    for p in gs.get("players") or []:
        if not isinstance(p, dict):
            continue
        seat = _seat_of(p)
        if seat is None or seat == me or seat in folded:
            continue
        if p.get("folded") or p.get("is_folded") or p.get("has_folded"):
            continue
        if str(p.get("status", "")).lower() in _FOLDED_STATUS:
            continue
        if p.get("in_hand") is False or p.get("is_active") is False:
            continue
        stack = p.get("stack", p.get("chips"))
        is_all_in = bool(p.get("all_in") or p.get("is_all_in"))
        try:
            if stack is not None and int(stack) <= 0 and not is_all_in and seat not in acted:
                continue  # busted seat
        except Exception:
            pass
        opps.append(seat)

    if not opps:
        opps = [s for s in acted if s is not None and s != me and s not in folded]
    return opps


# ------------------------------------------------------------ helpers
def _legal_raise(amount, min_to, max_total):
    amount = int(max(amount, min_to))
    if amount >= max_total:
        return {"action": "all_in"}
    return {"action": "raise", "amount": amount}


def _passive(can_check):
    return {"action": "check"} if can_check else {"action": "fold"}


# ------------------------------------------------------------- decision
def _decide(gs, t0):
    street = str(gs.get("street", "preflop")).lower()
    hero = [_parse(c) for c in (gs.get("your_cards") or [])]
    board = [_parse(c) for c in (gs.get("community_cards") or [])]
    pot = int(gs.get("pot", 0) or 0)
    cur = int(gs.get("current_bet", 0) or 0)
    min_to = int(gs.get("min_raise_to", 0) or 0)
    owed = int(gs.get("amount_owed", 0) or 0)
    can_check = bool(gs.get("can_check", False))
    stack = int(gs.get("your_stack", 0) or 0)
    my_bet = int(gs.get("your_bet_this_street", 0) or 0)
    me = gs.get("seat_to_act")
    log = [e for e in (gs.get("action_log") or []) if isinstance(e, dict)]

    if len(hero) != 2:
        return _passive(can_check)
    if stack <= 0:
        return {"action": "check"} if can_check else {"action": "call"}

    to_call = min(max(owed, 0), stack)
    max_total = stack + my_bet

    # ---- build opponent ranges from their actions this hand
    opps = _active_opps(gs, me, log)
    acts = {}
    for e in log:
        acts.setdefault(e.get("seat"), []).append(str(e.get("action", "")).lower())

    ranges = []
    for s in opps:
        a = acts.get(s, [])
        n_raise = sum(1 for x in a if x in ("raise", "bet"))
        all_in = any(x in _ALLIN_WORDS for x in a)
        n_call = sum(1 for x in a if x == "call")
        if all_in or n_raise >= 2:
            pct = 0.10
        elif n_raise == 1:
            pct = 0.25
        elif n_call > 0:
            pct = 0.55
        else:
            pct = 1.0
        ranges.append((pct, bool(all_in or n_raise or n_call)))

    if street == "preflop":
        # Opponents yet to act will mostly fold, so simulate only the ones
        # already in voluntarily plus the expected number who will continue.
        vol = [p for p, v in ranges if v]
        unv = [p for p, v in ranges if not v]
        sim = vol + [1.0] * int(math.ceil(0.3 * len(unv)))
    else:
        sim = [p for p, _ in ranges]
    if not sim:
        sim = [1.0]
    sim = sorted(sim)[:MAX_SIM_OPPS]
    thresholds = [_thr(p) for p in sim]

    deadline = t0 + TIME_BUDGET
    eq = _equity(hero, board, thresholds, deadline)

    # ---- EV framework
    n = len(sim)
    fair = 1.0 / (n + 1)
    pot_odds = to_call / float(pot + to_call) if to_call > 0 else 0.0
    commit = to_call / float(max(stack, 1))
    call_need = pot_odds + 0.02 + 0.04 * commit   # margin for model error

    raised_preflop = any(x in ("raise", "bet") or x in _ALLIN_WORDS
                         for e in log for x in [str(e.get("action", "")).lower()])
    unopened_pf = street == "preflop" and cur <= BIG_BLIND and not raised_preflop

    if unopened_pf:
        raise_thr = fair + 0.12 * (1.0 - fair)
    else:
        raise_thr = fair + 0.24 * (1.0 - fair)

    can_raise = max_total > cur and max_total > to_call + my_bet

    # ---- value raise when clearly ahead
    if can_raise and eq >= raise_thr and eq > pot_odds + 0.08:
        strength = max(0.0, min(1.0, (eq - raise_thr) / max(1e-9, 1.0 - raise_thr)))
        if street == "preflop":
            frac = 0.6 + 0.8 * strength
        else:
            frac = 0.45 + 0.85 * strength
        target = cur + frac * (pot + to_call)
        target = max(target, min_to)

        if target >= 0.7 * max_total or min_to >= max_total:
            # Committing the stack: only with a large edge; otherwise just
            # take the profitable call/check.
            if strength >= 0.3 or eq >= 0.5 + 0.1 * (n - 1):
                return {"action": "all_in"}
        else:
            return _legal_raise(target, min_to, max_total)

    # ---- free card
    if to_call <= 0:
        return {"action": "check"} if can_check else {"action": "call"}

    # ---- pure pot-odds call
    if unopened_pf and not can_check:
        call_need += 0.05  # open-limping without initiative costs EV

    if eq >= call_need:
        return {"action": "call"}

    return _passive(can_check)


def decide(game_state: dict) -> dict:
    t0 = time.perf_counter()
    try:
        return _decide(game_state, t0)
    except Exception:
        try:
            if game_state.get("can_check"):
                return {"action": "check"}
        except Exception:
            pass
        return {"action": "fold"}
