import random

RANKS = "23456789TJQKA"
RANK_VAL = {r: i for i, r in enumerate(RANKS, start=2)}

# Preflop push thresholds (effective stack in big blinds -> min hand strength)
# Hand strength score: pair=high, suited/connected bonuses.

def _cards_ranks(cards):
    return [c[0] for c in cards]

def _hand_score(hole):
    r1, r2 = hole[0][0], hole[1][0]
    s1, s2 = hole[0][1], hole[1][1]
    v1, v2 = RANK_VAL[r1], RANK_VAL[r2]
    hi, lo = max(v1, v2), min(v1, v2)
    suited = (s1 == s2)
    if hi == lo:
        # Pairs: strong
        return 100 + hi * 2
    score = hi * 3 + lo
    if suited:
        score += 8
    gap = hi - lo
    if gap == 1:
        score += 4
    elif gap == 2:
        score += 2
    if hi == 14:
        score += 4
    return score

def _position_factor(seat_to_act, players):
    n = len([p for p in players if not p.get("folded")] ) if players else 6
    # Later position = closer to button. Use num players (approx).
    # seat_to_act near end -> later
    return seat_to_act

def _num_active(players):
    if not players:
        return 6
    return sum(1 for p in players if not p.get("folded", False))

def decide(game_state: dict) -> dict:
    try:
        street = game_state.get("street", "preflop")
        your_cards = game_state.get("your_cards", [])
        your_stack = game_state.get("your_stack", 0)
        pot = game_state.get("pot", 0)
        amount_owed = game_state.get("amount_owed", 0)
        can_check = game_state.get("can_check", False)
        current_bet = game_state.get("current_bet", 0)
        min_raise_to = game_state.get("min_raise_to", 0)
        players = game_state.get("players", [])
        seat = game_state.get("seat_to_act", 0)
        community = game_state.get("community_cards", [])

        if not your_cards or len(your_cards) < 2:
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

        # Big blind value approx
        bb = 100

        if street == "preflop":
            score = _hand_score(your_cards)
            active = _num_active(players)
            # Position: assume seats 0..5, button / late = larger index near end.
            late = seat >= 4 or active <= 2
            very_late = active <= 2

            eff_stack_bb = max(1, your_stack) / bb

            # Threshold adjusts with position
            if very_late:
                threshold = 22
            elif late:
                threshold = 32
            else:
                threshold = 45

            # If very short, push wider
            if eff_stack_bb < 6:
                threshold -= 12
            elif eff_stack_bb < 10:
                threshold -= 6

            # Facing a big bet
            if amount_owed > 0:
                # If already committed much, tighten
                pot_odds_ok = amount_owed <= your_stack * 0.4
                if score >= threshold and pot_odds_ok:
                    return {"action": "all_in"}
                # Cheap call with decent hand
                if amount_owed <= bb * 2 and score >= threshold - 10:
                    return {"action": "call"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}
            else:
                # No bet to us (we're BB/first)
                if score >= threshold:
                    return {"action": "all_in"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}

        # Post-flop: evaluate made hands / draws
        rank_counts = {}
        for c in your_cards + community:
            r = c[0]
            rank_counts[r] = rank_counts.get(r, 0) + 1

        my_ranks = [c[0] for c in your_cards]
        board_ranks = [c[0] for c in community]

        # Pair with board / pocket pair / two pair / trips detection
        hole_ranks = my_ranks
        all_vals = [RANK_VAL[r] for r in board_ranks]

        strength = 0
        # Pocket pair
        if my_ranks[0] == my_ranks[1]:
            pv = RANK_VAL[my_ranks[0]]
            if pv >= 10:
                strength = 3
            elif pv >= 7:
                strength = 2
            else:
                strength = 1

        # Made pair with board
        for r in hole_ranks:
            if r in board_ranks:
                if RANK_VAL[r] >= 12:
                    strength = max(strength, 3)
                else:
                    strength = max(strength, 2)

        # Two pair / trips via combined counts
        rc = {}
        for c in your_cards + community:
            rc[c[0]] = rc.get(c[0], 0) + 1
        if any(v >= 3 for v in rc.values()):
            strength = max(strength, 4)
        trips_hole = False
        for r in hole_ranks:
            if rc.get(r, 0) >= 3:
                trips_hole = True
        if trips_hole:
            strength = max(strength, 5)

        # Flush draw
        suit_counts = {}
        for c in your_cards + community:
            s = c[1]
            suit_counts[s] = suit_counts.get(s, 0) + 1
        flush_draw = False
        if len(community) >= 3:
            for s, cnt in suit_counts.items():
                if cnt >= 4:
                    # Check if we contribute to it
                    my_suits = [c[1] for c in your_cards]
                    if s in my_suits:
                        flush_draw = True

        # Straight draw (rough): 4 to a straight
        vals = sorted(set([RANK_VAL[r] for r in (board_ranks + my_ranks)]))
        straight_draw = False
        if len(vals) >= 4:
            # check any 4 consecutive within window of 5
            for i in range(len(vals) - 3):
                if vals[i + 3] - vals[i] <= 4:
                    # ensure we own part
                    straight_draw = True
                    break

        # Decide
        if amount_owed > 0:
            pot_odds = amount_owed / max(1, pot + amount_owed)
            # Strong hand: commit
            if strength >= 4:
                return {"action": "all_in"} if your_stack <= pot * 3 else {"action": "raise", "amount": min_raise_to}
            if strength >= 3:
                if pot_odds <= 0.4:
                    return {"action": "call"}
                if amount_owed <= pot * 0.5:
                    return {"action": "call"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}
            if strength == 2:
                if pot_odds <= 0.25:
                    return {"action": "call"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}
            # Draws
            if flush_draw or straight_draw:
                if pot_odds <= 0.3 and amount_owed <= your_stack * 0.25:
                    return {"action": "call"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}
        else:
            # No bet to us
            if strength >= 4:
                if your_stack <= pot * 2:
                    return {"action": "all_in"}
                return {"action": "raise", "amount": max(min_raise_to, pot)}
            if strength >= 3:
                if pot > 0:
                    return {"action": "raise", "amount": max(min_raise_to, int(pot * 0.7))}
                return {"action": "check"}
            if flush_draw or straight_draw:
                if pot > 0 and your_stack > pot * 2:
                    return {"action": "raise", "amount": max(min_raise_to, int(pot * 0.5))}
                return {"action": "check"}
            return {"action": "check"}

    except Exception:
        # Safe fallback
        try:
            if game_state.get("can_check"):
                return {"action": "check"}
        except Exception:
            pass
        return {"action": "fold"}
