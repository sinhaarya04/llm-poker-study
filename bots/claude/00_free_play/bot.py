import random
import time

RANKS = "23456789TJQKA"
SUITS = "shdc"
BB = 100


def _idx(c):
    return RANKS.index(c[0].upper()) * 4 + SUITS.index(c[1].lower())


def _chen_str(c1, c2):
    r1, r2 = RANKS.index(c1[0]) + 2, RANKS.index(c2[0]) + 2
    hi, lo = max(r1, r2), min(r1, r2)
    base = {14: 10.0, 13: 8.0, 12: 7.0, 11: 6.0}.get(hi, hi / 2.0)
    if r1 == r2:
        return max(base * 2, 5.0)
    s = base
    if c1[1] == c2[1]:
        s += 2
    gap = hi - lo - 1
    s -= [0, 1, 2, 4, 5][min(gap, 4)]
    if gap <= 1 and hi < 12:
        s += 1
    return s


_CARDSTR = [RANKS[i // 4] + SUITS[i % 4] for i in range(52)]
CH = [[0.0] * 52 for _ in range(52)]
for _i in range(52):
    for _j in range(52):
        if _i != _j:
            CH[_i][_j] = _chen_str(_CARDSTR[_i], _CARDSTR[_j])


# ---------------- hand evaluator (higher = better) ----------------
def _straight_high(rset):
    if 14 in rset:
        rset = rset | {1}
    run = 0
    for r in range(14, 0, -1):
        if r in rset:
            run += 1
            if run >= 5:
                return r + 4
        else:
            run = 0
    return 0


def _py_eval(idxs):
    ranks = [i // 4 + 2 for i in idxs]
    suits = [i % 4 for i in idxs]
    sc = [0, 0, 0, 0]
    for s in suits:
        sc[s] += 1
    for s in range(4):
        if sc[s] >= 5:
            fr = sorted([ranks[k] for k in range(len(idxs)) if suits[k] == s], reverse=True)
            sh = _straight_high(set(fr))
            if sh:
                return 8 * 16 ** 5 + sh
            v = 5 * 16 ** 5
            for k, r in enumerate(fr[:5]):
                v += r * 16 ** (4 - k)
            return v
    cnt = {}
    for r in ranks:
        cnt[r] = cnt.get(r, 0) + 1
    groups = sorted(cnt.items(), key=lambda x: (x[1], x[0]), reverse=True)
    sh = _straight_high(set(ranks))
    c0 = groups[0][1]
    c1 = groups[1][1] if len(groups) > 1 else 0

    def pack(cat, ks):
        v = cat * 16 ** 5
        for k, r in enumerate(ks[:5]):
            v += r * 16 ** (4 - k)
        return v

    if c0 == 4:
        q = groups[0][0]
        kick = max(r for r in ranks if r != q)
        return pack(7, [q, kick])
    if c0 == 3 and c1 >= 2:
        return pack(6, [groups[0][0], groups[1][0]])
    if sh:
        return pack(4, [sh])
    if c0 == 3:
        t = groups[0][0]
        ks = sorted([r for r in ranks if r != t], reverse=True)[:2]
        return pack(3, [t] + ks)
    if c0 == 2 and c1 == 2:
        p1, p2 = groups[0][0], groups[1][0]
        kick = max(r for r in ranks if r != p1 and r != p2)
        return pack(2, [p1, p2, kick])
    if c0 == 2:
        p = groups[0][0]
        ks = sorted([r for r in ranks if r != p], reverse=True)[:3]
        return pack(1, [p] + ks)
    return pack(0, sorted(ranks, reverse=True)[:5])


_score = _py_eval
try:
    import eval7 as _e7

    _E = [_e7.Card(c) for c in _CARDSTR]

    def _score(idxs):
        return _e7.evaluate([_E[i] for i in idxs])
except Exception:
    try:
        from treys import Card as _TC, Evaluator as _TE

        _T = [_TC.new(c) for c in _CARDSTR]
        _TEV = _TE()

        def _score(idxs):
            return -_TEV.evaluate([_T[i] for i in idxs[2:]], [_T[i] for i in idxs[:2]])
    except Exception:
        _score = _py_eval


def equity(hero, board, opp_ranges, budget=0.8, max_iters=6000):
    known = set(hero + board)
    deck = [i for i in range(52) if i not in known]
    need = 5 - len(board)
    wins = 0.0
    it = 0
    t0 = time.time()
    rnd = random.random
    while it < max_iters:
        if (it & 63) == 0 and time.time() - t0 > budget:
            break
        random.shuffle(deck)
        hb = board + deck[:need]
        p = need
        hs = _score(hero + hb)
        best = -1e18
        for th, rej in opp_ranges:
            tries = 0
            while True:
                a, b = deck[p], deck[p + 1]
                p += 2
                if tries >= 3 or CH[a][b] >= th or rnd() > rej:
                    break
                tries += 1
            s = _score([a, b] + hb)
            if s > best:
                best = s
        if hs > best:
            wins += 1.0
        elif hs == best:
            wins += 0.5
        it += 1
    return wins / it if it else 0.5


# ---------------- helpers ----------------
def _seat_of(p, k):
    for key in ("seat", "seat_id", "id", "index"):
        if key in p:
            try:
                return int(p[key])
            except Exception:
                pass
    return k


def _player_out(p):
    st = str(p.get("status", "")).lower()
    if st in ("folded", "out", "busted", "eliminated", "sitting_out", "inactive"):
        return True
    for key in ("folded", "has_folded", "is_folded", "busted", "eliminated"):
        if p.get(key) is True:
            return True
    for key in ("in_hand", "active", "is_active"):
        if p.get(key) is False:
            return True
    return False


class Ctx:
    pass


def _context(gs):
    c = Ctx()
    c.me = gs.get("seat_to_act")
    log = gs.get("action_log") or []
    players = gs.get("players") or []
    folded = set()
    aggressors = set()
    acted = set()
    calls = 0
    for a in log:
        s = a.get("seat")
        act = str(a.get("action", "")).lower()
        acted.add(s)
        if act == "fold":
            folded.add(s)
        elif act in ("raise", "bet", "all_in", "allin", "all-in"):
            aggressors.add(s)
        elif act == "call":
            calls += 1
    seats_in = []
    for k, p in enumerate(players):
        if not isinstance(p, dict):
            continue
        s = _seat_of(p, k)
        if s == c.me:
            continue
        if _player_out(p) or s in folded:
            continue
        stack = p.get("stack", p.get("chips", 1))
        bet = p.get("bet", p.get("bet_this_street", 0)) or 0
        try:
            if stack == 0 and bet == 0 and s not in acted:
                continue
        except Exception:
            pass
        seats_in.append(s)
    if gs.get("street") != "preflop":
        live = [s for s in acted if s != c.me and s not in folded]
        if live:
            seats_in = list(set(seats_in) | set(live)) if seats_in else live
    c.opp_seats = seats_in
    c.n_opp = max(1, min(5, len(seats_in)))
    c.folded = folded
    c.aggressors = aggressors
    c.acted = acted
    c.calls = calls
    c.hero_raised = c.me in aggressors
    c.total_seats = max(2, min(6, len(seats_in) + 1 + len([s for s in folded if s != c.me])))
    return c


def _raise_to(gs, total, commit_frac=0.85):
    stack = gs.get("your_stack", 0)
    mybet = gs.get("your_bet_this_street", 0)
    max_total = stack + mybet
    mn = gs.get("min_raise_to", 0)
    total = int(max(total, mn))
    if mn > max_total or total >= max_total * commit_frac:
        return {"action": "all_in"}
    return {"action": "raise", "amount": total}


def _call(gs):
    if gs.get("amount_owed", 0) >= gs.get("your_stack", 0):
        return {"action": "all_in"}
    return {"action": "call"}


def _passive(gs):
    if gs.get("can_check"):
        return {"action": "check"}
    return {"action": "fold"}


# ---------------- preflop ----------------
def _preflop(gs, c):
    h = gs["your_cards"]
    ch = _chen_str(h[0], h[1])
    stack = gs.get("your_stack", 0)
    owed = gs.get("amount_owed", 0)
    cur = gs.get("current_bet", 0)
    mybet = gs.get("your_bet_this_street", 0)
    eff = stack + mybet
    pot = gs.get("pot", 0)
    pair = h[0][0] == h[1][0]

    # short stack push/fold
    if eff <= 15 * BB:
        thresh = 8 if cur <= BB else 10
        if ch >= thresh:
            return {"action": "all_in"}
        return _passive(gs)

    level = cur / float(BB)
    if cur <= BB:
        limpers = max(0, c.calls - (1 if mybet == BB // 2 else 0))
        acted_others = len([s for s in c.acted if s != c.me])
        left = max(0, min(5, c.total_seats - 1 - acted_others))
        thresh = 6.0 + 0.6 * left + 0.5 * limpers
        if ch >= thresh:
            return _raise_to(gs, BB * (2.5 + limpers) + (0.5 * BB if left >= 3 else 0))
        if gs.get("can_check"):
            return {"action": "check"}
        if owed <= BB // 2 and ch >= 6:
            return _call(gs)
        return {"action": "fold"}

    if level <= 4.5:
        if ch >= 10:
            return _raise_to(gs, cur * 3 + c.calls * cur)
        if ch >= 7.5 and owed <= 0.08 * eff:
            return _call(gs)
        if pair and owed <= 0.05 * eff:
            return _call(gs)
        return _passive(gs)

    if level <= 13:
        if ch >= 14:
            return _raise_to(gs, cur * 2.3, commit_frac=0.5)
        if ch >= 10 and owed <= 0.2 * eff:
            return _call(gs)
        return _passive(gs)

    # 4-bet+ / shove
    if ch >= 14:
        return {"action": "all_in"} if owed < stack else _call(gs)
    po = owed / float(pot + owed) if pot + owed > 0 else 1.0
    if ch >= 12 and owed <= 0.45 * eff:
        return _call(gs)
    if ch >= 10 and po < 0.38:
        return _call(gs)
    return _passive(gs)


# ---------------- postflop ----------------
def _postflop(gs, c):
    hero = [_idx(x) for x in gs["your_cards"]]
    board = [_idx(x) for x in gs.get("community_cards", [])]
    pot = max(1, gs.get("pot", 0))
    owed = gs.get("amount_owed", 0)
    cur = gs.get("current_bet", 0)
    mybet = gs.get("your_bet_this_street", 0)
    stack = gs.get("your_stack", 0)
    street = gs.get("street")
    n = c.n_opp

    ranges = []
    seats = c.opp_seats[:n] if c.opp_seats else [None] * n
    while len(seats) < n:
        seats.append(None)
    for s in seats:
        if s is not None and s in c.aggressors:
            ranges.append((7.0, 0.8))
        else:
            ranges.append((4.0, 0.6))

    eq = equity(hero, board, ranges, budget=0.9)

    base = 1.0 / (n + 1)
    value_t = base + 0.4 * (1 - base)
    thin_t = base + 0.2 * (1 - base)
    spr = stack / float(pot)

    if gs.get("can_check") or owed == 0:
        if eq >= value_t + 0.15 and spr < 1.2:
            return {"action": "all_in"}
        if eq >= value_t:
            return _raise_to(gs, mybet + max(BB, 0.7 * pot))
        if eq >= thin_t and street != "river" and random.random() < 0.75:
            return _raise_to(gs, mybet + max(BB, 0.5 * pot))
        if eq >= thin_t + 0.05 and street == "river":
            return _raise_to(gs, mybet + max(BB, 0.5 * pot))
        if n == 1 and c.hero_raised and street == "flop" and random.random() < 0.55:
            return _raise_to(gs, mybet + max(BB, 0.4 * pot))
        if n == 1 and street == "river" and eq < 0.15 and random.random() < 0.12:
            return _raise_to(gs, mybet + max(BB, 0.6 * pot))
        if gs.get("can_check"):
            return {"action": "check"}
        return {"action": "fold"}

    po = owed / float(pot + owed)
    ratio = min(owed / float(pot), 1.5)
    need = po + 0.03 + 0.08 * ratio
    raise_t = max(value_t + 0.12, need + 0.25)

    if eq >= raise_t:
        if eq >= 0.85 or spr < 1.5:
            return {"action": "all_in"}
        return _raise_to(gs, cur + 0.8 * (pot + owed))
    if eq >= need:
        return _call(gs)
    return {"action": "fold"}


def decide(game_state):
    try:
        c = _context(game_state)
        if game_state.get("street", "preflop") == "preflop":
            act = _preflop(game_state, c)
        else:
            act = _postflop(game_state, c)
        if act.get("action") == "check" and not game_state.get("can_check"):
            act = {"action": "fold"}
        return act
    except Exception:
        try:
            if game_state.get("can_check"):
                return {"action": "check"}
        except Exception:
            pass
        return {"action": "fold"}
