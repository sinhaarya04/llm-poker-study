import random
from itertools import combinations

RANKS = "23456789TJQKA"
RANK_VAL = {r: i for i, r in enumerate(RANKS, start=2)}

def card_rank(c):
    return RANK_VAL[c[0]]

def card_suit(c):
    return c[1]

def preflop_strength(hole):
    r1, r2 = card_rank(hole[0]), card_rank(hole[1])
    s1, s2 = card_suit(hole[0]), card_suit(hole[1])
    hi, lo = max(r1, r2), min(r1, r2)
    suited = s1 == s2
    pair = r1 == r2
    if pair:
        return 0.5 + (hi - 2) / 24.0 * 0.5
    # base on high card
    base = (hi - 2) / 12.0 * 0.35 + (lo - 2) / 12.0 * 0.15
    gap = hi - lo
    if gap == 1:
        base += 0.08
    elif gap == 2:
        base += 0.03
    elif gap >= 4:
        base -= 0.05
    if suited:
        base += 0.08
    if hi == 14:
        base += 0.05
    return max(0.0, min(1.0, base))

def evaluate_seven(cards):
    # simple heuristic hand rank
    vals = sorted([card_rank(c) for c in cards], reverse=True)
    suits = [card_suit(c) for c in cards]
    from collections import Counter
    vc = Counter(vals)
    sc = Counter(suits)
    flush_suit = None
    for s, n in sc.items():
        if n >= 5:
            flush_suit = s
            break
    straight_high = 0
    uniq = sorted(set(vals), reverse=True)
    if 14 in uniq:
        uniq2 = uniq + [1]
    else:
        uniq2 = uniq
    run = 1
    for i in range(1, len(uniq2)):
        if uniq2[i-1] - uniq2[i] == 1:
            run += 1
            if run >= 5:
                straight_high = max(straight_high, uniq2[i-4])
        else:
            run = 1
    # counts
    counts = sorted(vc.values(), reverse=True)
    if flush_suit:
        fvals = sorted([card_rank(c) for c in cards if card_suit(c) == flush_suit], reverse=True)
        frun = 1
        fstraight = 0
        for i in range(1, len(fvals)):
            if fvals[i-1] - fvals[i] == 1:
                frun += 1
                if frun >= 5:
                    fstraight = max(fstraight, fvals[i-4])
            else:
                frun = 1
        if fstraight:
            return (8, fstraight)
        return (5, tuple(fvals[:5]))
    if counts[0] == 4:
        quad = [v for v, n in vc.items() if n == 4][0]
        kicker = max(v for v in vals if v != quad)
        return (7, quad, kicker)
    if counts[0] == 3 and len(counts) > 1 and counts[1] >= 2:
        trip = [v for v, n in vc.items() if n == 3][0]
        pair = max(v for v, n in vc.items() if n == 2 and v != trip)
        return (6, trip, pair)
    if straight_high:
        return (4, straight_high)
    if counts[0] == 3:
        trip = [v for v, n in vc.items() if n == 3][0]
        kickers = sorted([v for v in vals if v != trip], reverse=True)[:2]
        return (3, trip, tuple(kickers))
    if counts[0] == 2 and len(counts) > 1 and counts[1] == 2:
        pairs = sorted([v for v, n in vc.items() if n == 2], reverse=True)[:2]
        kicker = max(v for v in vals if v not in pairs)
        return (2, tuple(pairs), kicker)
    if counts[0] == 2:
        pair = [v for v, n in vc.items() if n == 2][0]
        kickers = sorted([v for v in vals if v != pair], reverse=True)[:3]
        return (1, pair, tuple(kickers))
    return (0, tuple(vals[:5]))

def make_deck(exclude):
    deck = []
    for r in RANKS:
        for s in "shdc":
            c = r + s
            if c not in exclude:
                deck.append(c)
    return deck

def estimate_equity(hole, board, num_opp, iters=80):
    exclude = set(hole) | set(board)
    deck = make_deck(exclude)
    needed_board = 5 - len(board)
    wins = 0
    ties = 0
    total = 0
    if needed_board < 0:
        needed_board = 0
    # quick preflop: use heuristics
    for _ in range(iters):
        random.shuffle(deck)
        idx = 0
        sim_board = list(board)
        for _ in range(needed_board):
            sim_board.append(deck[idx]); idx += 1
        my = evaluate_seven(hole + sim_board)
        best_opp = None
        all_opp = []
        for _ in range(num_opp):
            oh = [deck[idx], deck[idx+1]]; idx += 2
            ov = evaluate_seven(oh + sim_board)
            all_opp.append(ov)
        if not all_opp:
            wins += 1
            total += 1
            continue
        maxo = max(all_opp)
        if my > maxo:
            wins += 1
        elif my == maxo:
            ties += 1
        total += 1
    if total == 0:
        return 0.5
    return (wins + ties * 0.5) / total

def opponent_model(players, seat_to_act):
    # Determine number of active opponents (public info only)
    active = 0
    for p in players:
        if p.get("seat") == seat_to_act:
            continue
        stack = p.get("stack", 0)
        folded = p.get("folded", False)
        if stack > 0 and not folded:
            active += 1
    return max(1, active)

def decide(game_state):
    try:
        street = game_state.get("street", "preflop")
        hole = game_state.get("your_cards", [])
        board = game_state.get("community_cards", [])
        pot = game_state.get("pot", 0)
        owed = game_state.get("amount_owed", 0)
        current_bet = game_state.get("current_bet", 0)
        min_raise_to = game_state.get("min_raise_to", 0)
        stack = game_state.get("your_stack", 0)
        can_check = game_state.get("can_check", False)
        players = game_state.get("players", [])
        seat = game_state.get("seat_to_act", 0)
        my_bet = game_state.get("your_bet_this_street", 0)

        if not hole or len(hole) < 2:
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

        num_opp = opponent_model(players, seat)

        if street == "preflop":
            strength = preflop_strength(hole)
            # adjust by pot odds
            if owed > 0:
                pot_odds = owed / (pot + owed) if (pot + owed) > 0 else 1.0
            else:
                pot_odds = 0.0
            # Strong hands: raise
            if strength >= 0.78:
                # 3-bet or open
                if current_bet == 0 or owed == 0:
                    target = max(min_raise_to, int(pot * 1.0) + 100)
                    target = min(target, stack)
                    if target >= min_raise_to and target > 0:
                        return {"action": "raise", "amount": target}
                    elif can_check:
                        return {"action": "check"}
                else:
                    target = max(min_raise_to, int(current_bet * 3) + 100)
                    target = min(target, stack)
                    if target >= min_raise_to:
                        return {"action": "raise", "amount": target}
                return {"action": "call"}
            elif strength >= 0.60:
                if owed == 0:
                    # open
                    target = max(min_raise_to, 300)
                    target = min(target, stack)
                    if target >= min_raise_to:
                        return {"action": "raise", "amount": target}
                    return {"action": "check"}
                else:
                    if pot_odds < strength * 0.9 or owed <= 200:
                        return {"action": "call"}
                    return {"action": "fold"}
            elif strength >= 0.42:
                if owed == 0:
                    return {"action": "check"}
                if owed <= 150:
                    return {"action": "call"}
                return {"action": "fold"}
            else:
                if owed == 0:
                    return {"action": "check"}
                return {"action": "fold"}

        # Postflop
        # Equity estimate
        iters = 60 if street == "flop" else (70 if street == "turn" else 80)
        # For faster decisions on river small iterations
        equity = estimate_equity(hole, board, num_opp, iters=iters)

        if owed > 0:
            pot_odds = owed / (pot + owed)
        else:
            pot_odds = 0.0

        # Decide
        made_hand_rank = evaluate_seven(hole + board) if len(board) >= 3 else (0,)
        strength_category = made_hand_rank[0] if made_hand_rank else 0

        if equity >= 0.80:
            if owed == 0:
                target = max(min_raise_to, int(pot * 0.75) + 100)
                target = min(target, stack)
                if target >= min_raise_to and target > current_bet:
                    return {"action": "raise", "amount": target}
                return {"action": "check"}
            else:
                # raise
                target = max(min_raise_to, int(current_bet + owed * 3))
                target = min(target, stack)
                if target >= min_raise_to:
                    return {"action": "raise", "amount": target}
                return {"action": "call"}

        elif equity >= 0.62:
            if owed == 0:
                if strength_category >= 2 or random.random() < 0.5:
                    target = max(min_raise_to, int(pot * 0.55) + 100)
                    target = min(target, stack)
                    if target >= min_raise_to and target > current_bet:
                        return {"action": "raise", "amount": target}
                return {"action": "check"}
            else:
                # call/raise mixed
                if equity > pot_odds + 0.15 and strength_category >= 3:
                    target = max(min_raise_to, int(current_bet + owed * 2.5))
                    target = min(target, stack)
                    if target >= min_raise_to:
                        return {"action": "raise", "amount": target}
                if equity > pot_odds:
                    return {"action": "call"}
                if owed <= 100:
                    return {"action": "call"}
                return {"action": "fold"}

        elif equity >= 0.45:
            if owed == 0:
                if strength_category >= 3 and random.random() < 0.35:
                    target = max(min_raise_to, int(pot * 0.5) + 100)
                    target = min(target, stack)
                    if target >= min_raise_to and target > current_bet:
                        return {"action": "raise", "amount": target}
                return {"action": "check"}
            else:
                if equity >= pot_odds + 0.05:
                    return {"action": "call"}
                if owed <= 80:
                    return {"action": "call"}
                return {"action": "fold"}

        elif equity >= 0.28:
            if owed == 0:
                return {"action": "check"}
            else:
                # implied odds for draws
                if equity >= pot_odds:
                    return {"action": "call"}
                if owed <= 60 and (strength_category >= 2 or len(board) <= 3):
                    return {"action": "call"}
                return {"action": "fold"}

        else:
            if owed == 0:
                # occasional bluff
                if random.random() < 0.06 and len(board) >= 3:
                    target = max(min_raise_to, int(pot * 0.6) + 100)
                    target = min(target, stack)
                    if target >= min_raise_to and target > current_bet:
                        return {"action": "raise", "amount": target}
                return {"action": "check"}
            else:
                if owed == 0:
                    return {"action": "check"}
                if owed <= 50 and equity > 0.15:
                    return {"action": "call"}
                return {"action": "fold"}

    except Exception:
        # safe fallback
        try:
            if game_state.get("can_check", False):
                return {"action": "check"}
        except Exception:
            pass
        return {"action": "fold"}
