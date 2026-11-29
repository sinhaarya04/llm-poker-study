import eval7
import random

# ---------------------------------------------------------------------------
# Position-first poker bot.
#
# Core philosophy: POSITION IS EVERYTHING.
#   - The button (and cutoff) get to play a very wide, aggressive range.
#   - Early seats play only premium hands.
#   - The blinds defend but never get out of line out of position.
#   - Postflop we check/call out of position and bet/raise in position.
# ---------------------------------------------------------------------------

RANK_ORDER = "23456789TJQKA"
RANK_VAL = {r: i for i, r in enumerate(RANK_ORDER)}

# Position labels -------------------------------------------------------------
EARLY = 0
MIDDLE = 1
LATE = 2      # cutoff
BUTTON = 3
BLINDS = 4


def _rank(card):
    return card[0]


def _suit(card):
    return card[1]


def _rval(card):
    return RANK_VAL[card[0]]


def _is_suited(c1, c2):
    return c1[1] == c2[1]


def _hand_strength(cards):
    """Chen-style preflop score, roughly 0..20."""
    if len(cards) < 2:
        return 0.0
    a, b = cards[0], cards[1]
    ra, rb = _rval(a), _rval(b)
    hi, lo = max(ra, rb), min(ra, rb)
    score = 0.0
    if hi == RANK_VAL['A']:
        score += 10
    else:
        score += hi + 2  # 2->4 ... K->14
    if hi == lo:
        score = max(score, 5)
        score += 2
    if _is_suited(a, b):
        score += 2
    gap = hi - lo
    if hi != lo:
        if gap == 2:
            score -= 1
        elif gap == 3:
            score -= 2
        elif gap == 4:
            score -= 4
        elif gap >= 5:
            score -= 5
    if gap <= 1 and hi < RANK_VAL['Q']:
        score += 1
    return score


def _preflop_tier(cards):
    """Return a coarse tier 0..4 for preflop (4 = premium)."""
    s = _hand_strength(cards)
    if s >= 12:
        return 4
    if s >= 9:
        return 3
    if s >= 7:
        return 2
    if s >= 5:
        return 1
    return 0


def _postflop_hand(cards, board):
    """Very light made-hand + draw strength on flop/turn/river."""
    if not board:
        return 0.0
    try:
        full = [eval7.Card(c) for c in cards] + [eval7.Card(c) for c in board]
    except Exception:
        return 0.0
    score = 0.0
    # Made hand strength via eval7 hand ranking proxy
    try:
        h = eval7.evaluate(full)
        # 7-card eval (flop -> 5 cards, turn -> 6, river -> 7)
        score += h / 1e9
    except Exception:
        pass

    # Category heuristics
    ranks = sorted([_rval(c) for c in cards + board], reverse=True)
    suits = [_suit(c) for c in cards + board]

    # Pocket pair / board pair
    for r in set(ranks):
        if ranks.count(r) >= 2:
            score += 0.15 * (1 + (max(p for p in ranks if p == r) / 12))
            break
    if len(set(ranks)) < len(ranks):
        score += 0.1

    # Flush draw / made flush
    suit_counts = {}
    for su in suits:
        suit_counts[su] = suit_counts.get(su, 0) + 1
    if max(suit_counts.values()) >= 5:
        score += 0.5
    elif max(suit_counts.values()) == 4 and len(board) < 5:
        score += 0.2

    # Straight-ish
    uniq = sorted(set(ranks))
    run = 1
    best_run = 1
    for i in range(1, len(uniq)):
        if uniq[i] - uniq[i-1] == 1:
            run += 1
            best_run = max(best_run, run)
        else:
            run = 1
    if best_run >= 5:
        score += 0.5
    elif best_run == 4 and len(board) < 5:
        score += 0.15

    return score


# ---------------------------------------------------------------------------
# Position inference
# ---------------------------------------------------------------------------

def _decide_position(game_state):
    """
    Return (seat, position, num_players, dealer_seat, is_preflop_first_actor)
    Position from our seat's view: how many active players act before us
    postflop (0 = button, last = early).
    """
    players = game_state.get("players", [])
    seat = game_state["seat_to_act"]

    # Determine active seat order. The engine's players list is the seating
    # order but not necessarily starting from the button. However, both
    # preflop and postflop, the button acts last preflop and first postflop.
    #
    # We infer the button as follows:
    #   - Preflop: seats act in order starting UTG (left of BB) and BB acts
    #     last. So the last seat to act preflop (excluding the blinds' forced
    #     postings) is the BB; the button is just before the SB.
    #   - Postflop: first seat to act is SB (first non-folded seat after
    #     button). We use action_log to guess the ordering.
    #
    # We don't have explicit blind info, so we infer relative order from
    # action_log's seats on this hand, falling back to players list order.

    n = len(players) if players else 6
    seats = [p.get("seat") for p in players] if players else list(range(n))

    # Build the seat ring. Use players list order as the physical ring.
    try:
        idx = seats.index(seat)
    except ValueError:
        idx = 0

    # Preflop: the button acts last. Postflop: the button acts first.
    # We estimate the button as the seat that started this hand with the
    # latest first action — but since we can't see it, we use a heuristic:
    # action_log records the seat order in which players acted this hand.
    log = game_state.get("action_log", [])
    acted = []
    for entry in log:
        s = entry.get("seat")
        if s not in acted:
            acted.append(s)

    # The most recently active seat that's known to be "aggressive" isn't
    # reliable. Instead, treat players list order as starting at SB.
    # Then button = (SB - 1) mod n. This is the standard 6-max convention
    # used by most engines when players are listed in seat order.
    sb = seats[0]
    dealer = seats[(0 - 1) % n]  # seat just before SB = button

    # How many seats after the button (in order) is us? 0 = button, 1 = SB,
    # 2 = BB, 3 = UTG, ... That's our "position index" but normalized so
    # button = best. We'll compute distance-from-button in *acting order*:
    # straightforward: distance = (seat_idx - button_idx) mod n
    # With players listed starting at SB, button_idx = n-1.
    button_idx = (idx - (idx - (n - 1))) % n  # == n-1 always since we used sb=seats[0]
    # More robustly: button seat's index:
    btn_seat = seats[(0 - 1) % n]
    btn_idx = seats.index(btn_seat)
    dist_from_btn = (idx - btn_idx) % n  # 0=button, 1=SB, 2=BB, 3=UTG, ...

    # Map to coarse position label
    if dist_from_btn == 0:
        pos = BUTTON
    elif dist_from_btn == 1 or dist_from_btn == 2:
        pos = BLINDS
    elif dist_from_btn == 3:
        pos = EARLY       # UTG
    elif dist_from_btn == n - 1:
        pos = LATE         # CO
    else:
        pos = MIDDLE

    return pos, n, dist_from_btn


# ---------------------------------------------------------------------------
# Preflop
# ---------------------------------------------------------------------------

def _preflop_decision(game_state, pos, n):
    cards = game_state["your_cards"]
    owed = game_state["amount_owed"]
    pot = game_state["pot"]
    min_raise = game_state["min_raise_to"]
    can_check = game_state["can_check"]
    my_stack = game_state["your_stack"]
    my_bet = game_state["your_bet_this_street"]

    tier = _preflop_tier(cards)
    strength = _hand_strength(cards)

    # Positional tighten/loosen thresholds
    if pos == BUTTON:
        open_thresh = 5.0
        call_thresh = 3.0
    elif pos == LATE:
        open_thresh = 6.0
        call_thresh = 4.0
    elif pos == MIDDLE:
        open_thresh = 8.0
        call_thresh = 6.0
    elif pos == EARLY:
        open_thresh = 11.0
        call_thresh = 9.0
    else:  # blinds
        open_thresh = 999
        call_thresh = 8.0

    # Add small random jitter to be less exploitable
    jitter = random.uniform(-0.4, 0.4)
    open_thresh += jitter
    call_thresh += jitter

    # Standard open raise size (preflop)
    if my_bet == 0 and owed <= 100:
        base_open = 3 * 100  # 300
    else:
        base_open = min_raise

    # Face a raise
    facing_raise = owed > 100

    # Premium hands always play
    if strength >= 12.0:
        if can_check:
            target = max(min_raise, int(pot * 0.75) + owed)
            target = max(target, base_open)
            target = min(target, my_stack + my_bet)
            if target >= min_raise and target < my_stack + my_bet:
                return {"action": "raise", "amount": target}
            return {"action": "call"} if owed > 0 else {"action": "check"}
        if owed > 0:
            # 3-bet / 4-bet sizing
            target = max(min_raise, int(pot * 0.9) + owed)
            target = max(target, 3 * owed + my_bet + owed)
            cap = my_stack + my_bet
            if target >= cap:
                return {"action": "all_in"}
            if random.random() < 0.75:
                return {"action": "raise", "amount": target}
            return {"action": "call"}
        return {"action": "check"}

    # Strong hands
    if strength >= 9.0:
        if can_check:
            if strength >= open_thresh and random.random() < 0.75:
                target = max(min_raise, int(pot * 0.7) + owed)
                target = max(target, base_open)
                cap = my_stack + my_bet
                if target >= cap:
                    return {"action": "all_in"}
                return {"action": "raise", "amount": target}
            return {"action": "check"}
        if owed > 0:
            if facing_raise and strength < 10.5 and pos in (EARLY, MIDDLE):
                # Fold mediocre strong hands to aggression from EP
                if random.random() < 0.5:
                    return {"action": "fold"}
            # Call vs raise, occasionally 3-bet in position
            if pos in (BUTTON, LATE) and strength >= 10.0 and random.random() < 0.35:
                target = max(min_raise, int(pot * 0.85) + owed)
                cap = my_stack + my_bet
                if target >= cap:
                    return {"action": "all_in"}
                return {"action": "raise", "amount": target}
            return {"action": "call"}
        return {"action": "check"}

    # Medium hands
    if can_check:
        # Open raise from late positions with playable hands
        if (pos in (BUTTON, LATE, MIDDLE) and strength >= open_thresh
                and random.random() < 0.6):
            target = max(min_raise, int(pot * 0.65) + owed)
            target = max(target, base_open)
            cap = my_stack + my_bet
            if target >= cap:
                return {"action": "all_in"}
            return {"action": "raise", "amount": target}
        return {"action": "check"}

    # Facing a bet
    if owed > 0:
        # Don't call raises out of position without a real hand
        if facing_raise:
            if pos in (BUTTON, LATE) and strength >= call_thresh:
                if strength >= 8.5 and random.random() < 0.25:
                    target = max(min_raise, int(pot * 0.8) + owed)
                    cap = my_stack + my_bet
                    if target >= cap:
                        return {"action": "all_in"}
                    return {"action": "raise", "amount": target}
                return {"action": "call"}
            if pos in (MIDDLE, EARLY, BLINDS) and strength >= 10.0:
                return {"action": "call"}
            return {"action": "fold"}

        # Limped pot / small bet
        if strength >= call_thresh:
            return {"action": "call"}
        # Blinds get a slightly better price
        if pos == BLINDS and owed <= 100 and strength >= 3.0:
            if random.random() < 0.6:
                return {"action": "call"}
        return {"action": "fold"}

    # Free check
    return {"action": "check"}


# ---------------------------------------------------------------------------
# Postflop
# ---------------------------------------------------------------------------

def _postflop_decision(game_state, pos, n):
    board = game_state["community_cards"]
    cards = game_state["your_cards"]
    owed = game_state["amount_owed"]
    pot = game_state["pot"]
    min_raise = game_state["min_raise_to"]
    can_check = game_state["can_check"]
    my_stack = game_state["your_stack"]
    my_bet = game_state["your_bet_this_street"]
    street = game_state["street"]

    hs = _postflop_hand(cards, board)

    # Positional aggression multiplier
    if pos == BUTTON:
        agg = 1.4
        strong_threshold = 0.45
        value_threshold = 0.30
    elif pos == LATE:
        agg = 1.25
        strong_threshold = 0.50
        value_threshold = 0.33
    elif pos == MIDDLE:
        agg = 1.05
        strong_threshold = 0.58
        value_threshold = 0.38
    elif pos == EARLY:
        agg = 0.9
        strong_threshold = 0.65
        value_threshold = 0.45
    else:  # blinds - out of position
        agg = 0.8
        strong_threshold = 0.60
        value_threshold = 0.40

    # Pot odds
    if owed > 0:
        pot_odds = owed / (pot + owed)
    else:
        pot_odds = 0.0

    # -------- In position: bet when checked to, call reasonable bets --------
    if can_check:
        # Value bet big hands
        if hs >= strong_threshold:
            size_frac = 0.65 + 0.2 * random.random()
            target = max(min_raise, int(pot * size_frac))
            cap = my_stack + my_bet
            if target >= cap:
                return {"action": "all_in"}
            return {"action": "raise", "amount": target}
        # Semi-bluff / continuation bet from late position
        if pos in (BUTTON, LATE) and hs >= value_threshold and random.random() < 0.45 * agg:
            size_frac = 0.55 + 0.2 * random.random()
            target = max(min_raise, int(pot * size_frac))
            cap = my_stack + my_bet
            if target >= cap:
                return {"action": "all_in"}
            return {"action": "raise", "amount": target}
        # Occasional small bluff from button
        if pos == BUTTON and random.random() < 0.12:
            target = max(min_raise, int(pot * 0.5))
            cap = my_stack + my_bet
            if target >= cap:
                return {"action": "all_in"}
            return {"action": "raise", "amount": target}
        return {"action": "check"}

    # Facing a bet -----------------------------------------------------------
    # Out of position: prefer calls and folds over raises.
    # In position: more likely to raise with strong hands.

    # Big made hands -> raise for value
    if hs >= strong_threshold and random.random() < 0.7:
        target = max(min_raise, int((pot + owed) * 0.85))
        cap = my_stack + my_bet
        if target >= cap:
            return {"action": "all_in"}
        if pos in (BUTTON, LATE, MIDDLE) or hs >= strong_threshold + 0.15:
            return {"action": "raise", "amount": target}
        # Out of position, just call monsters sometimes to trap
        if random.random() < 0.5:
            return {"action": "call"}

    # Drawing / medium hands
    if hs >= value_threshold:
        if pot_odds <= hs * 0.9 or pot_odds <= 0.30:
            return {"action": "call"}
        # In position we can float
        if pos in (BUTTON, LATE) and pot_odds <= 0.42 and random.random() < 0.6:
            return {"action": "call"}
        return {"action": "fold"}

    # Very weak
    if owed == 0:
        return {"action": "check"}
    if pot_odds < 0.15 and hs > 0.1 and pos in (BUTTON, LATE):
        return {"action": "call"}
    return {"action": "fold"}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def decide(game_state: dict) -> dict:
    try:
        street = game_state.get("street", "preflop")
        pos, n, dist = _decide_position(game_state)

        if street == "preflop":
            return _preflop_decision(game_state, pos, n)
        return _postflop_decision(game_state, pos, n)
    except Exception:
        # Fail-safe: never crash
        if game_state.get("can_check"):
            return {"action": "check"}
        return {"action": "fold"}
