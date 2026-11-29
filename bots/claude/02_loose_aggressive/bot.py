import math
import random
import time

try:
    import eval7 as _e7
except Exception:
    _e7 = None

_treys = None
if _e7 is None:
    try:
        from treys import Card as _TCard, Evaluator as _TEval
        _treys = (_TCard, _TEval())
    except Exception:
        _treys = None

RANKS = "23456789TJQKA"
SUITS = "shdc"
RV = {r: i + 2 for i, r in enumerate(RANKS)}
BB = 100
VOL = {"fold", "check", "call", "raise", "bet", "all_in", "allin", "all-in"}
AGG = {"raise", "bet", "all_in", "allin", "all-in"}
_MEM = {}


# ---------------------------------------------------------------- utilities

def _norm(c):
    c = str(c).strip()
    if c[:2] == "10":
        c = "T" + c[2:]
    return c[0].upper() + c[-1].lower()


def _parse(c):
    return (RV[c[0]], c[1])


def _act(a):
    if not isinstance(a, dict):
        return ""
    return str(a.get("action", "")).lower()


def _i(x, d=0):
    try:
        return int(x)
    except Exception:
        return d


def _straight_high(rs):
    rs = set(rs)
    if 14 in rs:
        rs.add(1)
    for h in range(14, 4, -1):
        if h in rs and h - 1 in rs and h - 2 in rs and h - 3 in rs and h - 4 in rs:
            return h
    return 0


def _eval_py(cards):
    ranks = [c[0] for c in cards]
    cnt = {}
    for r in ranks:
        cnt[r] = cnt.get(r, 0) + 1
    suitc = {}
    for c in cards:
        suitc.setdefault(c[1], []).append(c[0])
    flush = None
    for s, rs in suitc.items():
        if len(rs) >= 5:
            rs = sorted(rs, reverse=True)
            sh = _straight_high(rs)
            if sh:
                return (8, sh)
            flush = (5,) + tuple(rs[:5])
    groups = sorted(((n, r) for r, n in cnt.items()), reverse=True)
    if groups[0][0] == 4:
        q = groups[0][1]
        ks = [r for r in ranks if r != q]
        return (7, q, max(ks) if ks else 0)
    if groups[0][0] == 3 and len(groups) > 1 and groups[1][0] >= 2:
        return (6, groups[0][1], groups[1][1])
    if flush:
        return flush
    sh = _straight_high(ranks)
    if sh:
        return (4, sh)
    if groups[0][0] == 3:
        t = groups[0][1]
        ks = sorted([r for r in ranks if r != t], reverse=True)[:2]
        return (3, t) + tuple(ks)
    if groups[0][0] == 2 and len(groups) > 1 and groups[1][0] == 2:
        p1, p2 = groups[0][1], groups[1][1]
        ks = [r for r in ranks if r != p1 and r != p2]
        return (2, p1, p2, max(ks) if ks else 0)
    if groups[0][0] == 2:
        p = groups[0][1]
        ks = sorted([r for r in ranks if r != p], reverse=True)[:3]
        return (1, p) + tuple(ks)
    return (0,) + tuple(sorted(ranks, reverse=True)[:5])


def _equity(hole, board, n_opp, budget=0.6, max_iter=6000):
    n_opp = max(1, min(n_opp, 4))
    known = set(hole + board)
    deck = [r + s for r in RANKS for s in SUITS if r + s not in known]
    need = 5 - len(board)
    k = need + 2 * n_opp
    if k > len(deck):
        return 0.5

    if _e7 is not None:
        conv = _e7.Card
        ev = _e7.evaluate

        def evalf(h, b):
            return ev(h + b)
    elif _treys is not None:
        conv = _treys[0].new
        tev = _treys[1]

        def evalf(h, b):
            return -tev.evaluate(b, h)
    else:
        conv = _parse

        def evalf(h, b):
            return _eval_py(h + b)

    dk = [conv(c) for c in deck]
    h = [conv(c) for c in hole]
    b = [conv(c) for c in board]
    start = time.time()
    wins = 0.0
    it = 0
    sample = random.sample
    while it < max_iter:
        s = sample(dk, k)
        fb = b + s[:need]
        my = evalf(h, fb)
        lose = False
        ties = 0
        for j in range(n_opp):
            o = evalf([s[need + 2 * j], s[need + 2 * j + 1]], fb)
            if o > my:
                lose = True
                break
            if o == my:
                ties += 1
        if not lose:
            wins += 1.0 / (ties + 1)
        it += 1
        if it % 150 == 0 and time.time() - start > budget:
            break
    return wins / max(it, 1)


def _chen(hole):
    (r1, s1), (r2, s2) = hole
    hi, lo = max(r1, r2), min(r1, r2)
    base = {14: 10, 13: 8, 12: 7, 11: 6}.get(hi, hi / 2.0)
    if r1 == r2:
        score = max(base * 2, 5)
    else:
        score = base
        if s1 == s2:
            score += 2
        gap = hi - lo - 1
        score -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
        if gap <= 1 and hi < 12:
            score += 1
    return int(math.ceil(score))


def _made(hole, board):
    me = _eval_py(hole + board)
    cat = me[0]
    bc = {}
    for c in board:
        bc[c[0]] = bc.get(c[0], 0) + 1
    mx = max(bc.values()) if bc else 0
    pairs = sum(1 for v in bc.values() if v == 2)
    board_cat = 3 if mx >= 3 else (2 if pairs >= 2 else (1 if pairs == 1 else 0))
    hr = [c[0] for c in hole]
    maxb = max(c[0] for c in board) if board else 0
    top = False
    if cat == 1:
        top = me[1] in hr and me[1] >= maxb
    elif cat == 2 and board_cat >= 1:
        top = (me[1] in hr and me[1] >= maxb) or (me[2] in hr and me[2] >= maxb)
    strong = cat >= 2 and cat > board_cat and not (cat == 2 and board_cat >= 1)
    if cat == 2 and board_cat == 0:
        strong = True
    return cat, strong, top


def _draws(hole, board):
    allc = hole + board
    fd = False
    for s in SUITS:
        n = sum(1 for c in allc if c[1] == s)
        if n == 4 and any(c[1] == s for c in hole):
            fd = True
    ranks = set(c[0] for c in allc)
    hr = set(c[0] for c in hole)
    if 14 in ranks:
        ranks.add(1)
    if 14 in hr:
        hr.add(1)
    oesd = False
    for lo in range(2, 11):
        win = [lo + i for i in range(4)]
        if all(r in ranks for r in win) and any(r in hr for r in win):
            oesd = True
    gut = False
    for lo in range(1, 11):
        win = [lo + i for i in range(5)]
        present = [r for r in win if r in ranks]
        if len(present) == 4 and any(r in hr for r in present):
            gut = True
    return fd, oesd, gut


def _opponents(gs):
    me = gs.get("seat_to_act")
    log = gs.get("action_log") or []
    folded = set(a.get("seat") for a in log if _act(a) == "fold")
    acted = set(a.get("seat") for a in log if isinstance(a, dict))
    players = gs.get("players") or []
    cnt = 0
    seen = False
    for p in players:
        if not isinstance(p, dict):
            continue
        seat = p.get("seat", p.get("seat_id"))
        if seat == me:
            continue
        seen = True
        if seat in folded:
            continue
        st = str(p.get("status", "") or "").lower()
        if p.get("folded") or p.get("is_folded") or st in (
                "folded", "fold", "out", "busted", "sitting_out", "eliminated", "inactive"):
            continue
        if p.get("in_hand") is False or p.get("active") is False or p.get("is_active") is False:
            continue
        stack = p.get("stack", p.get("chips"))
        if stack is not None and _i(stack) <= 0 and seat not in acted:
            continue
        cnt += 1
    if not seen:
        cnt = 5 - len(folded - {me})
    return max(1, cnt)


def _table_size(gs):
    players = gs.get("players") or []
    log = gs.get("action_log") or []
    acted = set(a.get("seat") for a in log if isinstance(a, dict))
    n = 0
    for p in players:
        if not isinstance(p, dict):
            continue
        st = str(p.get("status", "") or "").lower()
        if st in ("busted", "eliminated", "sitting_out"):
            continue
        stack = p.get("stack", p.get("chips"))
        if stack is None or _i(stack) > 0 or p.get("seat") in acted:
            n += 1
    return n if n >= 2 else 6


def _raise(gs, target, allow_commit, max_frac=0.45):
    stack = _i(gs.get("your_stack"))
    mybet = _i(gs.get("your_bet_this_street"))
    if stack <= 0:
        return None
    max_total = stack + mybet
    mr = _i(gs.get("min_raise_to"))
    target = int(max(target, mr, 1))
    if mr >= max_total or target >= 0.8 * max_total:
        return {"action": "all_in"} if allow_commit else None
    if not allow_commit and (target - mybet) > max_frac * stack:
        return None
    return {"action": "raise", "amount": target}


def _call(gs):
    owed = _i(gs.get("amount_owed"))
    if owed <= 0:
        return {"action": "check"} if gs.get("can_check") else {"action": "call"}
    if owed >= _i(gs.get("your_stack")):
        return {"action": "all_in"}
    return {"action": "call"}


def _passive(gs):
    return {"action": "check"} if gs.get("can_check") else {"action": "fold"}


def _safe(act, gs):
    can_check = bool(gs.get("can_check"))
    owed = _i(gs.get("amount_owed"))
    stack = _i(gs.get("your_stack"))
    mybet = _i(gs.get("your_bet_this_street"))
    a = act.get("action") if isinstance(act, dict) else None
    if a == "fold":
        return {"action": "check"} if can_check else {"action": "fold"}
    if a == "check":
        return {"action": "check"} if can_check else {"action": "fold"}
    if a == "call":
        if owed <= 0 and can_check:
            return {"action": "check"}
        if owed >= stack:
            return {"action": "all_in"}
        return {"action": "call"}
    if a == "raise":
        amt = _i(act.get("amount"))
        mr = _i(gs.get("min_raise_to"))
        max_total = stack + mybet
        if mr >= max_total or amt >= max_total:
            return {"action": "all_in"}
        if amt < mr:
            amt = mr
        return {"action": "raise", "amount": int(amt)}
    if a == "all_in":
        return {"action": "all_in"}
    return {"action": "check"} if can_check else {"action": "fold"}


# ---------------------------------------------------------------- preflop

def _preflop(gs, hole, mem):
    stack = _i(gs.get("your_stack"))
    mybet = _i(gs.get("your_bet_this_street"))
    total = stack + mybet
    stack_bb = total / float(BB)
    owed = _i(gs.get("amount_owed"))
    cb = _i(gs.get("current_bet"))
    me = gs.get("seat_to_act")
    log = gs.get("action_log") or []
    vol = [a for a in log if _act(a) in VOL]
    raises = sum(1 for a in vol if _act(a) in AGG)
    i_raised = any(a.get("seat") == me and _act(a) in AGG for a in vol)

    c = _chen(hole)
    r1, r2 = hole[0][0], hole[1][0]
    hi, lo = max(r1, r2), min(r1, r2)
    suited = hole[0][1] == hole[1][1]
    pair = r1 == r2
    ak = hi == 14 and lo == 13

    N = _table_size(gs)
    if "pos" not in mem:
        if mybet == BB // 2 and cb >= BB:
            pos = "sb"
        elif mybet == BB and raises == 0 and not any(a.get("seat") == me for a in vol):
            pos = "bb"
        else:
            behind = N - 3 - len(vol)
            pos = "late" if behind <= 1 else ("mid" if behind == 2 else "early")
        mem["pos"] = pos
    pos = mem["pos"]

    last_agg = -1
    for idx, a in enumerate(vol):
        if _act(a) in AGG:
            last_agg = idx
    callers = sum(1 for a in vol[last_agg + 1:] if _act(a) == "call")
    limpers = sum(1 for a in vol if _act(a) == "call") if raises == 0 else 0

    strong_commit = (c >= 14 or ak or (stack_bb <= 15 and c >= 9)
                     or (stack_bb <= 25 and c >= 11))

    def aggr(r):
        mem["pf_aggr"] = True
        return r

    def flat():
        mem["pf_aggr"] = False
        return _call(gs)

    # short-stack push/fold
    if stack_bb <= 12 and raises <= 1 and owed > 0:
        jam_t = 6 if pos in ("late", "sb") else 8
        if raises == 1:
            jam_t = 10
        if c >= jam_t:
            return aggr({"action": "all_in"})
        return _passive(gs)

    if raises == 0:
        if owed == 0:
            if c >= 8 or (c >= 6 and random.random() < 0.35):
                r = _raise(gs, BB * (3.5 + limpers), strong_commit)
                if r:
                    return aggr(r)
            return {"action": "check"}
        th = {"early": 7, "mid": 6, "late": 4, "sb": 5, "bb": 6}.get(pos, 6)
        if N == 2 and pos == "sb":
            th = 3
        if c >= th:
            size = BB * (3.0 + limpers) if pos == "sb" else BB * (2.5 + limpers)
            r = _raise(gs, size, strong_commit)
            if r:
                return aggr(r)
            return flat()
        if limpers and pos in ("late", "sb") and c >= th - 1 and owed <= BB:
            return flat()
        return _passive(gs)

    if raises == 1:
        if owed > 0.4 * total:
            return flat() if strong_commit else _passive(gs)
        ip = pos == "late"
        value3 = c >= 10
        bluffy = (6 <= c < 10 and suited and
                  (hi == 14 or (hi - lo <= 2 and lo >= 5)))
        p = 0.4 if pos in ("late", "sb", "bb") else 0.15
        if callers:
            p *= 0.4
        if value3 or (bluffy and random.random() < p):
            mult = 3.0 if ip else 3.8
            r = _raise(gs, cb * mult + cb * callers, strong_commit, max_frac=0.35)
            if r:
                return aggr(r)
            if value3 and (owed <= 0.35 * total or strong_commit):
                return flat()
            return _passive(gs)
        ct = 7 if ip else 8
        if pos == "bb" and owed <= 3 * BB:
            ct = 5
        if c >= ct and owed <= 0.12 * total:
            return flat()
        if pair and owed <= 0.07 * total:
            return flat()
        return _passive(gs)

    if raises == 2:
        if c >= 14 or ak:
            r = _raise(gs, cb * 2.3, True)
            return aggr(r or {"action": "all_in"})
        th = 10 if i_raised else 12
        if c >= th and owed <= 0.15 * total:
            return flat()
        if pair and owed <= 0.08 * total:
            return flat()
        if i_raised and hi == 14 and suited and lo <= 5 and random.random() < 0.12:
            r = _raise(gs, cb * 2.3, False, max_frac=0.3)
            if r:
                return aggr(r)
        return _passive(gs)

    # 4-bet and beyond
    if c >= 16 or (ak and suited):
        return aggr({"action": "all_in"})
    if c >= 14 or ak:
        return flat()
    if c >= 12 and owed <= 0.25 * total:
        return flat()
    return _passive(gs)


# ---------------------------------------------------------------- postflop

def _postflop(gs, hole_s, board_s, mem):
    street = gs.get("street")
    hole = [_parse(c) for c in hole_s]
    board = [_parse(c) for c in board_s]
    stack = _i(gs.get("your_stack"))
    mybet = _i(gs.get("your_bet_this_street"))
    owed = _i(gs.get("amount_owed"))
    cb = _i(gs.get("current_bet"))
    pot = max(_i(gs.get("pot")), 1)
    log = gs.get("action_log") or []

    opps = _opponents(gs)
    eq = _equity(hole_s, board_s, opps, budget=0.6)
    cat, strong, top = _made(hole, board)
    fd, oesd, gut = _draws(hole, board)
    draw = (fd or oesd) and street != "river"
    spr = stack / float(pot)

    if street == "flop":
        aggr_prev = bool(mem.get("pf_aggr"))
    elif street == "turn":
        aggr_prev = bool(mem.get("bet_flop"))
    else:
        aggr_prev = bool(mem.get("bet_turn"))

    def bet(r):
        mem["bet_" + str(street)] = True
        return r

    rnd = random.random()

    # ---------- no bet to us
    if owed <= 0:
        commit_ok = strong or eq >= 0.85 or (top and spr <= 3)
        if strong or eq >= 0.72 or (top and street != "river") or (top and eq >= 0.6):
            frac = 0.7 if strong else 0.55
            r = _raise(gs, frac * pot, commit_ok)
            if r:
                return bet(r)
            return {"action": "check"}
        if draw and rnd < 0.65:
            r = _raise(gs, 0.6 * pot, False, max_frac=0.35)
            if r:
                return bet(r)
        if street == "flop" and aggr_prev and (
                (opps == 1 and rnd < 0.8) or (opps == 2 and rnd < 0.5)):
            r = _raise(gs, 0.45 * pot, False, max_frac=0.3)
            if r:
                return bet(r)
        if street == "turn" and aggr_prev and opps == 1 and (eq >= 0.5 or gut or rnd < 0.4):
            r = _raise(gs, 0.6 * pot, False, max_frac=0.35)
            if r:
                return bet(r)
        if street == "river" and aggr_prev and opps == 1 and eq < 0.3 and rnd < 0.35:
            r = _raise(gs, 0.7 * pot, False, max_frac=0.35)
            if r:
                return bet(r)
        checks = 0
        for a in reversed(log):
            if _act(a) == "check":
                checks += 1
            else:
                break
        stab_p = 0.4 if street != "river" else 0.25
        if checks >= 1 and opps <= 2 and random.random() < stab_p:
            r = _raise(gs, 0.5 * pot, False, max_frac=0.3)
            if r:
                return bet(r)
        return {"action": "check"}

    # ---------- facing a bet
    bet_frac = owed / float(max(pot - owed, 1))
    pot_odds = owed / float(pot + owed)
    pen = 0.04 + 0.12 * min(bet_frac, 1.5) + (0.03 if street == "river" else 0.0)
    if mybet > 0:
        pen += 0.08
    eff = eq - pen - 0.03 * (opps - 1)
    commit_ok = ((strong and eff >= 0.45) or eq >= 0.88 or (spr <= 1.5 and eff >= 0.4)
                 or (top and spr <= 2.5 and eff >= 0.45))
    big = owed >= 0.45 * stack

    if eff >= 0.68 and (strong or eq >= 0.85):
        r = _raise(gs, cb + 0.8 * (pot + owed), commit_ok)
        if r:
            return bet(r)
        if not big or commit_ok:
            return _call(gs)

    if big and not commit_ok:
        if eff >= pot_odds + 0.1 and (strong or top):
            return _call(gs)
        return {"action": "fold"}

    if eff >= pot_odds + 0.02:
        if (street != "river" and opps == 1 and bet_frac <= 0.6
                and 0.45 <= eff < 0.68 and rnd < 0.18 and mybet == 0):
            r = _raise(gs, cb + 0.8 * (pot + owed), False, max_frac=0.35)
            if r:
                return bet(r)
        return _call(gs)

    if draw:
        if opps == 1 and bet_frac <= 0.75 and mybet == 0 and rnd < 0.4:
            r = _raise(gs, cb + 0.8 * (pot + owed), False, max_frac=0.35)
            if r:
                return bet(r)
        if eq + 0.1 >= pot_odds and owed <= 0.25 * stack:
            return _call(gs)

    if gut and street == "flop" and bet_frac <= 0.5 and eq + 0.05 >= pot_odds:
        return _call(gs)

    if street != "river" and opps == 1 and bet_frac <= 0.4 and mybet == 0:
        if rnd < 0.15:
            r = _raise(gs, cb + 0.9 * (pot + owed), False, max_frac=0.25)
            if r:
                return bet(r)
        if eff + 0.06 >= pot_odds and owed <= 0.1 * stack:
            return _call(gs)

    return {"action": "fold"}


# ---------------------------------------------------------------- entry

def decide(game_state):
    gs = game_state or {}
    try:
        hid = str(gs.get("hand_id", ""))
        if len(_MEM) > 300 and hid not in _MEM:
            _MEM.clear()
        mem = _MEM.setdefault(hid, {})
        hole_s = [_norm(c) for c in (gs.get("your_cards") or [])]
        board_s = [_norm(c) for c in (gs.get("community_cards") or [])]
        if len(hole_s) != 2:
            return _safe(_passive(gs), gs)
        street = gs.get("street", "preflop")
        if street == "preflop" or len(board_s) < 3:
            act = _preflop(gs, [_parse(c) for c in hole_s], mem)
        else:
            act = _postflop(gs, hole_s, board_s, mem)
        return _safe(act, gs)
    except Exception:
        try:
            return {"action": "check"} if gs.get("can_check") else {"action": "fold"}
        except Exception:
            return {"action": "fold"}
