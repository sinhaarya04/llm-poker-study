"""
Positional poker bot for the E[X] Showdown engine (6-max NLHE, 50/100).

Philosophy: position is king.
  * Seat position relative to the button sets the opening range:
    very tight under the gun, widening every seat, widest on the button.
  * Steal the blinds from CO / BTN / SB, defend the BB with good odds.
  * Play more pots in position than out of position.
  * Out of position, check and call; lead out only with monsters.
"""

import random
import time

try:
    import eval7  # fast hand evaluator
    _HAS_EVAL7 = True
except Exception:  # pragma: no cover
    eval7 = None
    _HAS_EVAL7 = False

SB_AMT = 50
BB_AMT = 100
RANKS = "23456789TJQKA"
SUITS = "shdc"
RV = {r: i + 2 for i, r in enumerate(RANKS)}

RAISE_ACTS = ("raise", "bet", "all_in", "allin", "all-in", "shove")

# Chen-score opening thresholds per seat (lower = wider).
OPEN_TH = {
    "UTG": 9.0,   # ~9%: 99+, AJs+, KQs, AQo+, KJs/QJs/JTs
    "HJ": 8.0,    # ~16%
    "CO": 7.0,    # ~25%
    "BTN": 4.5,   # ~45%: widest seat at the table
    "SB": 6.0,    # blind steal vs only the BB
    "BB": 9.5,    # raise a limped pot only with strong hands
}

STACK_KEYS = ("stack", "chips", "stack_size", "remaining", "balance")
BET_KEYS = ("bet", "bet_this_street", "current_bet", "street_bet", "committed_this_street")
SEAT_KEYS = ("seat", "seat_id", "seat_number", "seat_index")

_RNG = random.Random()
_HANDS = {}  # hand_id -> {"btn", "seats", "pf_raiser"}
_STATE = {"last_btn": None, "last_hid": None}


# --------------------------------------------------------------------------
# Generic helpers
# --------------------------------------------------------------------------
def _g(d, keys, default=None):
    if not isinstance(d, dict):
        return default
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _num(x, default=0):
    try:
        if isinstance(x, bool):
            return int(x)
        return int(float(x))
    except Exception:
        return default


def _norm(c):
    c = str(c).strip()
    if c[:2] == "10":
        c = "T" + c[2:]
    if len(c) < 2:
        return c
    return c[0].upper() + c[-1].lower()


def _seat_of(p):
    s = _g(p, SEAT_KEYS)
    if s is None:
        return None
    return _num(s, None)


def _prev(seats, s):
    if s in seats:
        i = seats.index(s)
        return seats[(i - 1) % len(seats)]
    lower = [x for x in seats if x < s]
    return lower[-1] if lower else seats[-1]


def _next(seats, s):
    if s in seats:
        i = seats.index(s)
        return seats[(i + 1) % len(seats)]
    higher = [x for x in seats if x > s]
    return higher[0] if higher else seats[0]


# --------------------------------------------------------------------------
# Position inference
# --------------------------------------------------------------------------
def _dealt_seats(gs, players, log, me):
    log_seats = set()
    for a in log:
        s = _num(a.get("seat"), None)
        if s is not None:
            log_seats.add(s)
    seats = set()
    for p in players:
        s = _seat_of(p)
        if s is None:
            continue
        status = str(_g(p, ("status", "state"), "")).lower()
        if status in ("busted", "out", "eliminated", "sitting_out", "sit_out", "empty"):
            if s != me and s not in log_seats:
                continue
        stack = _num(_g(p, STACK_KEYS), 1)
        bet = _num(_g(p, BET_KEYS), 0)
        allin = bool(_g(p, ("all_in", "is_all_in", "allin"), False))
        if stack > 0 or bet > 0 or allin or s in log_seats or s == me:
            seats.add(s)
    seats |= log_seats
    if me is not None:
        seats.add(me)
    return sorted(seats)


def _parse_blinds(log):
    """Return (sb_seat, bb_seat, number_of_blind_entries_at_start_of_log)."""
    sb = bb = None
    k = 0
    for i, a in enumerate(log):
        act = str(a.get("action", "")).lower()
        if "blind" in act or "post" in act or act in ("sb", "bb", "small", "big"):
            seat = _num(a.get("seat"), None)
            if "small" in act or act == "sb":
                sb = seat
            elif "big" in act or act == "bb":
                bb = seat
            elif sb is None:
                sb = seat
            else:
                bb = seat
            k = i + 1
        else:
            break
    if k == 0 and len(log) >= 2:
        a0, a1 = log[0], log[1]
        act0 = str(a0.get("action", "")).lower()
        if (_num(a0.get("amount"), -1) == SB_AMT and _num(a1.get("amount"), -1) == BB_AMT
                and act0 not in ("fold", "check")):
            sb, bb, k = _num(a0.get("seat"), None), _num(a1.get("seat"), None), 2
    return sb, bb, k


def _find_button(gs, seats, players, log, me, street):
    n = len(seats)
    # 1. Explicit table-level key.
    for k in ("button", "button_seat", "dealer", "dealer_seat", "btn", "dealer_position",
              "button_position"):
        v = gs.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v in seats:
            return v
    # 2. Flags / position names on players.
    sb_seat = bb_seat = None
    for p in players:
        s = _seat_of(p)
        if s is None:
            continue
        for k in ("is_button", "button", "is_dealer", "dealer", "is_btn", "btn"):
            if p.get(k) is True:
                return s
        pos = str(_g(p, ("position", "pos", "position_name"), "")).upper()
        if pos in ("BTN", "BUTTON", "D", "DEALER", "BU"):
            return s
        if pos in ("SB", "SMALL_BLIND", "SMALL BLIND"):
            sb_seat = s
        elif pos in ("BB", "BIG_BLIND", "BIG BLIND"):
            bb_seat = s
    # 3. Blind posts in the action log.
    lsb, lbb, k = _parse_blinds(log)
    sb_seat = sb_seat if sb_seat is not None else lsb
    bb_seat = bb_seat if bb_seat is not None else lbb
    # 4. Bet amounts on players preflop (unique 50 = small blind).
    if sb_seat is None and bb_seat is None and street == "preflop":
        fifty = [_seat_of(p) for p in players if _num(_g(p, BET_KEYS), 0) == SB_AMT]
        if len(fifty) == 1 and fifty[0] is not None:
            sb_seat = fifty[0]
    if n == 2:
        if sb_seat is not None and sb_seat in seats:
            return sb_seat
        if bb_seat is not None and bb_seat in seats:
            return [s for s in seats if s != bb_seat][0]
    else:
        if sb_seat is not None:
            return _prev(seats, sb_seat)
        if bb_seat is not None:
            return _prev(seats, _prev(seats, bb_seat))
    # 5. Action order: first voluntary preflop actor is UTG (or BTN heads-up).
    vol = log[k:]
    first = None
    if vol:
        first = _num(vol[0].get("seat"), None)
    elif street == "preflop":
        first = me
    if first is not None:
        if n == 2:
            return first if first in seats else seats[0]
        return _prev(seats, _prev(seats, _prev(seats, first)))
    # 6. Button moves one seat each hand.
    if _STATE["last_btn"] is not None:
        return _next(seats, _STATE["last_btn"])
    return seats[-1]


def _context(gs):
    me = _num(gs.get("seat_to_act"), None)
    hid = str(gs.get("hand_id"))
    street = str(gs.get("street", "preflop")).lower()
    log = [a for a in (gs.get("action_log") or []) if isinstance(a, dict)]
    players = [p for p in (gs.get("players") or []) if isinstance(p, dict)]

    stacks, bets, folded = {}, {}, set()
    for p in players:
        s = _seat_of(p)
        if s is None:
            continue
        st = _g(p, STACK_KEYS)
        stacks[s] = _num(st, None) if st is not None else None
        bets[s] = _num(_g(p, BET_KEYS), 0)
        status = str(_g(p, ("status", "state"), "")).lower()
        if p.get("folded") is True or p.get("has_folded") is True or p.get("is_folded") is True \
                or status == "folded":
            folded.add(s)
    for a in log:
        if str(a.get("action", "")).lower() == "fold":
            s = _num(a.get("seat"), None)
            if s is not None:
                folded.add(s)

    seats = _dealt_seats(gs, players, log, me)
    entry = _HANDS.get(hid)
    if entry is not None:
        seats = sorted(set(seats) | set(entry["seats"]))
        btn = entry["btn"] if entry["btn"] in seats else _find_button(gs, seats, players, log, me, street)
    else:
        if len(_HANDS) > 64:
            _HANDS.clear()
        btn = _find_button(gs, seats, players, log, me, street)
        entry = {"btn": btn, "seats": list(seats), "pf_raiser": None}
        _HANDS[hid] = entry
    entry["seats"] = list(seats)
    entry["btn"] = btn
    _STATE["last_btn"], _STATE["last_hid"] = btn, hid

    n = len(seats)
    bi = seats.index(btn) if btn in seats else n - 1

    def order(s):  # postflop acting order: 0 acts first, n-1 (button) acts last
        if s not in seats:
            return -1
        return (seats.index(s) - bi - 1) % n

    def label_of(s):
        if s not in seats:
            return "UTG"
        d = (bi - seats.index(s)) % n  # 0 = button, 1 = cutoff, ...
        if n == 2:
            return "BTN" if d == 0 else "BB"
        if d == 0:
            return "BTN"
        if d == n - 1:
            return "SB"
        if d == n - 2:
            return "BB"
        if d == 1:
            return "CO"
        if d == 2:
            return "HJ"
        return "UTG"

    live_opps = [s for s in seats if s != me and s not in folded]
    actors = [s for s in live_opps if stacks.get(s) is None or stacks.get(s, 1) > 0]
    my_order = order(me)
    ip = all(my_order > order(s) for s in actors)

    my_total = _num(gs.get("your_stack"), 0) + _num(gs.get("your_bet_this_street"), 0)
    opp_totals = [stacks[s] + bets.get(s, 0) for s in live_opps if stacks.get(s) is not None]
    eff = min(my_total, max(opp_totals)) if opp_totals else my_total

    ctx = {
        "me": me, "hid": hid, "seats": seats, "n": n, "btn": btn,
        "order": order, "label_of": label_of, "label": label_of(me),
        "live_opps": live_opps, "actors": actors, "ip": ip,
        "opps": max(1, len(live_opps)), "eff": eff, "entry": entry,
        "raises": 0, "raiser": None, "limpers": 0, "callers": 0,
    }

    if street == "preflop":
        _, _, k = _parse_blinds(log)
        level = BB_AMT
        raises = limpers = callers = 0
        raiser = None
        for a in log[k:]:
            act = str(a.get("action", "")).lower()
            seat = _num(a.get("seat"), None)
            amt = _num(a.get("amount"), 0)
            if act in RAISE_ACTS and (amt > level or (amt == 0 and act != "bet")):
                raises += 1
                level = max(level, amt)
                raiser = seat
                callers = 0
            elif act == "call" or act in RAISE_ACTS:
                if raises == 0:
                    limpers += 1
                else:
                    callers += 1
        cb = _num(gs.get("current_bet"), 0)
        if cb > BB_AMT and raises == 0:
            raises = 1
            others = [(bets.get(s, 0), s) for s in live_opps]
            raiser = max(others)[1] if others else None
        ctx.update(raises=raises, raiser=raiser, limpers=limpers, callers=callers)
        if raises > 0:
            entry["pf_raiser"] = raiser
    return ctx


# --------------------------------------------------------------------------
# Hand strength
# --------------------------------------------------------------------------
def _chen(hi, lo, suited):
    base = {14: 10.0, 13: 8.0, 12: 7.0, 11: 6.0}.get(hi, hi / 2.0)
    if hi == lo:
        return max(base * 2.0, 5.0)
    s = base
    if suited:
        s += 2.0
    gap = hi - lo - 1
    s -= {0: 0.0, 1: 1.0, 2: 2.0, 3: 4.0}.get(gap, 5.0)
    if gap <= 1 and hi < 12:
        s += 1.0
    return s


def _straight_high(rs):
    u = sorted(set(rs), reverse=True)
    if 14 in u:
        u.append(1)
    run = 1
    for i in range(1, len(u)):
        if u[i] == u[i - 1] - 1:
            run += 1
            if run >= 5:
                return u[i] + 4
        else:
            run = 1
    return None


def _eval_py(cards):
    """Pure-python 7-card evaluator; returns a tuple, higher is better."""
    ranks = sorted((c[0] for c in cards), reverse=True)
    counts = {}
    for r in ranks:
        counts[r] = counts.get(r, 0) + 1
    by_suit = {}
    for r, s in cards:
        by_suit.setdefault(s, []).append(r)
    flush = None
    for rs in by_suit.values():
        if len(rs) >= 5:
            flush = sorted(rs, reverse=True)
    if flush:
        sf = _straight_high(flush)
        if sf:
            return (8, sf)
    groups = sorted(counts.items(), key=lambda x: (x[1], x[0]), reverse=True)
    top, topc = groups[0]
    if topc == 4:
        kick = max([r for r in ranks if r != top] or [0])
        return (7, top, kick)
    if topc == 3 and len(groups) > 1 and groups[1][1] >= 2:
        return (6, top, groups[1][0])
    if flush:
        return (5,) + tuple(flush[:5])
    st = _straight_high(ranks)
    if st:
        return (4, st)
    if topc == 3:
        kick = [r for r in ranks if r != top][:2]
        return (3, top) + tuple(kick)
    if topc == 2 and len(groups) > 1 and groups[1][1] == 2:
        p1, p2 = top, groups[1][0]
        kick = max([r for r in ranks if r not in (p1, p2)] or [0])
        return (2, p1, p2, kick)
    if topc == 2:
        kick = [r for r in ranks if r != top][:3]
        return (1, top) + tuple(kick)
    return (0,) + tuple(ranks[:5])


def _equity(hole, board, opps, budget):
    opps = max(1, min(opps, 5))
    known = hole + board
    if len(set(known)) != len(known) or len(hole) != 2:
        return 0.5
    deck = [r + s for r in RANKS for s in SUITS if (r + s) not in known]
    need = 5 - len(board)
    draw_n = need + 2 * opps
    if draw_n > len(deck) or need < 0:
        return 0.5

    H = None
    if _HAS_EVAL7:
        try:
            H = [eval7.Card(c) for c in hole]
            B = [eval7.Card(c) for c in board]
            D = [eval7.Card(c) for c in deck]
            ev = eval7.evaluate
            max_it = 6000
        except Exception:
            H = None
    if H is None:
        H = [(RV[c[0]], c[1]) for c in hole]
        B = [(RV[c[0]], c[1]) for c in board]
        D = [(RV[c[0]], c[1]) for c in deck]
        ev = _eval_py
        max_it = 2000

    t0 = time.time()
    wins = 0.0
    it = 0
    sample = _RNG.sample
    while it < max_it:
        if (it & 31) == 0 and it > 0 and time.time() - t0 > budget:
            break
        dr = sample(D, draw_n)
        bd = B + dr[:need]
        mine = ev(H + bd)
        win = True
        ties = 1
        for j in range(opps):
            o = ev(dr[need + 2 * j: need + 2 * j + 2] + bd)
            if o > mine:
                win = False
                break
            if o == mine:
                ties += 1
        if win:
            wins += 1.0 / ties
        it += 1
    return wins / it if it else 0.5


# --------------------------------------------------------------------------
# Action builders
# --------------------------------------------------------------------------
def _passive(gs):
    if gs.get("can_check"):
        return {"action": "check"}
    return {"action": "fold"}


def _call(gs):
    owed = _num(gs.get("amount_owed"), 0)
    stack = _num(gs.get("your_stack"), 0)
    if owed <= 0:
        return {"action": "check"} if gs.get("can_check") else {"action": "call"}
    if owed >= stack:
        return {"action": "all_in"}
    return {"action": "call"}


def _raise_to(gs, target):
    stack = _num(gs.get("your_stack"), 0)
    mybet = _num(gs.get("your_bet_this_street"), 0)
    owed = _num(gs.get("amount_owed"), 0)
    total = stack + mybet
    mr = _num(gs.get("min_raise_to"), 0)
    if stack <= 0:
        return _call(gs)
    if stack <= owed:
        return {"action": "all_in"}
    target = int(max(target, mr))
    if mr > total or target >= 0.9 * total:
        return {"action": "all_in"}
    return {"action": "raise", "amount": target}


def _bet_pot(gs, frac):
    pot = max(_num(gs.get("pot"), 0), BB_AMT)
    cb = _num(gs.get("current_bet"), 0)
    owed = _num(gs.get("amount_owed"), 0)
    return _raise_to(gs, cb + frac * (pot + owed))


def _sanitize(gs, act):
    a = act.get("action") if isinstance(act, dict) else None
    can_check = bool(gs.get("can_check"))
    owed = _num(gs.get("amount_owed"), 0)
    stack = _num(gs.get("your_stack"), 0)
    if a == "check":
        if can_check:
            return {"action": "check"}
        return {"action": "fold"} if owed > 0 else {"action": "call"}
    if a == "fold":
        return {"action": "check"} if can_check else {"action": "fold"}
    if a == "call":
        return _call(gs)
    if a == "raise":
        mybet = _num(gs.get("your_bet_this_street"), 0)
        total = stack + mybet
        mr = _num(gs.get("min_raise_to"), 0)
        amt = _num(act.get("amount"), mr)
        if stack <= 0:
            return _call(gs)
        if amt >= total or mr > total:
            return {"action": "all_in"}
        if amt < mr:
            amt = mr
        return {"action": "raise", "amount": int(amt)}
    if a == "all_in":
        if stack <= 0:
            return _call(gs)
        return {"action": "all_in"}
    return _passive(gs)


# --------------------------------------------------------------------------
# Preflop: position-driven ranges
# --------------------------------------------------------------------------
def _preflop(gs, ctx, hole):
    if len(hole) < 2:
        return _passive(gs)
    r1, r2 = RV.get(hole[0][0], 2), RV.get(hole[1][0], 2)
    hi, lo = max(r1, r2), min(r1, r2)
    suited = hole[0][1] == hole[1][1]
    pair = hi == lo
    score = _chen(hi, lo, suited)
    monster = (pair and hi >= 12) or (hi == 14 and lo == 13)
    strong = monster or (pair and hi >= 10) or (hi == 14 and lo == 12) \
        or (hi == 14 and lo == 11 and suited) or (hi == 13 and lo == 12 and suited)

    me = ctx["me"]
    label = ctx["label"]
    entry = ctx["entry"]
    owed = _num(gs.get("amount_owed"), 0)
    cb = _num(gs.get("current_bet"), 0)
    stack = _num(gs.get("your_stack"), 0)
    mybet = _num(gs.get("your_bet_this_street"), 0)
    total = max(stack + mybet, 1)
    eff_bb = ctx["eff"] / float(BB_AMT)
    raises, raiser = ctx["raises"], ctx["raiser"]
    limpers, callers = ctx["limpers"], ctx["callers"]
    can_check = bool(gs.get("can_check"))
    rnd = _RNG.random()

    th = OPEN_TH.get(label, 9.0)
    if ctx["n"] == 2 and label == "BTN":
        th = 3.5  # heads-up button: open almost everything

    def aggress(action):
        if action.get("action") in ("raise", "all_in"):
            entry["pf_raiser"] = me
        return action

    # ---------------- Unopened pot ----------------
    if raises == 0:
        if label == "BB":
            if monster or score >= th:
                return aggress(_raise_to(gs, BB_AMT * (3.5 + limpers)))
            return {"action": "check"} if can_check else _call(gs)

        if eff_bb <= 12:  # push/fold, wider the later we sit
            if monster or score >= th - 1.0:
                return aggress({"action": "all_in"})
            if label == "SB" and limpers == 0 and score >= 4.0 and owed <= SB_AMT:
                return _call(gs)
            return _passive(gs)

        if limpers == 0:
            if score >= th:
                size = 3.0 if label == "SB" else (2.2 if label == "BTN" else 2.5)
                return aggress(_raise_to(gs, BB_AMT * size))
            if label == "SB" and score >= 4.0:
                return _call(gs)  # OOP: complete rather than bloat the pot
            return _passive(gs)

        late = label in ("CO", "BTN")
        iso_th = th + (0.5 if late else 1.5)
        if score >= iso_th or monster:
            extra = 1.0 if label == "SB" else 0.0
            return aggress(_raise_to(gs, BB_AMT * (3.5 + limpers + extra)))
        if late and (score >= th - 0.5 or (pair and eff_bb >= 25)):
            return _call(gs)  # overlimp and play the pot in position
        if label == "SB" and score >= 5.0:
            return _call(gs)
        return _passive(gs)

    order = ctx["order"]
    r_label = ctx["label_of"](raiser) if raiser is not None else "UTG"
    r_late = r_label in ("CO", "BTN", "SB")
    ip = raiser is not None and order(me) > order(raiser)
    cb_bb = cb / float(BB_AMT)

    # ---------------- Facing a single raise ----------------
    if raises == 1:
        if eff_bb <= 15 or owed >= 0.4 * total:
            if monster or (strong and (r_late or eff_bb <= 15)) or (eff_bb <= 10 and score >= 8):
                return aggress({"action": "all_in"})
            return _passive(gs)

        three_th = 10.0 if r_late else 11.5
        if label in ("SB", "BB") and r_label == "BTN":
            three_th = 9.5
        three_th += callers * 1.0 + max(0.0, cb_bb - 4.0) * 0.3

        if label == "BB":
            call_th = 4.0 if ip else (4.5 if r_late else 6.5)
        elif label == "SB":
            call_th = 9.0  # out of position: 3-bet or fold, rarely flat
        elif ip:
            call_th = 6.0 if r_late else 7.5
        else:
            call_th = 9.0
        call_th += max(0.0, cb_bb - 2.5) * 0.7
        if ip or label == "BB":
            call_th -= 0.5 * callers

        if monster or score >= three_th:
            mult = 3.0 if ip else 3.8
            return aggress(_raise_to(gs, cb * mult + callers * cb))

        light = suited and ((hi == 14 and lo <= 5) or (hi - lo == 1 and lo >= 6))
        if light and r_late and callers == 0 and (ip or label in ("SB", "BB")):
            if rnd < (0.35 if ip else 0.2):
                mult = 3.0 if ip else 3.8
                return aggress(_raise_to(gs, cb * mult))

        if pair and (ip or label == "BB") and owed * 15 <= ctx["eff"]:
            return _call(gs)  # set-mine with position / closing odds
        if score >= call_th:
            return _call(gs)
        return _passive(gs)

    # ---------------- Facing a 3-bet or more ----------------
    i_opened_late = entry.get("pf_raiser") == me or mybet > BB_AMT
    if monster:
        if raises == 2 or (pair and hi >= 13):
            target = cb * 2.3
            if target >= 0.4 * total or eff_bb <= 40:
                return aggress({"action": "all_in"})
            return aggress(_raise_to(gs, target))
        if owed <= 0.3 * total:
            return _call(gs)
        return _passive(gs)
    if strong and owed <= 0.12 * total and (ip or (i_opened_late and label in ("CO", "BTN"))):
        return _call(gs)
    if ip and i_opened_late and label in ("CO", "BTN") and score >= 9 and owed <= 0.1 * total:
        return _call(gs)
    if pair and ip and owed * 20 <= ctx["eff"]:
        return _call(gs)
    return _passive(gs)


# --------------------------------------------------------------------------
# Postflop: position first, equity second
# --------------------------------------------------------------------------
def _postflop(gs, ctx, hole, board, start):
    street = str(gs.get("street", "flop")).lower()
    opps = ctx["opps"]
    ip = ctx["ip"]
    me = ctx["me"]
    aggressor = ctx["entry"].get("pf_raiser") == me

    budget = max(0.1, min(0.7, 1.4 - (time.time() - start)))
    equity = _equity(hole, board, opps, budget)
    eq1 = equity ** (1.0 / opps) if opps > 1 else equity  # heads-up-equivalent strength

    pot = max(_num(gs.get("pot"), 0), 1)
    owed = _num(gs.get("amount_owed"), 0)
    stack = _num(gs.get("your_stack"), 0)
    mybet = _num(gs.get("your_bet_this_street"), 0)
    rnd = _RNG.random()

    value_th = {"flop": 0.75, "turn": 0.78, "river": 0.80}.get(street, 0.78)

    # ---------------- Checked to us / first to act ----------------
    if owed <= 0:
        if ip:
            if eq1 >= value_th:
                return _bet_pot(gs, 0.75 if street == "river" else 0.6)
            if opps == 1:
                if street != "river":
                    stab = 0.65 if aggressor else 0.45
                    if street == "turn":
                        stab -= 0.15
                    if eq1 >= 0.5 or (eq1 >= 0.3 and rnd < stab) or rnd < stab * 0.4:
                        return _bet_pot(gs, 0.5)  # use position to take it down
                else:
                    if eq1 >= 0.65:
                        return _bet_pot(gs, 0.5)  # thin value in position
                    if eq1 < 0.25 and rnd < 0.25:
                        return _bet_pot(gs, 0.6)  # positional river bluff
            elif opps == 2 and street == "flop" and aggressor and eq1 >= 0.6:
                return _bet_pot(gs, 0.5)
            return {"action": "check"}
        # Out of position: check by default, lead only with monsters.
        if opps == 1 and eq1 >= 0.9 and (street == "river" or rnd < 0.3):
            return _bet_pot(gs, 0.6)
        if aggressor and street == "flop" and opps == 1 and eq1 >= 0.82 and rnd < 0.3:
            return _bet_pot(gs, 0.5)
        return {"action": "check"}

    # ---------------- Facing a bet ----------------
    po = owed / float(pot + owed)
    bet_frac = owed / float(max(pot - owed, BB_AMT))
    pen = {"flop": 0.04, "turn": 0.07, "river": 0.10}.get(street, 0.07) + 0.06 * min(bet_frac, 2.0)
    adj1 = eq1 - pen + (0.03 if ip else -0.03)  # position helps realise equity
    adj = max(adj1, 0.0) ** opps

    raise_th = 0.86 if ip else 0.88
    if street == "river":
        raise_th += 0.03
    if mybet > 0:
        raise_th = max(raise_th, 0.93)  # we've already put money in; don't spew

    if adj1 >= raise_th:
        if owed >= 0.5 * stack:
            return {"action": "all_in"}
        return _bet_pot(gs, 0.8)
    if owed >= stack:
        return {"action": "all_in"} if adj >= po + 0.05 else {"action": "fold"}
    if adj >= po:
        return _call(gs)
    if ip and opps == 1 and street == "flop" and eq1 >= 0.42 and bet_frac <= 0.8:
        return _call(gs)  # float in position, take it away later
    if owed <= 0.1 * pot and eq1 >= 0.3:
        return _call(gs)
    return {"action": "fold"}


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def _decide(gs):
    start = time.time()
    hole = [_norm(c) for c in (gs.get("your_cards") or [])]
    board = [_norm(c) for c in (gs.get("community_cards") or [])]
    street = str(gs.get("street", "preflop")).lower()
    ctx = _context(gs)
    if street == "preflop" or not board:
        act = _preflop(gs, ctx, hole)
    else:
        act = _postflop(gs, ctx, hole, board, start)
    return _sanitize(gs, act)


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
