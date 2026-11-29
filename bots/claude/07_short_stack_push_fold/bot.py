"""E[X] Showdown push/fold bot for a short-stack tournament player.

Pre-flop:  fold or go all-in, based on Chen score, position and effective stack.
           When stacks are deep (more than 25bb), open with a small raise and
           go all-in only with premium hands.
Post-flop: bet or go all-in with strong hands, bet or commit with draws when the
           price is right, otherwise check or fold.
"""

import math
from collections import Counter

RANK_VALUES = {r: i for i, r in enumerate("23456789TJQKA", start=2)}
BIG_BLIND = 100

# Chen-score thresholds for an open shove, indexed by players still to act (1..5),
# for an effective stack of 10bb or less. Deeper stacks add DEPTH_ADJ.
SHOVE_THR = {1: 4, 2: 5, 3: 6, 4: 7, 5: 8}
# Chen-score thresholds for a small open raise when stacks are deep (more than 25bb).
OPEN_THR = {1: 6, 2: 7, 3: 8, 4: 9, 5: 10}

BLIND_WORDS = ("blind", "post", "ante", "sb", "bb")
AGGRESSIVE = ("raise", "all_in", "allin", "all-in", "bet")


# --------------------------------------------------------------------------- #
# Utilities
# --------------------------------------------------------------------------- #
def _num(x, default=0):
    try:
        return int(x)
    except (TypeError, ValueError):
        try:
            return int(float(x))
        except (TypeError, ValueError):
            return default


def _get(d, keys, default=None):
    if not isinstance(d, dict):
        return default
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _parse_card(card):
    s = str(card).strip()
    if len(s) < 2:
        return None
    r, su = s[:-1].upper(), s[-1].lower()
    if r == "10":
        r = "T"
    v = RANK_VALUES.get(r)
    if v is None:
        return None
    return v, su


def _parse_cards(cards):
    out = []
    for c in cards or []:
        p = _parse_card(c)
        if p is not None:
            out.append(p)
    return out


def _act(name):
    return str(name or "").strip().lower()


def _is_blind_post(action):
    a = _act(action)
    if a in ("fold", "check", "call", "raise", "bet", "all_in", "allin", "all-in"):
        return False
    return any(w in a for w in BLIND_WORDS)


# --------------------------------------------------------------------------- #
# Hand strength
# --------------------------------------------------------------------------- #
def chen_score(hole):
    (r1, s1), (r2, s2) = sorted(hole, reverse=True)
    base = {14: 10.0, 13: 8.0, 12: 7.0, 11: 6.0}
    score = base.get(r1, r1 / 2.0)
    if r1 == r2:
        score = max(5.0, score * 2)
    else:
        if s1 == s2:
            score += 2
        gap = r1 - r2 - 1
        score -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
        if gap <= 1 and r1 < 12:
            score += 1
    return math.ceil(score)


def _has_straight(ranks):
    u = set(ranks)
    if 14 in u:
        u.add(1)
    run = 0
    for v in range(1, 15):
        if v in u:
            run += 1
            if run >= 5:
                return True
        else:
            run = 0
    return False


def category(cards):
    """0 high card, 1 pair, 2 two pair, 3 trips, 4 straight, 5 flush,
    6 full house, 7 quads, 8 straight flush."""
    if not cards:
        return 0
    ranks = [r for r, _ in cards]
    counts = sorted(Counter(ranks).values(), reverse=True)
    flush_suit = None
    for s, c in Counter(s for _, s in cards).items():
        if c >= 5:
            flush_suit = s
    if flush_suit and _has_straight([r for r, s in cards if s == flush_suit]):
        return 8
    if counts[0] >= 4:
        return 7
    if counts[0] >= 3 and len(counts) > 1 and counts[1] >= 2:
        return 6
    if flush_suit:
        return 5
    if _has_straight(ranks):
        return 4
    if counts[0] >= 3:
        return 3
    if counts[0] >= 2 and len(counts) > 1 and counts[1] >= 2:
        return 2
    if counts[0] >= 2:
        return 1
    return 0


def _flush_draw(hole, board):
    if len(board) not in (3, 4):
        return False
    allc = hole + board
    for s, c in Counter(su for _, su in allc).items():
        if c == 4 and any(hs == s for _, hs in hole):
            return True
    return False


def _oesd(hole, board):
    if len(board) not in (3, 4):
        return False
    u = set(r for r, _ in hole + board)
    if 14 in u:
        u.add(1)
    hole_ranks = set(r for r, _ in hole)
    if 14 in hole_ranks:
        hole_ranks.add(1)
    for v in range(2, 11):  # window v..v+3, needs v-1 >= 1 and v+4 <= 14
        window = set(range(v, v + 4))
        if window <= u and (window & hole_ranks):
            return True
    return False


def classify_postflop(hole, board):
    """Return (level, draw) where level: 3 strong, 2 good, 1 weak pair, 0 nothing;
    draw: 0 none, 1 draw, 2 strong draw."""
    my_cat = category(hole + board)
    board_cat = category(board)
    hr = sorted((r for r, _ in hole), reverse=True)
    br = [r for r, _ in board]
    board_max = max(br) if br else 0
    pocket_pair = hr[0] == hr[1]
    level = 0

    if my_cat >= 4 and my_cat > board_cat:
        level = 3
    elif my_cat == 3 and board_cat < 3:
        level = 3  # set or trips using a hole card
    elif my_cat == 2:
        if board_cat == 0:
            level = 3  # both hole cards paired the board
        elif board_cat == 1:
            if (pocket_pair and hr[0] > board_max) or board_max in hr:
                level = 2
            elif any(r in br for r in hr) or pocket_pair:
                level = 1
    elif my_cat == 1 and board_cat == 0:
        if pocket_pair and hr[0] > board_max:
            level = 2  # overpair
        elif board_max in hr:
            kicker = hr[1] if hr[0] == board_max else hr[0]
            level = 2 if (kicker >= 10 or board_max == 14) else 1
        else:
            level = 1
    elif my_cat > board_cat:
        level = 1

    draw = 0
    if len(board) < 5 and level < 3:
        fd = _flush_draw(hole, board)
        sd = _oesd(hole, board)
        overs = all(r > board_max for r in hr)
        if (fd and sd) or (fd and (overs or level >= 1)):
            draw = 2
        elif fd or sd:
            draw = 1
    return level, draw


# --------------------------------------------------------------------------- #
# Table reading
# --------------------------------------------------------------------------- #
def read_table(gs):
    me = _num(gs.get("seat_to_act"), -1)
    log = gs.get("action_log") or []
    folded_seats = set()
    acted = set()
    raisers = 0
    limpers = 0
    callers_after_raise = 0
    for e in log:
        if not isinstance(e, dict):
            continue
        seat = _num(e.get("seat"), -999)
        a = _act(e.get("action"))
        if _is_blind_post(a):
            continue
        acted.add(seat)
        if a == "fold":
            folded_seats.add(seat)
        elif a in AGGRESSIVE:
            raisers += 1
        elif a == "call":
            if raisers == 0:
                limpers += 1
            else:
                callers_after_raise += 1

    my_total = _num(gs.get("your_stack")) + _num(gs.get("your_bet_this_street"))
    opp_totals = []
    behind = 0
    seen_players = False
    players = gs.get("players") or []
    for idx, p in enumerate(players):
        if not isinstance(p, dict):
            continue
        seat = _num(_get(p, ("seat", "seat_id", "id", "index"), idx), idx)
        if seat == me:
            continue
        seen_players = True
        folded = seat in folded_seats
        v = _get(p, ("folded", "is_folded", "has_folded"))
        if v is not None:
            folded = folded or bool(v)
        st = _act(_get(p, ("status", "state"), ""))
        if st in ("folded", "out", "busted", "eliminated", "sitting_out", "inactive"):
            folded = True
        stack_raw = _get(p, ("stack", "chips", "remaining"))
        stack = _num(stack_raw, 0) if stack_raw is not None else None
        bet = _num(_get(p, ("bet", "bet_this_street", "current_bet", "committed"), 0))
        if folded:
            continue
        if stack is not None and stack <= 0 and bet <= 0:
            continue  # busted
        opp_totals.append((stack if stack is not None else my_total) + bet)
        can_act = stack is None or stack > 0
        if can_act and seat not in acted:
            behind += 1

    if not seen_players:
        behind = max(0, 5 - len(acted - {me}))
    eff = min(my_total, max(opp_totals)) if opp_totals else my_total
    return {
        "eff": max(eff, 1),
        "behind": behind,
        "raisers": raisers,
        "limpers": limpers,
        "callers": callers_after_raise,
    }


# --------------------------------------------------------------------------- #
# Action helpers
# --------------------------------------------------------------------------- #
def _passive(gs):
    return {"action": "check"} if gs.get("can_check") else {"action": "fold"}


def _raise_to(gs, target):
    stack = _num(gs.get("your_stack"))
    mybet = _num(gs.get("your_bet_this_street"))
    max_total = stack + mybet
    min_to = _num(gs.get("min_raise_to"))
    target = int(max(target, min_to))
    if target >= max_total * 0.85 or min_to >= max_total:
        return {"action": "all_in"}
    return {"action": "raise", "amount": target}


# --------------------------------------------------------------------------- #
# Pre-flop
# --------------------------------------------------------------------------- #
def preflop(gs, hole):
    t = read_table(gs)
    score = chen_score(hole)
    r1, r2 = sorted((r for r, _ in hole), reverse=True)
    pair = r1 == r2
    ak = (r1, r2) == (14, 13)
    premium = (pair and r1 >= 11) or ak
    monster = (pair and r1 >= 12) or ak

    stack = _num(gs.get("your_stack"))
    my_total = stack + _num(gs.get("your_bet_this_street"))
    owed = _num(gs.get("amount_owed"))
    cb = _num(gs.get("current_bet"))
    pot = max(_num(gs.get("pot")), 1)
    eff_bb = t["eff"] / float(BIG_BLIND)
    raised = cb > BIG_BLIND or t["raisers"] > 0

    if not raised:
        behind = min(max(t["behind"], 1), 5)
        limpers = t["limpers"]
        if eff_bb <= 25:
            if eff_bb <= 10:
                adj = 0
            elif eff_bb <= 15:
                adj = 1
            elif eff_bb <= 20:
                adj = 2
            else:
                adj = 3
            if score >= SHOVE_THR[behind] + adj + limpers:
                return {"action": "all_in"}
            return _passive(gs)
        if premium or score >= OPEN_THR[behind] + limpers:
            target = (300 if behind >= 3 else 250) + limpers * BIG_BLIND
            return _raise_to(gs, target)
        return _passive(gs)

    # Facing a raise or an all-in.
    aggr = max(t["raisers"], 1)
    callers = t["callers"]
    commit = eff_bb <= 25 or cb >= 0.35 * my_total or owed >= 0.35 * stack
    if commit:
        face_bb = min(cb, my_total) / float(BIG_BLIND)
        if face_bb <= 8:
            thr = 7
        elif face_bb <= 12:
            thr = 8
        elif face_bb <= 20:
            thr = 9
        elif face_bb <= 35:
            thr = 10
        else:
            thr = 11
        thr += (aggr - 1) + callers
        if owed / float(pot + owed) < 0.3:
            thr -= 1
        if score >= thr or (premium and aggr + callers <= 2) or monster:
            return {"action": "call"} if owed >= stack else {"action": "all_in"}
        return _passive(gs)

    # Deep stacks, facing a small raise.
    if monster or (premium and aggr <= 1):
        return {"action": "all_in"}
    if aggr <= 1 and owed <= 4 * BIG_BLIND:
        if score >= 10 or (pair and owed <= 0.06 * stack):
            return {"action": "call"}
    return _passive(gs)


# --------------------------------------------------------------------------- #
# Post-flop
# --------------------------------------------------------------------------- #
def postflop(gs, hole, board):
    level, draw = classify_postflop(hole, board)
    stack = _num(gs.get("your_stack"))
    owed = _num(gs.get("amount_owed"))
    pot = max(_num(gs.get("pot")), 1)
    cb = _num(gs.get("current_bet"))
    river = len(board) >= 5
    price = owed / float(pot + owed) if owed > 0 else 0.0

    if level >= 3:
        if owed > 0:
            return {"action": "call"} if owed >= stack else {"action": "all_in"}
        if stack <= 1.5 * pot:
            return {"action": "all_in"}
        return _raise_to(gs, cb + int(0.75 * pot))

    if level == 2:
        if owed == 0:
            if stack <= pot:
                return {"action": "all_in"}
            return _raise_to(gs, cb + int(0.5 * pot))
        if stack <= pot:
            return {"action": "call"} if owed >= stack else {"action": "all_in"}
        if owed <= 0.6 * pot and owed <= 0.35 * stack:
            return {"action": "call"}
        if draw and not river and price <= 0.35:
            return {"action": "call"}
        return _passive(gs)

    if draw and not river:
        if owed == 0:
            if draw == 2:
                if stack <= 1.5 * pot:
                    return {"action": "all_in"}
                return _raise_to(gs, cb + int(0.6 * pot))
            return {"action": "check"} if gs.get("can_check") else _passive(gs)
        if stack <= 1.5 * pot or (draw == 2 and stack <= 3 * pot):
            return {"action": "call"} if owed >= stack else {"action": "all_in"}
        limit = 0.35 if (draw == 2 or len(board) == 3) else 0.25
        if price <= limit:
            return {"action": "call"}
        return _passive(gs)

    if level == 1 and owed > 0:
        if owed <= 0.3 * pot and owed <= 0.1 * stack:
            return {"action": "call"}
    return _passive(gs)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def _sanitize(gs, act):
    can_check = bool(gs.get("can_check"))
    owed = _num(gs.get("amount_owed"))
    a = act.get("action") if isinstance(act, dict) else None
    if a == "fold" and can_check:
        return {"action": "check"}
    if a == "check" and not can_check:
        return {"action": "fold"}
    if a == "call" and owed <= 0:
        return {"action": "check"} if can_check else {"action": "call"}
    if a == "raise":
        amt = _num(act.get("amount"), 0)
        stack_total = _num(gs.get("your_stack")) + _num(gs.get("your_bet_this_street"))
        if amt < _num(gs.get("min_raise_to")) or amt >= stack_total:
            return {"action": "all_in"}
        return {"action": "raise", "amount": amt}
    if a in ("fold", "check", "call", "all_in"):
        return {"action": a}
    return _passive(gs)


def decide(game_state: dict) -> dict:
    try:
        hole = _parse_cards(game_state.get("your_cards"))
        board = _parse_cards(game_state.get("community_cards"))
        if len(hole) != 2:
            return _passive(game_state)
        street = _act(game_state.get("street"))
        if street == "preflop" or not board:
            act = preflop(game_state, hole)
        else:
            act = postflop(game_state, hole, board)
        return _sanitize(game_state, act)
    except Exception:
        try:
            return {"action": "check"} if game_state.get("can_check") else {"action": "fold"}
        except Exception:
            return {"action": "fold"}
