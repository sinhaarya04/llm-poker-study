"""
Tight-aggressive (TAG) 6-max No-Limit Hold'em bot for the E[X] Showdown engine.

Preflop: position-aware ranges, raise-first-in (never limp), value 3-bets and 4-bets.
Postflop: Monte Carlo equity, made-hand and draw detection, value betting and
protection bets, pot-odds-based calling. Stacks off only with premium or monster hands.
"""
import random
import time

try:
    import eval7
    _HAS_EVAL7 = True
except Exception:
    eval7 = None
    _HAS_EVAL7 = False

BB = 100
RANKS = "23456789TJQKA"
SUITS = "shdc"
RANK_VAL = {r: i + 2 for i, r in enumerate(RANKS)}
FULL_DECK = [r + s for r in RANKS for s in SUITS]

RAISE_ACTS = {"raise", "bet", "all_in", "allin", "all-in", "reraise", "shove"}
CALL_ACTS = {"call", "limp"}
BLIND_ACTS = {"small_blind", "big_blind", "sb", "bb", "post", "post_blind",
              "blind", "post_sb", "post_bb", "ante"}

_STATE = {}


# --------------------------------------------------------------------------
# Card helpers
# --------------------------------------------------------------------------
def _norm_card(c):
    c = str(c).strip()
    if c.startswith("10"):
        c = "T" + c[2:]
    return c[0].upper() + c[1].lower()


def _tup(c):
    return (RANK_VAL[c[0]], c[1])


def _straight_high(rset):
    if 14 in rset:
        rset = rset | {1}
    for hi in range(14, 4, -1):
        if all((hi - k) in rset for k in range(5)):
            return hi
    return 0


def evaluate(cards):
    """Evaluate 1-7 cards given as (rank, suit) tuples. Higher tuple = better."""
    counts = {}
    suits = {}
    for r, s in cards:
        counts[r] = counts.get(r, 0) + 1
        suits.setdefault(s, []).append(r)
    flush_ranks = None
    for rs in suits.values():
        if len(rs) >= 5:
            flush_ranks = sorted(rs, reverse=True)
    if flush_ranks:
        sf = _straight_high(set(flush_ranks))
        if sf:
            return (8, sf)
    quads = [r for r, c in counts.items() if c == 4]
    if quads:
        q = max(quads)
        kick = max([r for r in counts if r != q], default=0)
        return (7, q, kick)
    trips = sorted([r for r, c in counts.items() if c == 3], reverse=True)
    pairs = sorted([r for r, c in counts.items() if c == 2], reverse=True)
    if trips and (len(trips) > 1 or pairs):
        t = trips[0]
        p = max(trips[1] if len(trips) > 1 else 0, pairs[0] if pairs else 0)
        return (6, t, p)
    if flush_ranks:
        return (5,) + tuple(flush_ranks[:5])
    st = _straight_high(set(counts))
    if st:
        return (4, st)
    singles = sorted([r for r, c in counts.items() if c == 1], reverse=True)
    if trips:
        return (3, trips[0]) + tuple(singles[:2])
    if len(pairs) >= 2:
        kick = max([r for r in counts if r not in pairs[:2]], default=0)
        return (2, pairs[0], pairs[1], kick)
    if pairs:
        return (1, pairs[0]) + tuple(singles[:3])
    return (0,) + tuple(singles[:5])


def _make_eval():
    if _HAS_EVAL7:
        try:
            cmap = {c: eval7.Card(c) for c in FULL_DECK}
            ev = eval7.evaluate
            ev([cmap[c] for c in ["As", "Ks", "Qs", "Js", "Ts", "2d", "3c"]])
            return cmap, ev
        except Exception:
            pass
    return {c: _tup(c) for c in FULL_DECK}, evaluate


CMAP, EVALF = _make_eval()


def mc_equity(hole, board, n_opp, budget=0.8, max_iter=6000):
    known = set(hole) | set(board)
    deck = [CMAP[c] for c in FULL_DECK if c not in known]
    h = [CMAP[c] for c in hole]
    b = [CMAP[c] for c in board]
    need = 5 - len(b)
    n_opp = max(1, min(n_opp, (len(deck) - need) // 2))
    draw_n = need + 2 * n_opp
    sample = random.sample
    total = 0.0
    it = 0
    t0 = time.time()
    while it < max_iter:
        if it and (it & 127) == 0 and time.time() - t0 > budget:
            break
        s = sample(deck, draw_n)
        fb = b + s[:need]
        hv = EVALF(h + fb)
        ties = 0
        lose = False
        idx = need
        for _ in range(n_opp):
            ov = EVALF(s[idx:idx + 2] + fb)
            idx += 2
            if ov > hv:
                lose = True
                break
            if ov == hv:
                ties += 1
        if not lose:
            total += 1.0 / (1 + ties)
        it += 1
    return total / it if it else 0.5


def draw_info(hole, board):
    allc = hole + board
    fd = False
    for s in SUITS:
        cnt = sum(1 for c in allc if c[1] == s)
        if cnt == 4 and any(c[1] == s for c in hole):
            fd = True
    ranks = set(RANK_VAL[c[0]] for c in allc)
    hr = set(RANK_VAL[c[0]] for c in hole)
    if 14 in ranks:
        ranks.add(1)
    if 14 in hr:
        hr.add(1)
    oesd = False
    for lo in range(2, 11):
        w = range(lo, lo + 4)
        if all(r in ranks for r in w) and any(r in hr for r in w):
            oesd = True
    return fd, oesd


# --------------------------------------------------------------------------
# Preflop ranges
# --------------------------------------------------------------------------
def _expand(token):
    token = token.strip()
    out = set()
    plus = token.endswith("+")
    t = token.rstrip("+")
    if len(t) == 2 and t[0] == t[1]:
        v = RANK_VAL[t[0]]
        for r in RANKS:
            if (RANK_VAL[r] >= v) if plus else (RANK_VAL[r] == v):
                out.add(r + r)
        return out
    hi, lo, kind = t[0], t[1], t[2]
    if plus:
        for r in RANKS:
            if RANK_VAL[lo] <= RANK_VAL[r] < RANK_VAL[hi]:
                out.add(hi + r + kind)
    else:
        out.add(t)
    return out


def parse_range(s):
    out = set()
    for tok in s.split(","):
        if tok.strip():
            out |= _expand(tok)
    return out


def hand_key(cards):
    a, b = cards
    ra, rb = RANK_VAL[a[0]], RANK_VAL[b[0]]
    if ra < rb:
        a, b = b, a
    if a[0] == b[0]:
        return a[0] + b[0]
    return a[0] + b[0] + ("s" if a[1] == b[1] else "o")


PREMIUM = parse_range("QQ+,AKs,AKo")
OPEN = {
    "EP": parse_range("77+,ATs+,KTs+,QTs+,JTs,AJo+,KQo"),
    "MP": parse_range("66+,A9s+,A5s,KTs+,QTs+,JTs,T9s,ATo+,KQo"),
    "CO": parse_range("44+,A2s+,K9s+,Q9s+,J9s+,T9s,98s,ATo+,KJo+,QJo"),
    "BTN": parse_range("22+,A2s+,K8s+,Q9s+,J9s+,T8s+,98s,87s,76s,A8o+,KTo+,QJo,JTo"),
    "SB": parse_range("44+,A2s+,K9s+,Q9s+,J9s+,T9s,98s,A9o+,KJo+,QJo"),
}
ISO = parse_range("88+,ATs+,KJs+,AJo+,KQo")
THREEBET = parse_range("QQ+,AKs,AKo")
THREEBET_LATE = parse_range("JJ+,AQs+,AKo")
CALL_RAISE = parse_range("77+,AQs,AJs,KQs,AQo")
CALL_LATE = parse_range("55+,ATs+,KJs+,QJs,JTs,T9s,AJo+,KQo")
FOURBET = parse_range("KK+,AKs,AKo")
CALL_3BET = parse_range("QQ,JJ,AQs")
COLD_CALL_3BET = parse_range("QQ")
SHOVE_EP = parse_range("77+,ATs+,AJo+,KQs")
SHOVE_LATE = parse_range("55+,A8s+,ATo+,KJs+,KQo")
SHOVE_CALL = parse_range("99+,AJs+,AQo+")


# --------------------------------------------------------------------------
# Game-state helpers
# --------------------------------------------------------------------------
def _act(a):
    return str(a.get("action", "")).lower()


def _amt(a):
    try:
        return int(a.get("amount") or 0)
    except Exception:
        return 0


def _seat_of(p):
    for k in ("seat", "seat_id", "seat_index", "id"):
        v = p.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    return None


def _is_folded(p):
    for k in ("folded", "is_folded", "has_folded"):
        if p.get(k):
            return True
    st = str(p.get("status", "") or p.get("state", "")).lower()
    if st in ("folded", "fold", "out", "busted", "eliminated", "sitting_out",
              "sitout", "inactive"):
        return True
    if p.get("in_hand") is False or p.get("active") is False or p.get("is_active") is False:
        return True
    return False


def _stack_of(p):
    for k in ("stack", "chips", "your_stack"):
        if k in p:
            try:
                return int(p[k])
            except Exception:
                return None
    return None


def _log(gs):
    return [a for a in (gs.get("action_log") or []) if isinstance(a, dict)]


def _live_players(gs):
    acted = {a.get("seat") for a in _log(gs)}
    out = []
    for p in gs.get("players") or []:
        if not isinstance(p, dict):
            continue
        s = _seat_of(p)
        stk = _stack_of(p)
        if stk == 0 and s not in acted and s != gs.get("seat_to_act"):
            continue
        st = str(p.get("status", "")).lower()
        if st in ("busted", "eliminated", "sitting_out", "sitout"):
            continue
        out.append(p)
    return out


def count_opponents(gs):
    me = gs.get("seat_to_act")
    folded = {a.get("seat") for a in _log(gs) if _act(a) == "fold"}
    players = _live_players(gs)
    if players:
        n = 0
        for p in players:
            s = _seat_of(p)
            if s is not None and s == me:
                continue
            if _is_folded(p) or (s is not None and s in folded):
                continue
            n += 1
    else:
        n = 5 - len(folded - {me})
    return max(1, min(5, n))


def split_blinds(log):
    blinds = {}
    rest = []
    for idx, a in enumerate(log):
        act = _act(a)
        amt = _amt(a)
        if act in BLIND_ACTS or "blind" in act or act.startswith("post"):
            blinds[a.get("seat")] = amt
            continue
        if not rest and act not in ("fold", "check"):
            if idx == 0 and amt == BB // 2 and not blinds:
                blinds[a.get("seat")] = amt
                continue
            if idx == 1 and amt == BB and len(blinds) == 1:
                blinds[a.get("seat")] = amt
                continue
        rest.append(a)
    return blinds, rest


def _button_seat(gs):
    for k in ("button_seat", "dealer_seat", "button", "dealer"):
        v = gs.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    for p in gs.get("players") or []:
        if not isinstance(p, dict):
            continue
        for k in ("is_button", "button", "is_dealer", "dealer", "dealer_button"):
            if p.get(k) is True:
                return _seat_of(p)
    return None


def get_position(gs, rest):
    me = gs.get("seat_to_act")
    mybet = int(gs.get("your_bet_this_street") or 0)
    players = _live_players(gs)
    seats = sorted(s for s in (_seat_of(p) for p in players) if s is not None)
    btn = _button_seat(gs)
    if btn is not None and me in seats and len(seats) >= 3:
        after = [s for s in seats if s > btn] + [s for s in seats if s <= btn]
        i = after.index(me)
        n = len(after)
        if i == n - 1:
            return "BTN"
        if i == 0:
            return "SB"
        if i == 1:
            return "BB"
        if i == n - 2:
            return "CO"
        if i == n - 3:
            return "MP"
        return "EP"
    if mybet == BB // 2:
        return "SB"
    if mybet == BB:
        return "BB"
    total = len(seats) if len(seats) >= 3 else 6
    before = len({a.get("seat") for a in rest if a.get("seat") != me})
    k = total - 3 - before
    if k <= 0:
        return "BTN"
    if k == 1:
        return "CO"
    if k == 2:
        return "MP"
    return "EP"


def preflop_info(rest, me, cur):
    mx = BB
    raises = limpers = callers = 0
    we_raised = False
    for a in rest:
        act = _act(a)
        amt = _amt(a)
        if act in RAISE_ACTS and amt > mx:
            raises += 1
            mx = amt
            callers = 0
            if a.get("seat") == me:
                we_raised = True
        elif act in CALL_ACTS or act in RAISE_ACTS:
            if raises == 0:
                limpers += 1
            else:
                callers += 1
    if raises == 0 and cur > BB:
        raises = 1 if cur <= 5 * BB else (2 if cur <= 15 * BB else 3)
    return raises, limpers, callers, we_raised


# --------------------------------------------------------------------------
# Action helpers
# --------------------------------------------------------------------------
def _passive(gs):
    if gs.get("can_check"):
        return {"action": "check"}
    return {"action": "fold"}


def _call(gs):
    if int(gs.get("amount_owed") or 0) <= 0 and gs.get("can_check"):
        return {"action": "check"}
    return {"action": "call"}


def _fallback(gs, fb):
    owed = int(gs.get("amount_owed") or 0)
    stack = int(gs.get("your_stack") or 0)
    if fb == "call" and owed > 0 and owed < 0.4 * stack:
        return {"action": "call"}
    return _passive(gs)


def _raise_to(gs, total, allow_all_in, fallback="call"):
    stack = int(gs.get("your_stack") or 0)
    mybet = int(gs.get("your_bet_this_street") or 0)
    max_total = stack + mybet
    mn = int(gs.get("min_raise_to") or 0)
    if stack <= 0:
        return _passive(gs)
    total = int(max(total, mn))
    if total >= max_total or mn > max_total or (max_total - total) < 0.25 * total:
        if allow_all_in:
            return {"action": "all_in"}
        return _fallback(gs, fallback)
    if not allow_all_in and total > 0.45 * max_total:
        return _fallback(gs, fallback)
    return {"action": "raise", "amount": total}


def _sanitize(gs, act):
    can_check = bool(gs.get("can_check"))
    owed = int(gs.get("amount_owed") or 0)
    stack = int(gs.get("your_stack") or 0)
    mybet = int(gs.get("your_bet_this_street") or 0)
    a = act.get("action")
    if a == "fold":
        return {"action": "check"} if can_check else act
    if a == "check":
        return act if can_check else {"action": "fold"}
    if a == "call":
        if owed <= 0:
            return {"action": "check"} if can_check else {"action": "call"}
        return act
    if a == "raise":
        amt = int(act.get("amount", 0))
        mn = int(gs.get("min_raise_to") or 0)
        max_total = stack + mybet
        amt = max(amt, mn)
        if amt >= max_total:
            return {"action": "all_in"}
        return {"action": "raise", "amount": amt}
    if a == "all_in":
        return act
    return _passive(gs)


# --------------------------------------------------------------------------
# Preflop strategy
# --------------------------------------------------------------------------
def preflop(gs, st):
    me = gs.get("seat_to_act")
    hole = [_norm_card(c) for c in gs.get("your_cards") or []]
    key = hand_key(hole)
    stack = int(gs.get("your_stack") or 0)
    mybet = int(gs.get("your_bet_this_street") or 0)
    cur = int(gs.get("current_bet") or 0)
    owed = int(gs.get("amount_owed") or 0)
    eff_total = stack + mybet

    _, rest = split_blinds(_log(gs))
    if "pos" not in st:
        st["pos"] = get_position(gs, rest)
    pos = st["pos"]
    raises, limpers, callers, we_raised = preflop_info(rest, me, cur)
    premium = key in PREMIUM

    def do_raise(total, allow):
        r = _raise_to(gs, total, allow, fallback="fold")
        if r["action"] in ("raise", "all_in"):
            st["pfr"] = True
        return r

    def do_call():
        st["pfr"] = False
        return _call(gs)

    # Short stack: push/fold
    if eff_total <= 12 * BB:
        if raises == 0:
            rng = SHOVE_EP if pos in ("EP", "MP") else SHOVE_LATE
            if key in rng:
                st["pfr"] = True
                return {"action": "all_in"}
            return _passive(gs)
        if key in SHOVE_CALL:
            return {"action": "all_in"}
        return _passive(gs)

    # Unopened pot (possibly limped)
    if raises == 0:
        if pos == "BB":
            if limpers > 0 and key in ISO:
                return do_raise((4 + limpers) * BB, premium)
            return _passive(gs)
        rng = OPEN.get(pos, OPEN["MP"])
        if limpers > 0:
            rng = rng & ISO
        if key in rng:
            base = 3 * BB if pos == "SB" else 2.5 * BB
            return do_raise(base + limpers * BB, premium)
        return _passive(gs)

    # Facing a single raise
    if raises == 1:
        if cur >= 0.3 * eff_total:
            if premium:
                return {"action": "all_in"}
            return _passive(gs)
        three = THREEBET_LATE if pos in ("BTN", "SB", "BB") else THREEBET
        if key in three:
            mult = 3.0 if pos in ("BTN", "CO") else 3.8
            return do_raise(cur * mult + callers * cur, premium)
        is_pair = len(key) == 2
        if key in CALL_RAISE and cur <= 4.5 * BB:
            if not is_pair or RANK_VAL[key[0]] >= 11 or cur <= 0.06 * eff_total:
                return do_call()
        if pos in ("BTN", "CO", "BB") and key in CALL_LATE and cur <= 3.5 * BB:
            if not is_pair or cur <= 0.06 * eff_total:
                return do_call()
        return _passive(gs)

    # Facing a 3-bet
    if raises == 2:
        if key in FOURBET:
            return do_raise(cur * 2.3, True)
        allowed = CALL_3BET if we_raised else COLD_CALL_3BET
        if key in allowed and owed <= 0.15 * eff_total:
            return do_call()
        return _passive(gs)

    # Facing a 4-bet or more
    if key in ("AA", "KK"):
        return {"action": "all_in"}
    if key in ("QQ", "AKs", "AKo") and (eff_total <= 40 * BB or mybet >= 0.33 * eff_total):
        return {"action": "all_in"}
    return _passive(gs)


# --------------------------------------------------------------------------
# Postflop strategy
# --------------------------------------------------------------------------
def is_monster(hole, board, hv, bv, eqn, spr, street):
    if hv <= bv:
        return False
    cat, bcat = hv[0], bv[0]
    hr = sorted((RANK_VAL[c[0]] for c in hole), reverse=True)
    br = [RANK_VAL[c[0]] for c in board]
    pocket = hr[0] == hr[1]
    if cat >= 6:
        return True
    if cat in (4, 5):
        return eqn >= 0.8
    if cat == 3:
        return pocket or eqn >= 0.88
    if cat == 2:
        both = bcat == 0 and not pocket and hr[0] in br and hr[1] in br
        return both and eqn >= (0.85 if street == "river" else 0.8)
    if cat == 1:
        return (pocket and hr[0] >= 12 and hr[0] > max(br) and spr <= 2.5
                and street != "river")
    return False


def postflop(gs, st):
    hole = [_norm_card(c) for c in gs.get("your_cards") or []]
    board = [_norm_card(c) for c in gs.get("community_cards") or []]
    street = str(gs.get("street", "flop")).lower()
    pot = max(int(gs.get("pot") or 0), 1)
    owed = int(gs.get("amount_owed") or 0)
    cur = int(gs.get("current_bet") or 0)
    mybet = int(gs.get("your_bet_this_street") or 0)
    stack = int(gs.get("your_stack") or 0)
    max_total = stack + mybet
    n_opp = count_opponents(gs)

    eq = mc_equity(hole, board, n_opp, budget=0.8)
    eqn = eq ** (1.0 / n_opp)
    hv = evaluate([_tup(c) for c in hole + board])
    bv = evaluate([_tup(c) for c in board])
    fd, oesd = draw_info(hole, board) if street != "river" else (False, False)
    strong_draw = fd or oesd
    spr = stack / float(pot)
    monster = is_monster(hole, board, hv, bv, eqn, spr, street)
    pfr = st.get("pfr", False)

    value_thr = {"flop": 0.72, "turn": 0.76, "river": 0.82}.get(street, 0.76)
    raise_thr = 0.94 if street == "river" else 0.9

    # No bet to us
    if owed <= 0:
        if monster or eqn >= value_thr:
            if monster:
                frac = 0.75
            else:
                frac = {"flop": 0.6, "turn": 0.65, "river": 0.7}.get(street, 0.65)
            size = frac * pot
            if monster and (size >= 0.5 * stack or spr <= 1.5):
                return {"action": "all_in"}
            return _raise_to(gs, mybet + size, monster, fallback="check")
        if strong_draw and n_opp <= 2 and (pfr or n_opp == 1):
            return _raise_to(gs, mybet + 0.55 * pot, False, fallback="check")
        if pfr and street == "flop":
            if n_opp == 1 and eqn >= 0.35:
                return _raise_to(gs, mybet + 0.4 * pot, False, fallback="check")
            if n_opp == 2 and eqn >= 0.6:
                return _raise_to(gs, mybet + 0.5 * pot, False, fallback="check")
        return _passive(gs)

    # Facing a bet
    pot_odds = owed / float(pot + owed)
    large = pot_odds >= 0.29
    risky = (mybet + owed) >= 0.4 * max_total or owed >= stack
    need = (0.45 + 0.6 * pot_odds
            + {"flop": 0.0, "turn": 0.04, "river": 0.07}.get(street, 0.04)
            + (0.05 if large else 0.0)
            + (0.05 if mybet > 0 else 0.0))
    need = min(need, 0.97)

    if monster:
        if owed >= stack:
            return {"action": "call"}
        return _raise_to(gs, 3 * cur, True, fallback="call")

    if risky:
        if eqn >= 0.95 and hv[0] >= 2 and hv > bv:
            return {"action": "call"}
        return _passive(gs)

    if eqn >= raise_thr and n_opp <= 2 and mybet == 0:
        return _raise_to(gs, 3 * cur, False, fallback="call")

    if eqn >= need:
        return {"action": "call"}

    if strong_draw and street != "river" and owed <= 0.2 * stack:
        limit = 0.34 if (fd and oesd) else 0.28
        if pot_odds <= limit:
            return {"action": "call"}

    return _passive(gs)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def _decide(gs):
    hid = str(gs.get("hand_id", ""))
    if hid not in _STATE:
        if len(_STATE) > 50:
            _STATE.clear()
        _STATE[hid] = {}
    st = _STATE[hid]
    if int(gs.get("your_stack") or 0) <= 0:
        return _passive(gs)
    street = str(gs.get("street", "preflop")).lower()
    if street == "preflop" or not gs.get("community_cards"):
        return preflop(gs, st)
    return postflop(gs, st)


def decide(game_state: dict) -> dict:
    try:
        return _sanitize(game_state, _decide(game_state))
    except Exception:
        try:
            if game_state.get("can_check"):
                return {"action": "check"}
        except Exception:
            pass
        return {"action": "fold"}
