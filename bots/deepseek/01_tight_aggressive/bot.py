import random
from collections import Counter

# ---------------------------------------------------------------------------
# Card / hand evaluation helpers (pure python, no external deps)
# ---------------------------------------------------------------------------

RANK_ORDER = "23456789TJQKA"
RANK_VAL = {r: i + 2 for i, r in enumerate(RANK_ORDER)}
SUITS = "shdc"

def _rank(card):
    return RANK_VAL[card[0]]

def _suit(card):
    return card[1]

def _ranks(cards):
    return [_rank(c) for c in cards]

def _suits(cards):
    return [_suit(c) for c in cards]

def _is_suited(cards):
    s = _suits(cards)
    return len(set(s)) == 1 if cards else False


# ----- 5-card evaluator -> numeric score (higher = better) -----
CAT_HIGH = 0
CAT_PAIR = 1
CAT_TWO_PAIR = 2
CAT_TRIPS = 3
CAT_STRAIGHT = 4
CAT_FLUSH = 5
CAT_FULL = 6
CAT_QUADS = 7
CAT_STRAIGHT_FLUSH = 8

def evaluate5(cards):
    rs = sorted((_rank(c) for c in cards), reverse=True)
    ss = [_suit(c) for c in cards]
    flush = len(set(ss)) == 1

    # straight detection
    uniq = sorted(set(rs), reverse=True)
    straight_high = 0
    if len(uniq) == 5:
        if uniq[0] - uniq[4] == 4:
            straight_high = uniq[0]
        elif uniq == [14, 5, 4, 3, 2]:
            straight_high = 5  # wheel

    if flush and straight_high:
        return (CAT_STRAIGHT_FLUSH, straight_high)

    cnt = Counter(rs)
    groups = sorted(cnt.items(), key=lambda kv: (-kv[1], -kv[0]))
    counts = [g[1] for g in groups]
    ordered = [g[0] for g in groups]

    if 4 in counts:
        return (CAT_QUADS, ordered[0], groups[1][0])
    if 3 in counts and 2 in counts:
        return (CAT_FULL, ordered[0], ordered[1])
    if flush:
        return (CAT_FLUSH,) + tuple(rs)
    if straight_high:
        return (CAT_STRAIGHT, straight_high)
    if 3 in counts:
        kick = [g[0] for g in groups if g[1] == 1]
        return (CAT_TRIPS, ordered[0], kick[0], kick[1])
    if counts.count(2) == 2:
        pair_hi = ordered[0]
        pair_lo = ordered[1]
        kick = [g[0] for g in groups if g[1] == 1][0]
        return (CAT_TWO_PAIR, pair_hi, pair_lo, kick)
    if 2 in counts:
        kick = [g[0] for g in groups if g[1] == 1]
        return (CAT_PAIR, ordered[0], kick[0], kick[1], kick[2])
    return (CAT_HIGH,) + tuple(rs)


def best_hand_score(cards):
    """Return best score over all 5-card subsets."""
    n = len(cards)
    if n < 5:
        return None
    best = None
    # limited enumeration is fine for 5/6/7 cards
    from itertools import combinations
    for combo in combinations(cards, 5):
        s = evaluate5(combo)
        if best is None or s > best:
            best = s
    return best


# ---------------------------------------------------------------------------
# Preflop hand strength (Chen formula + a bit of tuning)
# ---------------------------------------------------------------------------

def chen_score(cards):
    r1, r2 = cards[0][0], cards[1][0]
    v1, v2 = RANK_VAL[r1], RANK_VAL[r2]
    hi, lo = max(v1, v2), min(v1, v2)

    if hi == 14:
        s = 10
    elif hi == 13:
        s = 8
    elif hi == 12:
        s = 7
    elif hi == 11:
        s = 6
    else:
        s = hi / 2.0

    if hi == lo:
        s = max(s * 2, 5)

    if _is_suited(cards):
        s += 2

    gap = hi - lo
    if hi != lo:
        if gap == 2:
            s -= 1
        elif gap == 3:
            s -= 2
        elif gap == 4:
            s -= 4
        elif gap >= 5:
            s -= 5

    if gap <= 1 and hi != lo and hi < 12:
        s += 1

    return s


def preflop_tier(cards):
    """Return tier 1..4 or 0 (fold). Higher tier = stronger."""
    s = chen_score(cards)
    if s >= 10:
        return 1
    if s >= 8:
        return 2
    if s >= 6.5:
        return 3
    if s >= 5:
        return 4
    return 0


# ---------------------------------------------------------------------------
# Post-flop hand categorization
# ---------------------------------------------------------------------------

def analyze_made_hand(hole, board):
    """Return (strength_tag, score) for the best 5-card hand."""
    all_cards = hole + board
    score = best_hand_score(all_cards)
    if score is None:
        return "none", None
    cat = score[0]
    if cat >= CAT_STRAIGHT:
        tag = "monster"
    elif cat == CAT_TRIPS:
        tag = "strong"
    elif cat == CAT_TWO_PAIR:
        # use top pair / overpair vs board heuristics
        tag = "strong"
    elif cat == CAT_PAIR:
        # pair could be top pair, overpair, middle, or bottom
        pair_rank = score[1]
        board_ranks = sorted((_rank(c) for c in board), reverse=True)
        if pair_rank >= board_ranks[0]:
            if pair_rank > board_ranks[0]:
                tag = "strong"  # overpair
            else:
                tag = "medium"  # top pair
        elif pair_rank >= board_ranks[1]:
            tag = "medium"
        else:
            tag = "weak"
    else:
        # high card
        hole_used = max(_rank(c) for c in hole)
        if hole_used == 14:
            tag = "weak"
        else:
            tag = "weak"
    return tag, score


def draw_outs(hole, board):
    """Estimate strong-draw outs (flush draw + open-ended straight draw)."""
    all_cards = hole + board
    suit_counts = Counter(_suit(c) for c in all_cards)
    flush_draw = any(v == 4 for v in suit_counts.values()) and _is_suited(hole) is False or \
                 any(v == 4 for suit in suit_counts for v in [suit_counts[suit]] if v == 4)

    # simplified: check if a flush draw exists (4 to a suit somewhere)
    flush_draw = any(v == 4 for v in suit_counts.values())

    # straight draw check on ranks
    ranks = sorted(set(_rank(c) for c in all_cards))
    straight_draw = False
    for start in range(2, 11):
        window = set(range(start, start + 5))
        have = sum(1 for r in ranks if r in window)
        if have == 4:
            straight_draw = True
            break
    # ace-low wheel draw
    if not straight_draw:
        wheel = {14, 2, 3, 4, 5}
        have = sum(1 for r in ranks if r in wheel)
        if have == 4:
            straight_draw = True

    return flush_draw, straight_draw


# ---------------------------------------------------------------------------
# Position & public info helpers
# ---------------------------------------------------------------------------

def count_active_players(players, action_log):
    """Players still in the hand (not folded)."""
    folded = set()
    for entry in action_log:
        if entry.get("action") == "fold":
            folded.add(entry.get("seat"))
    return [p for p in players if p.get("seat") not in folded]


def position_rank(seat_to_act, players, action_log):
    """
    Return 0 for earliest (worst), increasing toward button.
    Use number of active players after us (preflop order approximation).
    """
    # Approximate: active players still to act after us this street
    active = count_active_players(players, action_log)
    n = len(active)
    if n == 0:
        return 0
    # find index relative in active list ordered by seat number after hero
    seats = sorted(p.get("seat") for p in active)
    if seat_to_act not in seats:
        return 0
    idx = seats.index(seat_to_act)
    # Later in order = later position
    return idx  # 0 = first to act (worst), n-1 = last (button-ish)


# ---------------------------------------------------------------------------
# Main decision function
# ---------------------------------------------------------------------------

def decide(game_state):
    street = game_state["street"]
    hole = game_state["your_cards"]
    board = game_state["community_cards"]
    pot = game_state["pot"]
    owed = game_state["amount_owed"]
    can_check = game_state["can_check"]
    min_raise_to = game_state["min_raise_to"]
    stack = game_state["your_stack"]
    my_bet = game_state.get("your_bet_this_street", 0)
    players = game_state["players"]
    action_log = game_state.get("action_log", [])
    current_bet = game_state["current_bet"]
    seat = game_state["seat_to_act"]

    if not hole or len(hole) != 2:
        return {"action": "fold"}

    # Safety: pot odds baseline
    pot_odds = 0.0
    if owed > 0:
        pot_odds = owed / (pot + owed) if (pot + owed) > 0 else 1.0

    # -----------------------------------------------------------------
    # PREFLOP
    # -----------------------------------------------------------------
    if street == "preflop":
        tier = preflop_tier(hole)
        pos = position_rank(seat, players, action_log)
        n_active = len(count_active_players(players, action_log))
        late = pos >= max(0, n_active - 3)

        # extra aggression in later positions, but not crazy
        if late:
            tier_req = tier
        else:
            tier_req = tier

        # Effective stacks in bb (bb assumed 100)
        bb = 100
        stack_bb = stack / bb

        # Facing a raise?
        facing_raise = current_bet > bb

        # Short-stack all-in protection
        if stack_bb < 15:
            # push/fold-ish
            if tier == 1:
                return {"action": "all_in"}
            if tier == 2 and (can_check or owed == 0 or pot_odds < 0.4):
                return {"action": "all_in"}
            if owed == 0 and tier >= 3 and late:
                return {"action": "raise", "amount": min_raise_to}
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

        # Strong hands: raise
        if tier == 1:
            if owed == 0:
                # open raise
                raise_to = max(min_raise_to, int(bb * 3))
                if late:
                    raise_to = max(min_raise_to, int(bb * 2.5))
                raise_to = min(raise_to, stack)
                if raise_to >= stack:
                    return {"action": "all_in"}
                return {"action": "raise", "amount": raise_to}
            else:
                # facing a raise with premium
                if facing_raise:
                    # 3-bet roughly 3x their bet
                    raise_to = max(min_raise_to, current_bet * 3)
                    raise_to = min(raise_to, stack)
                    if raise_to >= stack:
                        return {"action": "all_in"}
                    return {"action": "raise", "amount": raise_to}
                # facing a limp
                raise_to = max(min_raise_to, int(bb * 4))
                raise_to = min(raise_to, stack)
                return {"action": "raise", "amount": raise_to}

        if tier == 2:
            if owed == 0:
                # open raise in mid/late, limp-fold is not allowed -> raise
                raise_to = max(min_raise_to, int(bb * 3))
                raise_to = min(raise_to, stack)
                return {"action": "raise", "amount": raise_to}
            else:
                # call small raises, fold to big ones
                if current_bet <= bb * 5 and pot_odds < 0.35:
                    return {"action": "call"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}

        if tier == 3:
            if late and owed == 0:
                raise_to = max(min_raise_to, int(bb * 2.5))
                raise_to = min(raise_to, stack)
                return {"action": "raise", "amount": raise_to}
            if owed == 0:
                if can_check:
                    return {"action": "check"}
                # in early position with weak-but-playable, fold rather than limp
                return {"action": "fold"}
            # facing a raise
            if current_bet <= bb * 3 and pot_odds < 0.3:
                return {"action": "call"}
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

        if tier == 4 and late:
            if owed == 0:
                raise_to = max(min_raise_to, int(bb * 2.5))
                raise_to = min(raise_to, stack)
                return {"action": "raise", "amount": raise_to}
            if current_bet <= bb * 2:
                return {"action": "call"}

        # default preflop
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    # -----------------------------------------------------------------
    # POST-FLOP
    # -----------------------------------------------------------------
    tag, score = analyze_made_hand(hole, board)
    flush_draw, straight_draw = draw_outs(hole, board)

    # Effective stack / pot control
    pot_commit = pot / stack if stack > 0 else 1.0

    # Number of opponents still in the hand
    active = count_active_players(players, action_log)
    n_opp = max(1, len(active) - 1)

    # Facing a bet?
    facing_bet = owed > 0

    # multiway equity penalty for draws
    draw_discount = 1.0 if n_opp == 1 else (0.75 if n_opp == 2 else 0.55)

    # ---------------- Monster made hands: value bet / raise -------------
    if tag == "monster":
        if can_check and not facing_bet:
            # bet ~ 2/3 pot
            bet = max(min_raise_to, int(pot * 0.7))
            bet = min(bet, stack)
            if bet >= stack:
                return {"action": "all_in"}
            return {"action": "raise", "amount": bet}
        elif facing_bet:
            # raise big
            raise_to = max(min_raise_to, int(current_bet + pot * 0.8))
            raise_to = min(raise_to, stack)
            if raise_to >= stack:
                return {"action": "all_in"}
            return {"action": "raise", "amount": raise_to}
        else:
            return {"action": "check"}

    # ---------------- Strong made hands (trips, two pair, overpair) ----
    if tag == "strong":
        if can_check and not facing_bet:
            bet = max(min_raise_to, int(pot * 0.6))
            bet = min(bet, stack)
            if bet >= stack and pot_commit < 0.5:
                # don't shove with just strong multiway
                bet = int(stack * 0.7)
            if bet >= stack:
                return {"action": "all_in"}
            return {"action": "raise", "amount": bet}
        elif facing_bet:
            # Call moderate bets, raise small bets
            if owed / max(pot, 1) < 0.6:
                # raise sometimes for value
                if random.random() < 0.4:
                    raise_to = max(min_raise_to, int(current_bet * 2.5))
                    raise_to = min(raise_to, stack)
                    if raise_to >= stack:
                        return {"action": "all_in"}
                    return {"action": "raise", "amount": raise_to}
                return {"action": "call"}
            else:
                # big bet - call if we can
                if pot_odds < 0.35:
                    return {"action": "call"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}
        else:
            return {"action": "check"}

    # ---------------- Medium: top pair / medium pair -------------------
    if tag == "medium":
        if can_check and not facing_bet:
            bet = max(min_raise_to, int(pot * 0.5))
            bet = min(bet, stack)
            if bet >= stack:
                if pot_commit < 0.3:
                    return {"action": "raise", "amount": bet // 2 if bet // 2 >= min_raise_to else min_raise_to}
                return {"action": "check"}
            return {"action": "raise", "amount": bet}
        elif facing_bet:
            if owed / max(pot, 1) <= 0.5 and pot_odds < 0.3:
                return {"action": "call"}
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}
        else:
            return {"action": "check"}

    # ---------------- Draws (flush/straight) ---------------------------
    has_draw = flush_draw or straight_draw
    if has_draw and tag in ("weak", "none"):
        # semi-bluff / call with odds
        if can_check and not facing_bet:
            # semi-bluff bet ~ 50-60% pot
            if random.random() < 0.6:
                bet = max(min_raise_to, int(pot * 0.55 * draw_discount))
                bet = min(bet, stack)
                if bet >= stack:
                    if pot_commit < 0.25:
                        return {"action": "all_in"}
                    return {"action": "check"}
                return {"action": "raise", "amount": bet}
            return {"action": "check"}
        elif facing_bet:
            # implied odds: call if cheap
            if owed / max(pot, 1) <= 0.4 and pot_odds < 0.28 * (1.0 if straight_draw and flush_draw else 0.9):
                return {"action": "call"}
            # sometimes raise as bluff with strong draw
            if (flush_draw and straight_draw) and random.random() < 0.25 and owed / max(pot, 1) < 0.5:
                raise_to = max(min_raise_to, int(current_bet * 2.5))
                raise_to = min(raise_to, stack)
                if raise_to >= stack:
                    return {"action": "all_in"}
                return {"action": "raise", "amount": raise_to}
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}
        else:
            return {"action": "check"}

    # ---------------- Weak / air ---------------------------------------
    if can_check and not facing_bet:
        # occasional c-bet bluff
        if random.random() < 0.25 and pot > 0 and n_opp <= 2:
            bet = max(min_raise_to, int(pot * 0.45))
            bet = min(bet, stack)
            if bet >= stack:
                return {"action": "check"}
            return {"action": "raise", "amount": bet}
        return {"action": "check"}

    if facing_bet:
        # never call big bets with air
        if owed <= 0:
            return {"action": "check"}
        return {"action": "fold"}

    return {"action": "check"}
