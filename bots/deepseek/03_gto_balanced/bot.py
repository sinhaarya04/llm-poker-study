import random
import itertools

RANKS = "23456789TJQKA"
RANK_VAL = {r: i for i, r in enumerate(RANKS)}
SUITS = "shdc"

def _rank(card):
    return RANK_VAL[card[0]]

def _suit(card):
    return card[1]

def _cards_from_state(state):
    return state.get("your_cards") or []

def _parse_cards(cards):
    return [(RANK_VAL[c[0]], c[1]) for c in cards]

def _preflop_strength(hole):
    # Returns 0..1 heuristic strength
    if len(hole) != 2:
        return 0.0
    r1, s1 = RANK_VAL[hole[0][0]], hole[0][1]
    r2, s2 = RANK_VAL[hole[1][0]], hole[1][1]
    hi, lo = max(r1, r2), min(r1, r2)
    suited = (s1 == s2)
    pair = (r1 == r2)
    # Chen-like formula normalized
    if pair:
        base = 0.5 + hi * 0.035
    else:
        base = 0.20 + hi * 0.028 + lo * 0.012
        if suited:
            base += 0.06
        gap = hi - lo
        if gap == 1:
            base += 0.04
        elif gap == 2:
            base += 0.02
        elif gap > 3:
            base -= 0.03 * (gap - 3)
        if hi == RANK_VAL['A'] and lo == RANK_VAL['K']:
            base += 0.05
    return max(0.0, min(1.0, base))

def _postflop_strength(hole, board):
    # Monte Carlo-lite: compare hole to board via simple heuristic + drawing
    if not hole or not board:
        return 0.3
    hr = [_rank(c) for c in hole]
    hs = [_suit(c) for c in hole]
    br = [_rank(c) for c in board]
    bs = [_suit(c) for c in board]
    allr = hr + br
    alls = hs + bs

    # Pair / high card
    strength = 0.0
    # Pocket pair
    if hr[0] == hr[1]:
        strength += 0.55 + hr[0] * 0.02
    # Overcards
    else:
        top_board = max(br)
        if hr[0] > top_board and hr[1] > top_board:
            strength += 0.35
        elif hr[0] > top_board or hr[1] > top_board:
            strength += 0.22
        else:
            strength += 0.10

    # Made pairs on board
    for h in hr:
        if h in br:
            # count how many on board
            cnt = br.count(h)
            strength += 0.25 + 0.15 * cnt
    # Two pair / trips
    rank_counts = {}
    for r in allr:
        rank_counts[r] = rank_counts.get(r, 0) + 1
    trips = any(v >= 3 for v in rank_counts.values())
    two_pair = sum(1 for v in rank_counts.values() if v == 2) >= 2
    if trips:
        strength = max(strength, 0.85)
    if two_pair:
        strength = max(strength, 0.70)

    # Flush draw / flush
    suit_counts = {}
    for s in alls:
        suit_counts[s] = suit_counts.get(s, 0) + 1
    max_suit = max(suit_counts.values()) if suit_counts else 0
    if max_suit >= 5:
        strength = max(strength, 0.90)
    elif max_suit == 4:
        strength += 0.15

    # Straight draws
    uniq = sorted(set(allr))
    run = 1
    best_run = 1
    for i in range(1, len(uniq)):
        if uniq[i] == uniq[i-1] + 1:
            run += 1
            best_run = max(best_run, run)
        else:
            run = 1
    if best_run >= 5:
        strength = max(strength, 0.88)
    elif best_run == 4:
        strength += 0.12

    return max(0.0, min(1.0, strength))

def _bluff_frequency(pot_odds):
    # GTO-ish: bluff share proportional to bet/raise size
    return max(0.05, min(0.45, pot_odds))

def _choose_raise_amount(state, pot_fraction):
    current = state.get("current_bet", 0)
    min_raise = state.get("min_raise_to", current + 100)
    pot = max(1, state.get("pot", 0))
    stack = state.get("your_stack", 0)
    target = current + int(pot * pot_fraction)
    target = max(target, min_raise)
    # Round to nice increments
    if target < 500:
        target = ((target + 49) // 50) * 50
    else:
        target = ((target + 99) // 100) * 100
    if target >= stack:
        return stack
    return target

def _active_opponents(state):
    players = state.get("players", [])
    seat = state.get("seat_to_act", 0)
    cnt = 0
    for p in players:
        if p is None:
            continue
        if isinstance(p, dict):
            if p.get("seat") == seat:
                continue
            if p.get("folded"):
                continue
            st = p.get("stack", None)
            if st is not None and st <= 0:
                continue
            cnt += 1
        else:
            cnt += 1
    return max(1, cnt - 1 if cnt > 0 else 1)

def decide(game_state: dict) -> dict:
    try:
        street = game_state.get("street", "preflop")
        pot = max(1, game_state.get("pot", 0))
        owed = game_state.get("amount_owed", 0)
        can_check = game_state.get("can_check", False)
        stack = game_state.get("your_stack", 10000)
        current_bet = game_state.get("current_bet", 0)
        min_raise = game_state.get("min_raise_to", current_bet + 100)
        hole = _cards_from_state(game_state)
        board = game_state.get("community_cards") or []
        n_opps = _active_opponents(game_state)

        if owed <= 0 and not can_check:
            # No action available? default check/fold safety
            return {"action": "check"} if can_check else {"action": "fold"}

        if street == "preflop":
            strength = _preflop_strength(hole)
            pos_bonus = 0.0
            # Position: later seat = better
            seat = game_state.get("seat_to_act", 0)
            if seat >= 3:
                pos_bonus = 0.03
            strength = min(1.0, strength + pos_bonus)

            pot_odds = owed / (pot + owed) if owed > 0 else 0.0

            # Facing a raise
            if owed > 0:
                # Call threshold based on pot odds + implied
                call_thresh = pot_odds * 0.9
                # With multiple opponents, tighten
                if n_opps >= 3:
                    call_thresh += 0.05
                if strength >= 0.75:
                    # 3-bet / value raise
                    if random.random() < 0.6:
                        amt = _choose_raise_amount(game_state, 1.0)
                        if amt > current_bet:
                            return {"action": "raise", "amount": amt}
                    return {"action": "call"}
                if strength >= call_thresh:
                    # Mixed call/3-bet bluff
                    if random.random() < 0.08 and strength < 0.5:
                        amt = _choose_raise_amount(game_state, 1.0)
                        if amt > current_bet:
                            return {"action": "raise", "amount": amt}
                    return {"action": "call"}
                # Strong enough to consider a bluff-3bet
                if strength >= 0.45 and random.random() < 0.15:
                    amt = _choose_raise_amount(game_state, 1.0)
                    if amt > current_bet:
                        return {"action": "raise", "amount": amt}
                if random.random() < 0.85:
                    return {"action": "fold"}
                return {"action": "call"}
            else:
                # No bet yet: open or check
                if can_check and current_bet == 0 and street == "preflop":
                    pass
                # Bet sizing
                if strength >= 0.72:
                    if random.random() < 0.75:
                        amt = _choose_raise_amount(game_state, 0.8)
                        if amt > current_bet:
                            return {"action": "raise", "amount": amt}
                    return {"action": "check"} if can_check else {"action": "call"}
                if strength >= 0.55:
                    if random.random() < 0.5:
                        amt = _choose_raise_amount(game_state, 0.7)
                        if amt > current_bet:
                            return {"action": "raise", "amount": amt}
                    return {"action": "check"} if can_check else {"action": "call"}
                if strength >= 0.42:
                    if random.random() < 0.28:
                        amt = _choose_raise_amount(game_state, 0.7)
                        if amt > current_bet:
                            return {"action": "raise", "amount": amt}
                    return {"action": "check"} if can_check else {"action": "call"}
                # Weak: mostly check, occasionally bluff
                if random.random() < 0.06:
                    amt = _choose_raise_amount(game_state, 0.7)
                    if amt > current_bet:
                        return {"action": "raise", "amount": amt}
                return {"action": "check"} if can_check else {"action": "fold"}

        # Postflop
        strength = _postflop_strength(hole, board)
        pot_odds = owed / (pot + owed) if owed > 0 else 0.0

        if owed > 0:
            # Facing a bet
            if strength >= 0.72:
                if random.random() < 0.7:
                    amt = _choose_raise_amount(game_state, 1.0)
                    if amt > current_bet:
                        return {"action": "raise", "amount": amt}
                return {"action": "call"}
            if strength >= 0.50:
                call_thresh = pot_odds * 0.85
                if n_opps >= 3:
                    call_thresh += 0.05
                if strength >= call_thresh:
                    if random.random() < 0.15:
                        amt = _choose_raise_amount(game_state, 1.0)
                        if amt > current_bet:
                            return {"action": "raise", "amount": amt}
                    return {"action": "call"}
                if random.random() < 0.7:
                    return {"action": "fold"}
                return {"action": "call"}
            if strength >= 0.30:
                call_thresh = pot_odds * 0.75
                if random.random() < 0.25:
                    amt = _choose_raise_amount(game_state, 1.0)
                    if amt > current_bet:
                        return {"action": "raise", "amount": amt}
                if strength >= call_thresh:
                    return {"action": "call"}
                if random.random() < 0.85:
                    return {"action": "fold"}
                return {"action": "call"}
            # Weak: mostly fold, small bluff-raise freq
            if random.random() < 0.08:
                amt = _choose_raise_amount(game_state, 1.0)
                if amt > current_bet:
                    return {"action": "raise", "amount": amt}
            if pot_odds < 0.20 and random.random() < 0.10:
                return {"action": "call"}
            return {"action": "fold"}

        # No bet yet
        if strength >= 0.72:
            if random.random() < 0.75:
                amt = _choose_raise_amount(game_state, 0.7)
                if amt > current_bet:
                    return {"action": "raise", "amount": amt}
            return {"action": "check"}
        if strength >= 0.55:
            if random.random() < 0.55:
                amt = _choose_raise_amount(game_state, 0.65)
                if amt > current_bet:
                    return {"action": "raise", "amount": amt}
            return {"action": "check"}
        if strength >= 0.40:
            if random.random() < 0.30:
                amt = _choose_raise_amount(game_state, 0.65)
                if amt > current_bet:
                    return {"action": "raise", "amount": amt}
            return {"action": "check"}
        # Weak: occasional bluff
        if random.random() < 0.10:
            amt = _choose_raise_amount(game_state, 0.7)
            if amt > current_bet:
                return {"action": "raise", "amount": amt}
        return {"action": "check"}

    except Exception:
        # Safe fallback
        try:
            if game_state.get("can_check"):
                return {"action": "check"}
            return {"action": "fold"}
        except Exception:
            return {"action": "fold"}
