"""
E[X] Showdown - balanced, approximately-GTO 6-max NLHE bot (blinds 50/100, 100bb).

How it plays:
  * Preflop: every hand is placed in a percentile by Chen score, weighted by combos.
    Open, 3-bet, 4-bet and call thresholds change with position and price.
    Hands near a threshold mix between actions with a linear frequency ramp.
    Bluff 3-bets and 4-bets come from suited blocker hands.
  * Postflop: Monte Carlo equity against opponent ranges narrowed by how
    aggressive they have been. Bet sizes come only from the board and street,
    never from hand strength (1/3, 2/3 or pot). Bluffs follow the bluff:value
    ratio s/(1+s) set by bet size. Earlier streets get more bluffs, and draws
    are the preferred bluffs. Facing a bet, it calls on pot odds and calls some
    hands just below the line with a probability (minimum defence frequency),
    so any-two-cards bluffing does not profit. Strong hands mix raising and
    calling, and slow-play some of the time.
"""
import random
import time

RANKS = "23456789TJQKA"
SUITS = "shdc"
RANKV = {r: i + 2 for i, r in enumerate(RANKS)}
DECK = [r + s for r in RANKS for s in SUITS]
PREV_STREET = {"flop": "preflop", "turn": "flop", "river": "turn"}
AGG_NAMES = ("raise", "bet", "all_in", "allin", "all-in", "reraise")
MEM = {}

# --------------------------------------------------------------------------
# Hand evaluators: eval7 -> treys -> pure python fallback (higher is better)
# --------------------------------------------------------------------------


def _straight_high(desc_unique):
    rs = list(desc_unique)
    if 14 in rs:
        rs.append(1)
    run = 1
    for i in range(1, len(rs)):
        if rs[i] == rs[i - 1] - 1:
            run += 1
            if run >= 5:
                return rs[i] + 4
        else:
            run = 1
    return 0


def _own_eval(cards):
    ranks = [RANKV[c[0]] for c in cards]
    suits = [c[1] for c in cards]
    cnt = {}
    for r in ranks:
        cnt[r] = cnt.get(r, 0) + 1
    scnt = {}
    for s in suits:
        scnt[s] = scnt.get(s, 0) + 1
    flush_suit = None
    for s, n in scnt.items():
        if n >= 5:
            flush_suit = s
    fr = None
    if flush_suit is not None:
        fr = sorted({r for r, s in zip(ranks, suits) if s == flush_suit}, reverse=True)
        sf = _straight_high(fr)
        if sf:
            return (8, sf)
    groups = sorted(cnt.items(), key=lambda x: (x[1], x[0]), reverse=True)
    if groups[0][1] == 4:
        q = groups[0][0]
        return (7, q, max(r for r in cnt if r != q))
    if groups[0][1] == 3 and len(groups) > 1 and groups[1][1] >= 2:
        return (6, groups[0][0], groups[1][0])
    if fr is not None:
        return (5,) + tuple(fr[:5])
    st = _straight_high(sorted(cnt.keys(), reverse=True))
    if st:
        return (4, st)
    if groups[0][1] == 3:
        t = groups[0][0]
        k = sorted([r for r in cnt if r != t], reverse=True)[:2]
        return (3, t) + tuple(k)
    if groups[0][1] == 2 and len(groups) > 1 and groups[1][1] == 2:
        p1, p2 = groups[0][0], groups[1][0]
        rest = [r for r in cnt if r not in (p1, p2)]
        return (2, p1, p2, max(rest) if rest else 0)
    if groups[0][1] == 2:
        pr = groups[0][0]
        k = sorted([r for r in cnt if r != pr], reverse=True)[:3]
        return (1, pr) + tuple(k)
    return (0,) + tuple(sorted(cnt.keys(), reverse=True)[:5])


_score = _own_eval
try:
    import eval7 as _e7

    _E7 = {c: _e7.Card(c) for c in DECK}
    _e7.evaluate([_E7[c] for c in ["As", "Kd", "7h", "2c", "9s", "Td", "3h"]])

    def _score(cards):
        return _e7.evaluate([_E7[c] for c in cards])
except Exception:
    try:
        import treys as _tr

        _TC = {c: _tr.Card.new(c) for c in DECK}
        _TEV = _tr.Evaluator()
        _TEV.evaluate([_TC[c] for c in ["7h", "2c", "9s", "Td", "3h"]], [_TC["As"], _TC["Kd"]])

        def _score(cards):
            return -_TEV.evaluate([_TC[c] for c in cards[2:]], [_TC[c] for c in cards[:2]])
    except Exception:
        _score = _own_eval

# --------------------------------------------------------------------------
# Preflop hand percentiles (Chen score, combo weighted)
# --------------------------------------------------------------------------


def _chen(hi, lo, suited):
    pts = {14: 10.0, 13: 8.0, 12: 7.0, 11: 6.0}.get(hi, hi / 2.0)
    if hi == lo:
        return max(5.0, pts * 2)
    s = pts + (2.0 if suited else 0.0)
    gap = hi - lo - 1
    s -= [0, 1, 2, 4][gap] if gap < 4 else 5
    if gap <= 1 and hi < 12:
        s += 1
    return s


def _build_pct():
    classes = []
    for hi in range(2, 15):
        for lo in range(2, hi + 1):
            if hi == lo:
                classes.append(((hi, lo, False), 6))
            else:
                classes.append(((hi, lo, True), 4))
                classes.append(((hi, lo, False), 12))
    classes.sort(key=lambda kc: -(_chen(*kc[0]) + 0.01 * kc[0][0] + 0.001 * kc[0][1]))
    out, cum = {}, 0
    for key, n in classes:
        cum += n
        out[key] = cum / 1326.0
    return out


CLASS_PCT = _build_pct()


def _class_key(c1, c2):
    r1, r2 = RANKV[c1[0]], RANKV[c2[0]]
    hi, lo = max(r1, r2), min(r1, r2)
    return (hi, lo, (c1[1] == c2[1]) and hi != lo)


COMBOS = []
for _i in range(len(DECK)):
    for _j in range(_i + 1, len(DECK)):
        COMBOS.append((DECK[_i], DECK[_j], CLASS_PCT[_class_key(DECK[_i], DECK[_j])]))

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _aname(e):
    return str(e.get("action", "")).lower()


def _is_vol(e):
    n = _aname(e)
    return bool(n) and "blind" not in n and "post" not in n and "ante" not in n


def _is_agg(e):
    return _is_vol(e) and _aname(e) in AGG_NAMES


def _seat_of(p):
    return p.get("seat", p.get("seat_id", p.get("id")))


def _out_of_hand(p, log_seats, folded):
    seat = _seat_of(p)
    if seat in folded:
        return True
    if p.get("folded") or p.get("is_folded") or p.get("has_folded"):
        return True
    if p.get("in_hand") is False:
        return True
    st = str(p.get("status", "")).lower()
    if st in ("folded", "out", "busted", "eliminated", "sitting_out", "inactive"):
        return True
    return _busted(p, log_seats)


def _busted(p, log_seats):
    st = str(p.get("status", "")).lower()
    if st in ("busted", "eliminated", "out", "sitting_out"):
        return True
    stack = p.get("stack", p.get("chips", p.get("stack_size")))
    if isinstance(stack, (int, float)) and stack <= 0:
        bet = p.get("bet_this_street", p.get("bet", p.get("current_bet", 0))) or 0
        if not bet and _seat_of(p) not in log_seats:
            return True
    return False


def _log(gs):
    return [e for e in (gs.get("action_log") or []) if isinstance(e, dict)]


def _active_opponents(gs):
    me = gs.get("seat_to_act")
    log = _log(gs)
    folded = {e.get("seat") for e in log if _aname(e) == "fold"}
    log_seats = {e.get("seat") for e in log}
    players = [p for p in (gs.get("players") or []) if isinstance(p, dict)]
    if not players:
        return max(1, min(5, 5 - len(folded - {me})))
    cnt = 0
    for p in players:
        if _seat_of(p) == me:
            continue
        if _out_of_hand(p, log_seats, folded):
            continue
        cnt += 1
    return max(1, min(cnt, 5))


def _num_dealt(gs):
    log_seats = {e.get("seat") for e in _log(gs)}
    players = [p for p in (gs.get("players") or []) if isinstance(p, dict)]
    if not players:
        return 6
    n = sum(1 for p in players if not _busted(p, log_seats))
    return max(2, min(6, n))


def _has_draw(hole, board):
    cards = hole + board
    for s in SUITS:
        n = sum(1 for c in cards if c[1] == s)
        if n == 4 and any(h[1] == s for h in hole):
            return True
    ranks = {RANKV[c[0]] for c in cards}
    if 14 in ranks:
        ranks.add(1)
    hr = {RANKV[c[0]] for c in hole}
    if 14 in hr:
        hr.add(1)
    for low in range(1, 11):
        w = set(range(low, low + 5))
        inter = ranks & w
        if len(inter) == 4 and inter & hr:
            return True
    return False


def _wet(board):
    suits = {}
    for c in board:
        suits[c[1]] = suits.get(c[1], 0) + 1
    ms = max(suits.values()) if suits else 0
    rs = sorted({RANKV[c[0]] for c in board})
    connected = len(rs) >= 3 and (rs[2] - rs[0] <= 4)
    return connected or ms >= 2


def _equity(hole, board, n_opp, width, budget):
    known = set(hole) | set(board)
    deck = [c for c in DECK if c not in known]
    pool = None
    if width < 0.999:
        pool = [(a, b) for (a, b, pc) in COMBOS if pc <= width and a not in known and b not in known]
        if len(pool) < 6:
            pool = None
    need = 5 - len(board)
    t_end = time.time() + budget
    wins, it = 0.0, 0
    while it < 5000:
        if it % 32 == 0 and it >= 64 and time.time() > t_end:
            break
        used = set(known)
        opps = []
        for _ in range(n_opp):
            h = None
            if pool:
                for _t in range(8):
                    a, b = random.choice(pool)
                    if a not in used and b not in used:
                        h = (a, b)
                        break
            if h is None:
                while True:
                    a = random.choice(deck)
                    b = random.choice(deck)
                    if a != b and a not in used and b not in used:
                        h = (a, b)
                        break
            used.add(h[0])
            used.add(h[1])
            opps.append(h)
        if need > 0:
            rest = [c for c in deck if c not in used]
            full = board + random.sample(rest, need)
        else:
            full = board
        my = _score(hole + full)
        ties, lose = 0, False
        for h in opps:
            v = _score([h[0], h[1]] + full)
            if v > my:
                lose = True
                break
            if v == my:
                ties += 1
        if not lose:
            wins += 1.0 / (1 + ties)
        it += 1
    return wins / max(1, it)


# --------------------------------------------------------------------------
# Legal action builders
# --------------------------------------------------------------------------


def _fold(gs):
    return {"action": "check"} if gs.get("can_check") else {"action": "fold"}


def _call(gs):
    owed = int(gs.get("amount_owed", 0) or 0)
    if owed <= 0:
        return {"action": "check"} if gs.get("can_check") else {"action": "call"}
    if owed >= int(gs.get("your_stack", 0) or 0):
        return {"action": "all_in"}
    return {"action": "call"}


def _raise_to(gs, amt):
    stack = int(gs.get("your_stack", 0) or 0)
    owed = int(gs.get("amount_owed", 0) or 0)
    if stack <= owed:
        return _call(gs)
    mybet = int(gs.get("your_bet_this_street", 0) or 0)
    max_to = stack + mybet
    minr = int(gs.get("min_raise_to", 0) or 0)
    amt = max(int(amt), minr)
    if minr >= max_to or amt >= 0.8 * max_to:
        return {"action": "all_in"}
    return {"action": "raise", "amount": amt}


def _mix(p, thr):
    if thr <= 0:
        return 0.0
    if p <= 0.85 * thr:
        return 1.0
    if p >= 1.15 * thr:
        return 0.0
    return (1.15 * thr - p) / (0.3 * thr)


# --------------------------------------------------------------------------
# Preflop
# --------------------------------------------------------------------------

OPEN = {1: 0.40, 2: 0.45, 3: 0.28, 4: 0.20}


def _preflop(gs, mem):
    hole = gs["your_cards"]
    key = _class_key(hole[0], hole[1])
    p = CLASS_PCT[key]
    hi, lo, suited = key
    bluff_cand = suited and (hi == 14 or hi == 13 or (hi - lo <= 2 and lo >= 5))

    me = gs.get("seat_to_act")
    log = _log(gs)
    vol = [e for e in log if _is_vol(e)]
    cb = int(gs.get("current_bet", 0) or 0)
    owed = int(gs.get("amount_owed", 0) or 0)
    stack = max(1, int(gs.get("your_stack", 0) or 0))
    mybet = int(gs.get("your_bet_this_street", 0) or 0)
    can_check = bool(gs.get("can_check"))
    my_acted = any(e.get("seat") == me for e in vol)
    my_raised = any(e.get("seat") == me and _is_agg(e) for e in vol)

    if "pos" not in mem:
        N = _num_dealt(gs)
        n_before = len({e.get("seat") for e in vol if e.get("seat") != me})
        if not my_acted and mybet == 50:
            behind, blind = 1, "sb"
        elif not my_acted and mybet == 100:
            behind, blind = 0, "bb"
        else:
            behind, blind = max(2 if N >= 3 else 1, N - 1 - n_before), None
        mem["pos"] = (behind, blind, N)
    behind, blind, N = mem["pos"]

    aggs = [e for e in vol if _is_agg(e)]
    nr = len(aggs) if cb > 100 else 0
    if cb > 100 and nr == 0:
        nr = 1
    limpers, callers, seen_agg = 0, 0, False
    for e in vol:
        if _is_agg(e):
            seen_agg = True
            callers = 0
        elif _aname(e) == "call" and e.get("seat") != me:
            if seen_agg:
                callers += 1
            else:
                limpers += 1
    x = random.random()
    frac = owed / float(stack)

    # ---- unopened pot ----
    if nr == 0:
        if blind == "bb" or (can_check and owed == 0):
            if p < 0.10 or (bluff_cand and p < 0.5 and x < 0.12):
                return _raise_to(gs, 100 * (3.5 + limpers) if limpers else 300)
            return _fold(gs)
        if N == 2:
            thr = 0.75
        else:
            thr = OPEN.get(behind, 0.15) if behind < 5 else 0.15
        if limpers:
            thr *= 0.65
        if x < _mix(p, thr):
            size = (300 if blind == "sb" else 250) + 100 * limpers
            return _raise_to(gs, size)
        if limpers and blind == "sb" and p < 0.45 and random.random() < 0.6:
            return _call(gs)
        return _fold(gs)

    # ---- facing a single raise ----
    if nr == 1:
        if frac > 0.4:
            thr = 0.035 if frac > 0.8 else 0.05
            if blind == "bb" and frac < 0.6:
                thr += 0.02
            return {"action": "all_in"} if p < thr else _fold(gs)
        if blind == "bb":
            base = 0.30
        elif blind == "sb":
            base = 0.10
        else:
            base = 0.14 if behind <= 3 else 0.08
        r_bb = max(1.0, cb / 100.0)
        scale = min(1.15, max(0.35, (2.5 / r_bb) ** 0.8))
        call_thr = base * scale * (0.85 if callers else 1.0)
        to = int(cb * (3.8 if blind else 3.0) + cb * callers)
        if p < 0.035:
            return _raise_to(gs, to) if x < 0.88 else _call(gs)
        if p < 0.06:
            return _raise_to(gs, to) if x < 0.45 else _call(gs)
        if p < call_thr:
            if x < 0.06 and to < 0.3 * (stack + mybet):
                return _raise_to(gs, to)
            return _call(gs)
        if bluff_cand and p < call_thr + 0.3 and x < (0.3 if callers == 0 else 0.1):
            if to < 0.3 * (stack + mybet):
                return _raise_to(gs, to)
        return _fold(gs)

    # ---- facing a 3-bet ----
    if nr == 2:
        if frac > 0.4:
            return {"action": "all_in"} if p < 0.03 else _fold(gs)
        to = int(cb * 2.3)
        if my_raised:
            v4, mx, cthr = 0.022, 0.042, (0.09 if frac <= 0.2 else 0.05)
        else:
            v4, mx, cthr = 0.018, 0.03, 0.04
        if p < v4:
            return _raise_to(gs, to) if x < 0.85 else _call(gs)
        if p < mx:
            return _raise_to(gs, to) if x < 0.5 else _call(gs)
        if p < cthr:
            return _call(gs)
        if my_raised and suited and hi == 14 and p < 0.3 and x < 0.2:
            if to < 0.3 * (stack + mybet):
                return _raise_to(gs, to)
        return _fold(gs)

    # ---- facing a 4-bet or more ----
    if p < 0.012:
        return {"action": "all_in"}
    if p < 0.025:
        if frac > 0.3 or x < 0.6:
            return {"action": "all_in"}
        return _call(gs)
    return _fold(gs)


# --------------------------------------------------------------------------
# Postflop
# --------------------------------------------------------------------------


def _postflop(gs, mem):
    hole = list(gs["your_cards"])
    board = list(gs.get("community_cards") or [])
    street = gs.get("street", "flop")
    pot = max(1, int(gs.get("pot", 0) or 0))
    owed = int(gs.get("amount_owed", 0) or 0)
    cb = int(gs.get("current_bet", 0) or 0)
    stack = max(1, int(gs.get("your_stack", 0) or 0))
    me = gs.get("seat_to_act")
    log = _log(gs)

    n_opp = _active_opponents(gs)
    folded = {e.get("seat") for e in log if _aname(e) == "fold"}
    others = [e for e in log if e.get("seat") != me and e.get("seat") not in folded and _is_vol(e)]
    others_agg = sum(1 for e in others if _is_agg(e))
    others_put = any(_aname(e) not in ("check", "fold") for e in others)
    if not others_put:
        width = 1.0
    elif others_agg == 0:
        width = 0.55
    else:
        width = max(0.1, 0.5 * (0.7 ** (others_agg - 1)))

    eq = _equity(hole, board, min(n_opp, 4), width, 0.7)
    eqn = eq ** (1.0 / n_opp) if n_opp > 1 else eq
    draw = street != "river" and _has_draw(hole, board)
    aggressor = mem.get("aggr") == PREV_STREET.get(street)
    x = random.random()

    # ---- no bet facing us: bet or check ----
    if owed <= 0:
        if street == "flop":
            s = 0.66 if _wet(board) else 0.33
        elif street == "turn":
            s = 1.0 if random.random() < 0.25 else 0.66
        else:
            s = 1.0 if random.random() < 0.3 else 0.66
        v_thr = {"flop": 0.66, "turn": 0.64, "river": 0.62}.get(street, 0.64)
        vprob = {"flop": 0.75, "turn": 0.85, "river": 0.95}.get(street, 0.85)
        if street == "flop" and eqn >= 0.92:
            vprob = 0.65
        bet_to = cb + int(s * pot)
        if eqn >= v_thr:
            if x < vprob:
                return _raise_to(gs, bet_to)
            return _fold(gs)
        pool = 0.30 if street == "river" else 0.45
        if eqn < pool:
            mult = {"flop": 1.6, "turn": 1.25, "river": 1.0}.get(street, 1.0)
            mult *= 1.4 if aggressor else 0.8
            ratio = s / (1.0 + s) * mult
            pb = ratio * (1.0 - v_thr) * vprob / pool
            if draw:
                pb *= 1.5
            pb = min(0.85, pb) / (n_opp ** 1.5)
            if x < pb:
                return _raise_to(gs, bet_to)
        return _fold(gs)

    # ---- facing a bet ----
    req = owed / float(pot + owed)
    eq_c = eq + (0.04 if draw else 0.0)
    raise_to = cb + int(0.85 * (pot + owed))

    if owed >= stack:
        return {"action": "all_in"} if eq_c >= req else _fold(gs)

    raise_thr = 0.82 if street == "river" else 0.80
    if eqn >= raise_thr:
        rprob = 0.75 if street == "river" else 0.6
        if x < rprob:
            return _raise_to(gs, raise_to)
        return _call(gs)

    if eq_c >= req:
        if owed > 0.5 * stack and eqn > 0.7:
            return {"action": "all_in"}
        return _call(gs)

    if eq_c >= req - 0.07 and x < 0.4:
        return _call(gs)

    if n_opp == 1:
        if draw and x < 0.12 + 0.4 * 0.0:
            return _raise_to(gs, raise_to)
        if street == "river" and eqn < 0.15 and x < 0.04:
            return _raise_to(gs, raise_to)
    return _fold(gs)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def _decide(gs):
    street = gs.get("street", "preflop")
    hid = gs.get("hand_id")
    mem = MEM.get(hid)
    if mem is None:
        if len(MEM) > 200:
            MEM.clear()
        mem = {"aggr": None}
        MEM[hid] = mem
    if street == "preflop":
        act = _preflop(gs, mem)
    else:
        act = _postflop(gs, mem)
    if act.get("action") in ("raise", "all_in"):
        mem["aggr"] = street
    if act.get("action") == "check" and not gs.get("can_check"):
        act = {"action": "fold"}
    return act


def decide(game_state: dict) -> dict:
    try:
        return _decide(game_state)
    except Exception:
        try:
            if game_state.get("can_check"):
                return {"action": "check"}
        except Exception:
            pass
        return {"action": "fold"}
