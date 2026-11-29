"""
E[X] Showdown bot: "The Aggressor"
Bluff-heavy 6-max NLHE bot. It semi-bluffs draws, bluffs scary boards,
bets value hands with the same sizes as bluffs so its aggression stays
credible, and gives up on bluffs once an opponent re-raises.
"""

import random
import time
from collections import Counter

try:
    import eval7  # fast C evaluator
    _HAS_EVAL7 = True
except Exception:  # pragma: no cover
    _HAS_EVAL7 = False

BB = 100
RANKS = "23456789TJQKA"
RANK_VAL = {r: i + 2 for i, r in enumerate(RANKS)}
SUITS = "shdc"
RAISE_ACTIONS = ("raise", "bet", "all_in", "allin", "all-in")

_rng = random.Random()


# --------------------------------------------------------------------------
# Card helpers
# --------------------------------------------------------------------------
def parse(card):
    card = card.strip()
    r, s = card[:-1], card[-1].lower()
    if r == "10":
        r = "T"
    return RANK_VAL[r.upper()], s


def norm(card):
    r, s = parse(card)
    return RANKS[r - 2] + s


FULL_DECK = [r + s for r in RANKS for s in SUITS]


# --------------------------------------------------------------------------
# Pure-python 7-card evaluator (fallback if eval7 missing)
# --------------------------------------------------------------------------
def _straight_high(rank_set):
    rs = set(rank_set)
    if 14 in rs:
        rs.add(1)
    for h in range(14, 4, -1):
        if all((h - i) in rs for i in range(5)):
            return h
    return 0


def score7(cards):
    ranks = [r for r, _ in cards]
    suit_cnt = Counter(s for _, s in cards)
    flush_suit = None
    for s, c in suit_cnt.items():
        if c >= 5:
            flush_suit = s
    if flush_suit:
        fr = sorted((r for r, s in cards if s == flush_suit), reverse=True)
        sf = _straight_high(fr)
        if sf:
            return (8, sf)
    cnt = Counter(ranks)
    groups = sorted(cnt.items(), key=lambda x: (x[1], x[0]), reverse=True)
    if groups[0][1] == 4:
        kick = max(r for r in ranks if r != groups[0][0])
        return (7, groups[0][0], kick)
    if groups[0][1] == 3 and len(groups) > 1 and groups[1][1] >= 2:
        return (6, groups[0][0], groups[1][0])
    if flush_suit:
        return (5,) + tuple(fr[:5])
    st = _straight_high(ranks)
    if st:
        return (4, st)
    if groups[0][1] == 3:
        kicks = sorted((r for r in ranks if r != groups[0][0]), reverse=True)[:2]
        return (3, groups[0][0]) + tuple(kicks)
    if groups[0][1] == 2 and len(groups) > 1 and groups[1][1] == 2:
        p1, p2 = groups[0][0], groups[1][0]
        kick = max(r for r in ranks if r != p1 and r != p2)
        return (2, p1, p2, kick)
    if groups[0][1] == 2:
        kicks = sorted((r for r in ranks if r != groups[0][0]), reverse=True)[:3]
        return (1, groups[0][0]) + tuple(kicks)
    return (0,) + tuple(sorted(ranks, reverse=True)[:5])


# --------------------------------------------------------------------------
# Monte Carlo equity
# --------------------------------------------------------------------------
def equity(hole, board, n_opp, budget=0.55, max_iter=4000):
    known = set(hole + board)
    deck_s = [c for c in FULL_DECK if c not in known]
    need = 5 - len(board)
    draw = need + 2 * n_opp
    wins = 0.0
    it = 0
    t0 = time.time()

    if _HAS_EVAL7:
        h = [eval7.Card(c) for c in hole]
        b = [eval7.Card(c) for c in board]
        deck = [eval7.Card(c) for c in deck_s]
        ev = eval7.evaluate
        while it < max_iter:
            if (it & 63) == 0 and time.time() - t0 > budget:
                break
            smp = _rng.sample(deck, draw)
            fb = b + smp[:need]
            me = ev(h + fb)
            best_opp = 0
            for k in range(n_opp):
                o = ev(smp[need + 2 * k: need + 2 * k + 2] + fb)
                if o > best_opp:
                    best_opp = o
            if me > best_opp:
                wins += 1
            elif me == best_opp:
                wins += 0.5
            it += 1
    else:
        h = [parse(c) for c in hole]
        b = [parse(c) for c in board]
        deck = [parse(c) for c in deck_s]
        max_iter = min(max_iter, 1500)
        while it < max_iter:
            if (it & 31) == 0 and time.time() - t0 > budget:
                break
            smp = _rng.sample(deck, draw)
            fb = b + smp[:need]
            me = score7(h + fb)
            best_opp = (-1,)
            for k in range(n_opp):
                o = score7(smp[need + 2 * k: need + 2 * k + 2] + fb)
                if o > best_opp:
                    best_opp = o
            if me > best_opp:
                wins += 1
            elif me == best_opp:
                wins += 0.5
            it += 1
    return wins / it if it else 0.5


# --------------------------------------------------------------------------
# Board / draw texture
# --------------------------------------------------------------------------
def _straight_out_ranks(rank_set):
    """Ranks that would complete a straight not already made."""
    if _straight_high(rank_set):
        return set()
    outs = set()
    for r in range(2, 15):
        if r in rank_set:
            continue
        if _straight_high(set(rank_set) | {r}):
            outs.add(r)
    return outs


def analyze_draws(hole, board):
    hp = [parse(c) for c in hole]
    bp = [parse(c) for c in board]
    allp = hp + bp
    res = {"flush_draw": False, "oesd": False, "gutshot": False,
           "overcards": False, "nut_fd": False}
    if len(board) >= 5 or not board:
        return res

    suit_all = Counter(s for _, s in allp)
    suit_board = Counter(s for _, s in bp)
    for s, c in suit_all.items():
        if c == 4 and suit_board.get(s, 0) < 4 and any(hs == s for _, hs in hp):
            res["flush_draw"] = True
            if any(hs == s and hr == 14 for hr, hs in hp):
                res["nut_fd"] = True

    all_ranks = set(r for r, _ in allp)
    board_ranks = set(r for r, _ in bp)
    outs = _straight_out_ranks(all_ranks) - _straight_out_ranks(board_ranks)
    if len(outs) >= 2:
        res["oesd"] = True
    elif len(outs) == 1:
        res["gutshot"] = True

    if bp:
        top = max(r for r, _ in bp)
        board_paired = len(board_ranks) < len(bp)
        if all(r > top for r, _ in hp) and not board_paired:
            res["overcards"] = True
    return res


def scare_score(board):
    """How frightening the board looks to a typical opponent (0..5)."""
    if not board:
        return 0
    bp = [parse(c) for c in board]
    ranks = [r for r, _ in bp]
    suits = Counter(s for _, s in bp)
    score = 0
    if any(r >= 13 for r in ranks):
        score += 1
    if len(set(ranks)) < len(ranks):
        score += 1
    if max(suits.values()) >= 3:
        score += 1
    rs = set(ranks)
    if 14 in rs:
        rs.add(1)
    for lo in range(1, 11):
        if len(rs & set(range(lo, lo + 5))) >= 3:
            score += 1
            break
    if len(bp) >= 4:
        last_r, last_s = bp[-1]
        prev = bp[:-1]
        if last_r > max(r for r, _ in prev) and last_r >= 11:
            score += 1  # overcard rolled off
        elif suits[last_s] >= 3 and Counter(s for _, s in prev)[last_s] == 2:
            score += 1  # flush just got there
        elif last_r in [r for r, _ in prev]:
            score += 1  # board paired
    return min(score, 5)


# --------------------------------------------------------------------------
# Game-state helpers
# --------------------------------------------------------------------------
def count_opponents(gs):
    me = gs.get("seat_to_act")
    log = gs.get("action_log", []) or []
    folded = set(a.get("seat") for a in log if str(a.get("action", "")).lower() == "fold")
    acted = set(a.get("seat") for a in log)
    n = 0
    for p in gs.get("players", []) or []:
        if not isinstance(p, dict):
            continue
        seat = p.get("seat", p.get("seat_id", p.get("id")))
        if seat == me:
            continue
        if seat in folded:
            continue
        if p.get("folded") or p.get("is_folded") or p.get("has_folded"):
            continue
        st = str(p.get("status", "")).lower()
        if st in ("folded", "out", "busted", "sitting_out", "eliminated", "inactive"):
            continue
        if p.get("in_hand") is False or p.get("active") is False or p.get("is_active") is False:
            continue
        stack = p.get("stack", p.get("chips", 1))
        if stack == 0 and seat not in acted and not p.get("bet_this_street"):
            continue
        n += 1
    return max(1, min(n, 5))


def raise_count(log, exclude_seat=None):
    return sum(1 for a in log
               if str(a.get("action", "")).lower() in RAISE_ACTIONS
               and a.get("seat") != exclude_seat)


def i_raised(log, me):
    return any(a.get("seat") == me and str(a.get("action", "")).lower() in RAISE_ACTIONS
               for a in log)


# --------------------------------------------------------------------------
# Legal action builders
# --------------------------------------------------------------------------
def act_check_or_fold(gs):
    return {"action": "check"} if gs.get("can_check") else {"action": "fold"}


def act_call(gs):
    if gs.get("amount_owed", 0) <= 0 and gs.get("can_check"):
        return {"action": "check"}
    return {"action": "call"}


def act_raise(gs, target):
    stack = int(gs.get("your_stack", 0))
    mine = int(gs.get("your_bet_this_street", 0))
    owed = int(gs.get("amount_owed", 0))
    max_total = stack + mine
    if stack <= 0:
        return act_call(gs)
    if stack <= owed:
        return {"action": "call"}
    min_to = int(gs.get("min_raise_to", 0))
    target = int(max(target, min_to))
    if min_to > max_total or target >= max_total * 0.85:
        return {"action": "all_in"}
    # Don't leave a tiny stack behind relative to the pot after betting.
    pot = int(gs.get("pot", 0))
    remaining = max_total - target
    if remaining < 0.3 * (pot + 2 * target):
        return {"action": "all_in"}
    return {"action": "raise", "amount": target}


def bet_fraction(gs, frac):
    pot = gs.get("pot", 0)
    owed = gs.get("amount_owed", 0)
    cur = gs.get("current_bet", 0)
    target = cur + frac * (pot + owed)
    target = max(target, cur + BB)
    return act_raise(gs, int(target))


# --------------------------------------------------------------------------
# Preflop
# --------------------------------------------------------------------------
def chen(hole):
    (r1, s1), (r2, s2) = parse(hole[0]), parse(hole[1])
    hi, lo = max(r1, r2), min(r1, r2)
    pts = {14: 10, 13: 8, 12: 7, 11: 6}
    score = pts.get(hi, hi / 2.0)
    if r1 == r2:
        return max(5, score * 2), True, s1 == s2, hi, lo
    suited = s1 == s2
    if suited:
        score += 2
    gap = hi - lo - 1
    score -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
    if gap <= 1 and hi < 12:
        score += 1
    return score, False, suited, hi, lo


def preflop(gs):
    hole = gs["your_cards"]
    c, pair, suited, hi, lo = chen(hole)
    log = gs.get("action_log", []) or []
    me = gs.get("seat_to_act")
    stack = gs.get("your_stack", 0)
    mine = gs.get("your_bet_this_street", 0)
    owed = gs.get("amount_owed", 0)
    cur = max(gs.get("current_bet", BB), BB)
    eff_bb = (stack + mine) / float(BB)
    raises = raise_count(log)
    we_raised = i_raised(log, me)
    premium = (pair and hi >= 12) or (hi == 14 and lo == 13)
    monster = (pair and hi >= 13) or (hi == 14 and lo == 13 and suited)
    gap = hi - lo - 1
    bluff_candidate = suited and not pair and (
        (hi == 14 and lo <= 5) or (gap <= 1 and 4 <= lo and hi <= 11) or (hi == 13 and lo >= 9))
    r = _rng.random()

    # Short-stack push/fold
    if eff_bb <= 12:
        if raises == 0:
            if c >= 7 or (c >= 5.5 and r < 0.5):
                return {"action": "all_in"}
        else:
            if c >= 9.5 or premium or (pair and hi >= 8):
                return {"action": "all_in"}
        return act_check_or_fold(gs)

    # Unopened pot (maybe limpers)
    if raises == 0:
        limpers = sum(1 for a in log if str(a.get("action", "")).lower() in ("call", "limp")
                      and a.get("seat") != me)
        open_to = 250 + 100 * limpers
        if c >= 7 or (c >= 5 and r < 0.6) or (bluff_candidate and r < 0.5) or (suited and c >= 4 and r < 0.25):
            return act_raise(gs, open_to)
        if gs.get("can_check"):
            return {"action": "check"}
        if owed <= BB // 2 and c >= 5 and r < 0.4:
            return {"action": "call"}
        return {"action": "fold"}

    # Facing a single open raise
    if raises == 1 and not we_raised:
        if premium or c >= 10:
            return act_raise(gs, int(cur * 3.2))
        if bluff_candidate and owed <= 0.08 * stack and r < 0.4:
            return act_raise(gs, int(cur * 3.2))  # light 3-bet
        if c >= 7 and owed <= 0.1 * stack:
            return act_call(gs)
        if (pair or suited) and c >= 5.5 and owed <= 0.05 * stack:
            return act_call(gs)
        return act_check_or_fold(gs)

    # Re-raised after we raised: abandon bluffs, continue only with real hands
    if we_raised:
        if monster or (premium and owed <= 0.4 * stack):
            if monster:
                return {"action": "all_in"}
            return act_raise(gs, int(cur * 2.3)) if r < 0.5 else act_call(gs)
        if (c >= 10 or premium) and owed <= 0.25 * stack:
            return act_call(gs)
        return act_check_or_fold(gs)

    # Facing a 3-bet+ cold
    if monster:
        return act_raise(gs, int(cur * 2.3))
    if premium and owed <= 0.3 * stack:
        return act_call(gs)
    if c >= 10 and owed <= 0.12 * stack:
        return act_call(gs)
    return act_check_or_fold(gs)


# --------------------------------------------------------------------------
# Postflop
# --------------------------------------------------------------------------
VALUE_THR = {1: 0.60, 2: 0.47, 3: 0.39, 4: 0.33, 5: 0.29}


def postflop(gs):
    hole = [norm(c) for c in gs["your_cards"]]
    board = [norm(c) for c in gs.get("community_cards", [])]
    street = gs.get("street", "flop")
    log = gs.get("action_log", []) or []
    me = gs.get("seat_to_act")
    pot = max(gs.get("pot", 1), 1)
    owed = gs.get("amount_owed", 0)
    mine = gs.get("your_bet_this_street", 0)
    n = count_opponents(gs)
    river = street == "river" or len(board) >= 5

    eq = equity(hole, board, n)
    d = analyze_draws(hole, board)
    scare = scare_score(board)
    aggressor = i_raised(log, me)

    strong_draw = (d["flush_draw"] or d["oesd"]) and not river
    combo_draw = d["flush_draw"] and (d["oesd"] or d["gutshot"]) and not river
    weak_draw = (d["gutshot"] or d["overcards"]) and not river and not strong_draw

    vthr = VALUE_THR.get(n, 0.29)
    rthr = vthr + 0.20
    sd_thr = vthr - 0.17
    r = _rng.random()
    size = 0.55 + 0.25 * _rng.random()  # same sizing range for value and bluffs

    # ---- We bet and got re-raised: abandon bluffs ----
    if mine > 0 and owed > 0:
        pot_odds = owed / float(pot + owed)
        if eq >= rthr + 0.08:
            return bet_fraction(gs, 1.0) if r < 0.6 else act_call(gs)
        if eq >= pot_odds + 0.12:
            return act_call(gs)
        if (combo_draw or (strong_draw and d["nut_fd"])) and eq >= pot_odds:
            return act_call(gs)
        return {"action": "fold"}

    # ---- Checked to us / first to act ----
    if owed <= 0:
        if eq >= rthr:
            if street == "flop" and r < 0.1 and n == 1:
                return {"action": "check"}  # occasional trap keeps checks honest
            return bet_fraction(gs, size + 0.1)
        if eq >= vthr:
            return bet_fraction(gs, size)
        if combo_draw:
            return bet_fraction(gs, size + 0.15)
        if strong_draw:
            p = 0.85 if street == "flop" else 0.7
            if r < p:
                return bet_fraction(gs, size)
            return {"action": "check"}
        if weak_draw:
            p = (0.55 if street == "flop" else 0.35) * (1.0 if n <= 2 else 0.5)
            if r < p:
                return bet_fraction(gs, size)
            return {"action": "check"}
        # Pure bluffs: hands that can't win at showdown
        if eq < sd_thr or (not river and eq < vthr):
            if n == 1:
                p = 0.25 + 0.12 * scare + (0.25 if aggressor and street == "flop" else 0.0)
            elif n == 2:
                p = 0.10 + 0.07 * scare + (0.15 if aggressor and street == "flop" else 0.0)
            else:
                p = 0.03 * scare
            if river:
                p = p * 0.8 if scare >= 1 else 0.08
            if eq >= sd_thr:
                p *= 0.5  # has some showdown value, bluff less
            if r < min(p, 0.8):
                return bet_fraction(gs, size + (0.15 if river else 0.0))
        return {"action": "check"}

    # ---- Facing a bet ----
    pot_odds = owed / float(pot + owed)
    bet_ratio = owed / float(max(pot - owed, 1))
    margin = 0.04 + 0.08 * min(bet_ratio, 1.5)

    if eq >= rthr:
        return bet_fraction(gs, 0.9)
    if combo_draw and n <= 2 and r < 0.55:
        return bet_fraction(gs, 0.9)
    if strong_draw and n <= 2:
        p = 0.35 if street == "flop" else 0.18
        if r < p:
            return bet_fraction(gs, 0.85)  # semi-bluff raise
    if (not river and n == 1 and scare >= 2 and bet_ratio <= 0.6
            and eq < vthr and r < 0.12 + 0.03 * scare):
        return bet_fraction(gs, 0.85)  # bluff raise on a scary board
    if eq >= pot_odds + margin:
        return act_call(gs)
    if strong_draw and eq >= pot_odds - 0.04:
        return act_call(gs)  # implied odds
    if weak_draw and street == "flop" and bet_ratio <= 0.4 and n == 1 and r < 0.4:
        return act_call(gs)  # float to steal later
    return {"action": "fold"}


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def decide(game_state: dict) -> dict:
    try:
        if game_state.get("street", "preflop") == "preflop" or not game_state.get("community_cards"):
            action = preflop(game_state)
        else:
            action = postflop(game_state)
        # Final legality checks
        a = action.get("action")
        if a == "check" and not game_state.get("can_check"):
            return {"action": "fold"}
        if a == "fold" and game_state.get("can_check"):
            return {"action": "check"}
        if a == "raise":
            amt = int(action.get("amount", 0))
            max_total = game_state.get("your_stack", 0) + game_state.get("your_bet_this_street", 0)
            if amt < game_state.get("min_raise_to", 0) or amt >= max_total:
                return {"action": "all_in"}
            return {"action": "raise", "amount": amt}
        return action
    except Exception:
        return {"action": "check"} if game_state.get("can_check") else {"action": "fold"}
