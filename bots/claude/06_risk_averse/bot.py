"""
E[X] Showdown bot: low-variance, capital-preservation strategy.

Strategy summary
  * Preflop: tight, position-aware hand tiers. Raise first in or fold. Never
    open-limp. Cheap set-mining is allowed. Only AA/KK go to war against
    4-bets.
  * Postflop: Monte Carlo equity (eval7 when available, pure-Python fallback)
    plus a made-hand classifier. Bet for value only with strong or monster
    hands. Check and call medium hands for pot control. Fold marginal hands to
    pressure.
  * Risk cap: hands that are not premium/monster may not have more than about
    15% of the starting stack committed in total.
"""

import random
import time
from collections import Counter

try:
    import eval7  # type: ignore
    _HAS_EVAL7 = True
except Exception:  # pragma: no cover
    eval7 = None
    _HAS_EVAL7 = False

RANKS = "23456789TJQKA"
RV = {r: i + 2 for i, r in enumerate(RANKS)}
SUITS = "shdc"
FULL_DECK = [r + s for r in RANKS for s in SUITS]
BB = 100

RISK_CAP = 0.15          # max fraction of hand-start stack for non-premium hands
PREMIUM_CAP = 0.35       # cap for premium preflop hands that remain strong
RAISE_ACTS = {"raise", "bet", "all_in", "allin", "all-in"}

_STATE = {}

TIER1 = {"AA", "KK", "QQ", "AKs", "AKo"}
TIER2 = {"JJ", "TT", "AQs", "AQo", "AJs", "KQs"}
TIER3 = {"99", "88", "77", "ATs", "KJs", "QJs", "JTs", "AJo", "KQo", "KTs"}
TIER4 = {"66", "55", "44", "33", "22", "A9s", "A8s", "A7s", "A6s", "A5s",
         "A4s", "A3s", "A2s", "QTs", "T9s", "98s", "ATo", "KJo", "QJo"}


# --------------------------------------------------------------------------
# Card utilities
# --------------------------------------------------------------------------
def _norm(card):
    c = str(card).strip()
    if c.startswith("10"):
        c = "T" + c[2:]
    return c[0].upper() + c[1].lower()


def _parse(card):
    return (RV[card[0]], card[1])


def _straight_high(rset):
    if 14 in rset:
        rset = rset | {1}
    for h in range(14, 4, -1):
        if all((h - i) in rset for i in range(5)):
            return h
    return 0


def evaluate(cards):
    """Evaluate 1..7 parsed cards; returns comparable tuple (higher = better)."""
    ranks = [r for r, _ in cards]
    suit_count = Counter(s for _, s in cards)
    flush_suit = None
    for s, c in suit_count.items():
        if c >= 5:
            flush_suit = s
    fr = []
    if flush_suit:
        fr = sorted((r for r, s in cards if s == flush_suit), reverse=True)
        sh = _straight_high(set(fr))
        if sh:
            return (8, sh)
    cnt = Counter(ranks)
    quads = [r for r, c in cnt.items() if c == 4]
    trips = sorted([r for r, c in cnt.items() if c == 3], reverse=True)
    pairs = sorted([r for r, c in cnt.items() if c == 2], reverse=True)
    if quads:
        q = max(quads)
        kick = max([r for r in ranks if r != q], default=0)
        return (7, q, kick)
    if trips and (len(trips) >= 2 or pairs):
        t = trips[0]
        p = max(([trips[1]] if len(trips) > 1 else []) + pairs)
        return (6, t, p)
    if flush_suit:
        return (5,) + tuple(fr[:5])
    sh = _straight_high(set(ranks))
    if sh:
        return (4, sh)
    uniq = sorted(set(ranks), reverse=True)
    if trips:
        t = trips[0]
        return (3, t) + tuple([r for r in uniq if r != t][:2])
    if len(pairs) >= 2:
        p1, p2 = pairs[0], pairs[1]
        return (2, p1, p2) + tuple([r for r in uniq if r not in (p1, p2)][:1])
    if pairs:
        p = pairs[0]
        return (1, p) + tuple([r for r in uniq if r != p][:3])
    return (0,) + tuple(uniq[:5])


def mc_equity(hole, board, n_opp, time_budget=0.7, max_iter=4000):
    """Monte Carlo equity versus n_opp random hands."""
    known = set(hole + board)
    deck = [c for c in FULL_DECK if c not in known]
    need_board = 5 - len(board)
    n_opp = max(1, min(n_opp, (len(deck) - need_board) // 2))
    need = need_board + 2 * n_opp
    t0 = time.time()

    if _HAS_EVAL7:
        try:
            cmap = {c: eval7.Card(c) for c in deck + hole + board}
            hc = [cmap[c] for c in hole]
            bc = [cmap[c] for c in board]
            dk = [cmap[c] for c in deck]
            ev = eval7.evaluate
            total = 0.0
            it = 0
            while it < max_iter:
                samp = random.sample(dk, need)
                fb = bc + samp[:need_board]
                my = ev(hc + fb)
                idx = need_board
                lost = False
                ties = 0
                for _ in range(n_opp):
                    o = ev(samp[idx:idx + 2] + fb)
                    idx += 2
                    if o > my:
                        lost = True
                        break
                    if o == my:
                        ties += 1
                if not lost:
                    total += 1.0 / (ties + 1)
                it += 1
                if it % 100 == 0 and time.time() - t0 > time_budget:
                    break
            if it > 0:
                return total / it
        except Exception:
            pass

    hp = [_parse(c) for c in hole]
    bp = [_parse(c) for c in board]
    dp = [_parse(c) for c in deck]
    total = 0.0
    it = 0
    while it < max_iter:
        samp = random.sample(dp, need)
        fb = bp + samp[:need_board]
        my = evaluate(hp + fb)
        idx = need_board
        lost = False
        ties = 0
        for _ in range(n_opp):
            o = evaluate(samp[idx:idx + 2] + fb)
            idx += 2
            if o > my:
                lost = True
                break
            if o == my:
                ties += 1
        if not lost:
            total += 1.0 / (ties + 1)
        it += 1
        if it % 25 == 0 and time.time() - t0 > time_budget:
            break
    return total / it if it else 0.0


# --------------------------------------------------------------------------
# Game-state helpers
# --------------------------------------------------------------------------
def _act(a):
    return str(a.get("action", "")).lower() if isinstance(a, dict) else ""


def _is_blind_post(a):
    s = _act(a)
    return ("blind" in s) or ("post" in s) or ("ante" in s)


def _num(x, default=0):
    try:
        return int(x)
    except Exception:
        return default


def _count_opponents(gs):
    me = gs.get("seat_to_act")
    log = gs.get("action_log") or []
    folded = {a.get("seat") for a in log if isinstance(a, dict) and _act(a) == "fold"}
    seats_in_log = {a.get("seat") for a in log if isinstance(a, dict)}
    players = gs.get("players") or []
    cnt = 0
    bad_status = {"folded", "fold", "out", "busted", "bust", "sitting_out",
                  "eliminated", "inactive", "sat_out"}
    for idx, p in enumerate(players):
        if not isinstance(p, dict):
            continue
        seat = p.get("seat", p.get("seat_id", idx))
        if seat == me or seat in folded:
            continue
        if any(p.get(k) is True for k in ("folded", "is_folded", "has_folded",
                                           "busted", "is_busted", "sitting_out")):
            continue
        if any(p.get(k) is False for k in ("in_hand", "active", "is_active")):
            continue
        status = str(p.get("status", "") or p.get("state", "")).lower()
        if status in bad_status:
            continue
        stack = p.get("stack", p.get("chips"))
        if isinstance(stack, (int, float)) and stack <= 0 and seat not in seats_in_log:
            continue
        cnt += 1
    if not players:
        cnt = len(seats_in_log - folded - {me})
    return max(1, min(5, cnt))


def _num_players(gs):
    players = gs.get("players") or []
    if not players:
        return 6
    log = gs.get("action_log") or []
    seats_in_log = {a.get("seat") for a in log if isinstance(a, dict)}
    n = 0
    for idx, p in enumerate(players):
        if not isinstance(p, dict):
            n += 1
            continue
        seat = p.get("seat", p.get("seat_id", idx))
        stack = p.get("stack", p.get("chips"))
        if isinstance(stack, (int, float)) and stack <= 0 and seat not in seats_in_log \
                and seat != gs.get("seat_to_act"):
            continue
        n += 1
    return max(2, min(6, n))


def _hand_key(hole):
    a, b = _parse(hole[0]), _parse(hole[1])
    if a[0] < b[0]:
        a, b = b, a
    ra, rb = RANKS[a[0] - 2], RANKS[b[0] - 2]
    if a[0] == b[0]:
        return ra + rb
    return ra + rb + ("s" if a[1] == b[1] else "o")


def _tier(key):
    if key in TIER1:
        return 1
    if key in TIER2:
        return 2
    if key in TIER3:
        return 3
    if key in TIER4:
        return 4
    return 5


# --------------------------------------------------------------------------
# Action builders (always legal)
# --------------------------------------------------------------------------
def _check_or_fold(gs):
    return {"action": "check"} if gs.get("can_check") else {"action": "fold"}


def _call(gs):
    owed = _num(gs.get("amount_owed"))
    if owed <= 0:
        return _check_or_fold(gs)
    if owed >= _num(gs.get("your_stack")):
        return {"action": "all_in"}
    return {"action": "call"}


def _raise(gs, total, allow_all_in=False):
    stack = _num(gs.get("your_stack"))
    ybts = _num(gs.get("your_bet_this_street"))
    max_total = stack + ybts
    min_to = _num(gs.get("min_raise_to"))
    total = int(max(total, min_to))
    if stack <= 0:
        return _check_or_fold(gs)
    if total >= max_total or min_to > max_total:
        if allow_all_in:
            return {"action": "all_in"}
        return _call(gs) if _num(gs.get("amount_owed")) > 0 else _check_or_fold(gs)
    return {"action": "raise", "amount": total}


# --------------------------------------------------------------------------
# Preflop
# --------------------------------------------------------------------------
def _preflop(gs, hole, st):
    key = _hand_key(hole)
    tier = _tier(key)
    st["premium"] = tier == 1
    me = gs.get("seat_to_act")
    stack = _num(gs.get("your_stack"))
    ybts = _num(gs.get("your_bet_this_street"))
    owed = _num(gs.get("amount_owed"))
    cb = _num(gs.get("current_bet"))
    can_check = bool(gs.get("can_check"))
    start = st["start"]
    eff = stack + ybts
    is_pair = key[0] == key[1]

    log = gs.get("action_log") or []
    vol = [a for a in log if isinstance(a, dict) and not _is_blind_post(a)]
    raises = sum(1 for a in vol if _act(a) in RAISE_ACTS)
    if cb > BB:
        raises = max(raises, 1)
    limpers = 0
    if raises == 0:
        limpers = sum(1 for a in vol if _act(a) == "call" and a.get("seat") != me)
    acted = {a.get("seat") for a in vol} - {me}

    fb = st.get("first_bet", 0)
    if fb >= BB:
        pos = "bb"
    elif fb > 0:
        pos = "sb"
    else:
        left = _num_players(gs) - 1 - len(acted)
        pos = "late" if left <= 3 else "early"

    # Short stack: simple push/fold.
    if eff <= 15 * BB:
        if tier == 1 or (tier == 2 and raises <= 1):
            return {"action": "all_in"}
        if tier == 3 and raises == 0 and pos in ("late", "sb"):
            return {"action": "all_in"}
        return _check_or_fold(gs)

    if raises == 0:
        if pos == "bb":
            if tier <= 2 and can_check:
                return _raise(gs, 4 * BB + BB * limpers)
            return _check_or_fold(gs) if can_check else _call(gs)
        open_to = 3 * BB + BB * limpers
        if tier <= 2:
            return _raise(gs, open_to)
        if tier == 3:
            return _raise(gs, open_to)
        if tier == 4 and pos == "late" and limpers == 0:
            return _raise(gs, open_to)
        return _check_or_fold(gs)

    if raises == 1:
        if tier == 1:
            mult = 3.5 if pos in ("sb", "bb") else 3.0
            target = cb * mult
            if target >= 0.4 * eff:
                return {"action": "all_in"}
            return _raise(gs, target, allow_all_in=True)
        if tier == 2:
            ok = owed <= 0.05 * start
            if pos == "sb" and key not in ("JJ", "TT", "AQs"):
                ok = False
            return _call(gs) if ok else _check_or_fold(gs)
        if is_pair and pos != "sb" and owed <= 0.03 * start and (stack - owed) >= 15 * owed:
            return _call(gs)
        if pos == "bb" and tier == 3 and owed <= 2.5 * BB:
            return _call(gs)
        return _check_or_fold(gs)

    if raises == 2:
        if key in ("AA", "KK"):
            target = cb * 2.3
            if target >= 0.4 * eff:
                return {"action": "all_in"}
            return _raise(gs, target, allow_all_in=True)
        if key in ("QQ", "AKs", "AKo"):
            return _call(gs) if owed <= 0.25 * eff else _check_or_fold(gs)
        if key == "JJ" and owed <= 0.08 * start:
            return _call(gs)
        return _check_or_fold(gs)

    # Four-bet or more.
    if key in ("AA", "KK"):
        return {"action": "all_in"}
    if key in ("QQ", "AKs") and owed <= 0.10 * eff:
        return _call(gs)
    return _check_or_fold(gs)


# --------------------------------------------------------------------------
# Postflop
# --------------------------------------------------------------------------
def _has_draw(hp, bp):
    allc = hp + bp
    sc = Counter(s for _, s in allc)
    for s, c in sc.items():
        if c == 4 and any(hs == s for _, hs in hp):
            return True
    rset = set(r for r, _ in allc)
    if 14 in rset:
        rset |= {1}
    hole_r = set(r for r, _ in hp) | ({1} if any(r == 14 for r, _ in hp) else set())
    for lo in range(1, 11):
        window = [lo + i for i in range(4)]
        if all(w in rset for w in window) and any(w in hole_r for w in window):
            if lo > 1 and lo + 3 < 14:
                return True
    return False


def _is_monster(hp, bp, eq):
    my = evaluate(hp + bp)
    bd = evaluate(bp)
    hr = [r for r, _ in hp]
    brs = [r for r, _ in bp]
    monster = False
    if my[0] >= 4 and my[0] > bd[0]:
        monster = True
        if my[0] == 5:
            sc = Counter(s for _, s in bp)
            fsuit, fcnt = sc.most_common(1)[0]
            mine = [r for r, s in hp if s == fsuit]
            if fcnt >= 4 and len(mine) == 1 and mine[0] < 12:
                monster = False
    elif my[0] == 3 and hr[0] == hr[1] and bd[0] < 3:
        monster = True
    elif my[0] == 2 and bd[0] == 0 and hr[0] != hr[1] and hr[0] in brs and hr[1] in brs:
        monster = True
    if monster and eq < 0.65:
        monster = False
    return monster, my, bd


def _postflop(gs, hole, board, st):
    stack = _num(gs.get("your_stack"))
    ybts = _num(gs.get("your_bet_this_street"))
    owed = _num(gs.get("amount_owed"))
    cb = _num(gs.get("current_bet"))
    pot = max(1, _num(gs.get("pot")))
    street = gs.get("street", "flop")
    start = st["start"]
    invested = max(0, start - stack)

    n_opp = _count_opponents(gs)
    hp = [_parse(c) for c in hole]
    bp = [_parse(c) for c in board]
    eq = mc_equity(hole, board, n_opp)
    monster, my, bd = _is_monster(hp, bp, eq)
    improves = my[0] > bd[0]

    if monster:
        level = 3
    elif eq >= 0.72 and improves:
        level = 2
    elif eq >= 0.50:
        level = 1
    else:
        level = 0

    def cap_ok(extra):
        total = invested + extra
        if level == 3:
            return True
        if st.get("premium") and level >= 2 and total <= PREMIUM_CAP * start:
            return True
        return total <= RISK_CAP * start

    # ---- No bet facing us ----
    if owed <= 0:
        if level == 3:
            size = pot * (0.75 if street == "river" else 0.66)
            return _raise(gs, ybts + size, allow_all_in=size >= stack * 0.8)
        if level == 2 and street != "river" and n_opp <= 2:
            size = pot * 0.5
            if cap_ok(size):
                return _raise(gs, ybts + size)
        return _check_or_fold(gs)

    # ---- Facing a bet ----
    pot_odds = owed / float(pot + owed)
    pressure = min(1.5, owed / float(max(1, pot - owed)))
    reraised = ybts > 0

    if level == 3:
        if not reraised:
            target = cb * 3
            if target >= 0.5 * (stack + ybts):
                return {"action": "all_in"} if eq >= 0.8 else _call(gs)
            return _raise(gs, target, allow_all_in=eq >= 0.8)
        if eq >= 0.88:
            return {"action": "all_in"}
        return _call(gs)

    eff = eq - (0.08 + 0.12 * pressure) - (0.05 if reraised else 0.0)
    if eff > pot_odds and cap_ok(owed):
        return _call(gs)
    if street != "river" and _has_draw(hp, bp) and owed <= 0.04 * start \
            and pot_odds <= 0.33 and cap_ok(owed):
        return _call(gs)
    return _check_or_fold(gs)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def decide(game_state):
    try:
        gs = game_state
        hole = [_norm(c) for c in (gs.get("your_cards") or [])]
        board = [_norm(c) for c in (gs.get("community_cards") or [])]
        if len(hole) != 2:
            return _check_or_fold(gs)

        hid = str(gs.get("hand_id", ""))
        st = _STATE.get(hid)
        if st is None:
            if len(_STATE) > 200:
                _STATE.clear()
            st = {
                "start": _num(gs.get("your_stack")) + _num(gs.get("your_bet_this_street")),
                "first_bet": _num(gs.get("your_bet_this_street"))
                if gs.get("street") == "preflop" else 0,
                "premium": False,
            }
            _STATE[hid] = st
        if st["start"] <= 0:
            st["start"] = 10000

        if _num(gs.get("your_stack")) <= 0:
            return _check_or_fold(gs)

        if gs.get("street") == "preflop" or len(board) < 3:
            return _preflop(gs, hole, st)
        return _postflop(gs, hole, board, st)
    except Exception:
        try:
            return {"action": "check"} if game_state.get("can_check") else {"action": "fold"}
        except Exception:
            return {"action": "fold"}
