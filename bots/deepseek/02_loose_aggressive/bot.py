import random
from eval7 import Card, HandRange, evaluate

# Constants
RANKS = "23456789TJQKA"
SUITS = "shdc"
RANK_VALUE = {r: i for i, r in enumerate(RANKS)}

# Precompute preflop hand strength (rough)
def _preflop_strength(cards):
    r1, r2 = cards[0][0], cards[1][0]
    v1, v2 = RANK_VALUE[r1], RANK_VALUE[r2]
    s1, s2 = cards[0][1], cards[1][1]
    high, low = max(v1, v2), min(v1, v2)
    suited = (s1 == s2)
    paired = (v1 == v2)
    # Chen-like score
    score = 0
    if paired:
        score = 20 + high
    else:
        score = high * 2
        if suited:
            score += 2
        gap = high - low - 1
        if gap == 1:
            score -= 1
        elif gap == 2:
            score -= 2
        elif gap == 3:
            score -= 4
        elif gap >= 4:
            score -= 5
        if high == 12 and low == 0 and suited:  # AKs
            score = 20
    return score

# Opening ranges by position (0=SB, 1=BB, 2=UTG, 3=MP, 4=CO, 5=BTN) for 6-max
# We'll use a threshold-based approach: hand must have score >= threshold
OPEN_THRESHOLD = {
    5: 5,   # BTN - very wide
    4: 6,   # CO
    3: 7,   # MP
    2: 8,   # UTG
    1: 7,   # BB (defend wide)
    0: 8,   # SB
}

def _hand_score_preflop(cards):
    return _preflop_strength(cards)

def _postflop_strength(your_cards, community):
    """Return normalized equity estimate 0..1 using eval7."""
    try:
        hand = [Card(c) for c in your_cards + community]
        # Monte Carlo with random opponent hands
        wins = 0
        trials = 150
        deck = [Card(r + s) for r in RANKS for s in SUITS]
        for c in hand:
            if c in deck:
                deck.remove(c)
        for _ in range(trials):
            random.shuffle(deck)
            # Opponent gets 2 cards
            opp_hole = deck[:2]
            remaining = deck[2:]
            # Complete board
            board_needed = 5 - len(community)
            board = [Card(c) for c in community] + remaining[:board_needed]
            # Evaluate
            my_val = evaluate(hand + board)
            opp_val = evaluate(opp_hole + board)
            if my_val > opp_val:
                wins += 1
            elif my_val == opp_val:
                wins += 0.5
        return wins / trials
    except Exception:
        # Fallback: rough hand strength
        return 0.4

def _count_active_players(players, action_log):
    """Count players who haven't folded this hand."""
    folded = set()
    for entry in action_log:
        if entry.get("action") == "fold":
            folded.add(entry.get("seat"))
    active = [p for p in players if p.get("seat") not in folded]
    return len(active) if active else len(players)

def _has_shown_weakness(action_log, seat_to_act):
    """Detect if opponents have shown weakness by checking or small betting."""
    recent = [e for e in action_log if e.get("seat") != seat_to_act]
    if not recent:
        return False
    checks = sum(1 for e in recent if e.get("action") == "check")
    calls = sum(1 for e in recent if e.get("action") == "call")
    return checks >= 1 or calls >= 2

def _position_from_seat(seat_to_act, players):
    """Approximate position: 0=SB, 1=BB, 2=UTG, 3=MP, 4=CO, 5=BTN."""
    n = len(players)
    if n == 0:
        return 3
    # Find blind positions
    seats = sorted([p["seat"] for p in players])
    # Assume standard: find SB, BB, then order
    return seat_to_act % 6

def _is_late_position(pos):
    return pos >= 4

def _is_blind(pos):
    return pos <= 1

def decide(game_state: dict) -> dict:
    street = game_state["street"]
    pot = game_state["pot"]
    community = game_state["community_cards"]
    current_bet = game_state["current_bet"]
    min_raise_to = game_state["min_raise_to"]
    amount_owed = game_state["amount_owed"]
    can_check = game_state["can_check"]
    your_cards = game_state["your_cards"]
    your_stack = game_state["your_stack"]
    your_bet = game_state["your_bet_this_street"]
    players = game_state["players"]
    action_log = game_state["action_log"]
    seat = game_state["seat_to_act"]

    # Determine my position
    position = _position_from_seat(seat, players)
    late = _is_late_position(position)
    blind = _is_blind(position)

    active_players = _count_active_players(players, action_log)
    weakness = _has_shown_weakness(action_log, seat)

    # Stack-to-pot ratio
    spr = your_stack / max(pot, 1)
    can_commit = spr < 3  # can we commit stack?

    # ---------- PREFLOP ----------
    if street == "preflop":
        score = _hand_score_preflop(your_cards)
        threshold = OPEN_THRESHOLD.get(position, 8)

        # Late position or facing weakness: open wide
        if late or weakness or blind:
            threshold -= 1

        # Strong hand: raise/3bet
        if score >= threshold + 4:
            # Premium: 3bet or 4bet
            target = max(min_raise_to, current_bet * 3 if current_bet > 0 else pot * 3)
            target = int(target)
            if target >= your_stack:
                if score >= threshold + 6:
                    return {"action": "all_in"}
                return {"action": "call"} if amount_owed <= pot * 0.5 else {"action": "fold"}
            return {"action": "raise", "amount": target}

        # Medium-strong: open or call
        if score >= threshold:
            if amount_owed == 0:
                # Open raise
                target = max(min_raise_to, int(pot * 2.5))
                target = min(target, your_stack)
                if target >= your_stack:
                    return {"action": "all_in"}
                return {"action": "raise", "amount": target}
            else:
                # Defend / call
                call_cost = amount_owed
                if call_cost <= your_stack * 0.1 or (late and call_cost <= your_stack * 0.15):
                    return {"action": "call"}
                # 3bet bluff sometimes
                if random.random() < 0.25 and score >= threshold + 1:
                    target = max(min_raise_to, int(current_bet * 2.8))
                    if target < your_stack:
                        return {"action": "raise", "amount": target}
                if call_cost <= your_stack * 0.08:
                    return {"action": "call"}
                return {"action": "fold"}

        # Weak hand: occasionally steal from late position
        if late and amount_owed == 0 and random.random() < 0.3:
            target = max(min_raise_to, int(pot * 2.5))
            if target < your_stack:
                return {"action": "raise", "amount": target}

        # Check if free
        if can_check:
            return {"action": "check"}

        # Fold weak
        return {"action": "fold"}

    # ---------- POSTFLOP ----------
    equity = _postflop_strength(your_cards, community)

    # Adjust for number of opponents
    if active_players <= 2:
        equity_adj = equity
    elif active_players == 3:
        equity_adj = equity * 0.85
    else:
        equity_adj = equity * 0.7

    # Bluff with air sometimes, but controlled
    is_bluffing = random.random() < 0.25
    bluff_ok = equity_adj < 0.35 and (late or weakness) and not can_commit

    # Strong hand: bet/raise aggressively
    if equity_adj > 0.65:
        if can_check:
            # Value bet
            bet = int(pot * 0.75)
            target = your_bet + bet
            if target < min_raise_to:
                target = min_raise_to
            if target >= your_stack:
                return {"action": "all_in"}
            return {"action": "raise", "amount": target}
        else:
            # Raise or call
            if amount_owed == 0:
                return {"action": "check"}
            # Raise if facing bet
            if amount_owed < your_stack * 0.3:
                target = max(min_raise_to, int(current_bet * 2.5))
                if target >= your_stack:
                    return {"action": "all_in"}
                return {"action": "raise", "amount": target}
            # Call if committed
            if amount_owed <= your_stack * 0.4:
                return {"action": "call"}
            return {"action": "all_in"}

    # Medium hand: bet/check/call
    if equity_adj > 0.45:
        if can_check:
            # Continuation bet most of the time
            if random.random() < 0.7:
                bet = int(pot * 0.6)
                target = your_bet + bet
                if target < min_raise_to:
                    target = min_raise_to
                if target >= your_stack:
                    return {"action": "check"}
                return {"action": "raise", "amount": target}
            return {"action": "check"}
        else:
            # Call reasonable bets
            if amount_owed <= pot * 0.6 or amount_owed <= your_stack * 0.15:
                return {"action": "call"}
            # Raise as semi-bluff sometimes
            if random.random() < 0.3 and amount_owed < your_stack * 0.25:
                target = max(min_raise_to, int(current_bet * 2.5))
                if target < your_stack:
                    return {"action": "raise", "amount": target}
            return {"action": "fold"}

    # Weak hand: bluff or fold
    if bluff_ok:
        if can_check:
            bet = int(pot * 0.55)
            target = your_bet + bet
            if target < min_raise_to:
                target = min_raise_to
            if target < your_stack:
                return {"action": "raise", "amount": target}
            return {"action": "check"}
        else:
            if amount_owed < pot * 0.5 and amount_owed < your_stack * 0.1:
                # Small call as float
                if random.random() < 0.4:
                    return {"action": "call"}
            return {"action": "fold"}

    # Weak hand, no bluff
    if can_check:
        return {"action": "check"}
    if amount_owed == 0:
        return {"action": "check"}
    if amount_owed <= your_stack * 0.05 and random.random() < 0.5:
        return {"action": "call"}
    return {"action": "fold"}
