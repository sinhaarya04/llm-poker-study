import random
import eval7

_RANKS = "23456789TJQKA"
_SUITS = "shdc"
_FULL_DECK = [r + s for r in _RANKS for s in _SUITS]


def _card_to_eval7(card):
    # eval7 uses same format: rank + suit
    return eval7.Card(card)


def _monte_carlo_equity(hole, board, num_opponents, iterations, time_limit=1.4):
    import time
    start = time.time()

    known = set(hole) | set(board)
    remaining = [c for c in _FULL_DECK if c not in known]

    hole_eval = [_card_to_eval7(c) for c in hole]
    board_eval = [_card_to_eval7(c) for c in board]

    wins = 0
    ties = 0
    total = 0

    # adaptive iteration cap based on opponents
    max_iters = iterations

    for _ in range(max_iters):
        if time.time() - start > time_limit:
            break
        random.shuffle(remaining)
        idx = 0
        # deal remaining board cards
        needed_board = 5 - len(board)
        extra_board = remaining[idx:idx + needed_board]
        idx += needed_board

        # deal opponent hands
        opp_holes = []
        ok = True
        for _o in range(num_opponents):
            if idx + 2 > len(remaining):
                ok = False
                break
            opp_holes.append(remaining[idx:idx + 2])
            idx += 2
        if not ok:
            break

        full_board = board + extra_board
        board_cards = board_eval + [_card_to_eval7(c) for c in extra_board]

        my_hand = eval7.Hand(hole_eval + board_cards)
        my_rank = my_hand.evaluate()

        best_opp = None
        for oh in opp_holes:
            opp_eval = [_card_to_eval7(c) for c in oh]
            oh_hand = eval7.Hand(opp_eval + board_cards)
            r = oh_hand.evaluate()
            if best_opp is None or r < best_opp:
                best_opp = r

        total += 1
        if best_opp is None:
            wins += 1
        elif my_rank < best_opp:
            wins += 1
        elif my_rank == best_opp:
            ties += 1

    if total == 0:
        return 0.5
    return (wins + 0.5 * ties) / total


def _estimate_opponents(players, seat_to_act):
    count = 0
    for p in players:
        try:
            seat = p.get("seat")
            if seat == seat_to_act:
                continue
            status = p.get("status", "active")
            if status in ("folded", "out", "sitting_out"):
                continue
            # if stack info unavailable, assume active
            count += 1
        except Exception:
            count += 1
    if count < 1:
        count = 1
    if count > 5:
        count = 5
    return count


def _active_opponents_still_in(action_log, players, seat_to_act):
    folded = set()
    for entry in action_log:
        try:
            if entry.get("action") == "fold":
                folded.add(entry.get("seat"))
        except Exception:
            pass
    count = 0
    for p in players:
        try:
            seat = p.get("seat")
            if seat == seat_to_act:
                continue
            status = p.get("status", "active")
            if seat in folded or status in ("folded", "out", "sitting_out"):
                continue
            count += 1
        except Exception:
            count += 1
    return max(1, min(count, 5))


def decide(game_state):
    try:
        return _decide(game_state)
    except Exception:
        # safe fallback
        if game_state.get("can_check"):
            return {"action": "check"}
        if game_state.get("amount_owed", 0) == 0:
            return {"action": "check"} if game_state.get("can_check") else {"action": "fold"}
        return {"action": "fold"}


def _decide(gs):
    street = gs.get("street", "preflop")
    hole = gs.get("your_cards", [])
    board = gs.get("community_cards", [])
    pot = int(gs.get("pot", 0))
    amount_owed = int(gs.get("amount_owed", 0))
    can_check = bool(gs.get("can_check", False))
    min_raise_to = int(gs.get("min_raise_to", 0))
    current_bet = int(gs.get("current_bet", 0))
    your_stack = int(gs.get("your_stack", 10000))
    your_bet = int(gs.get("your_bet_this_street", 0))
    players = gs.get("players", [])
    seat_to_act = gs.get("seat_to_act", 0)
    action_log = gs.get("action_log", [])

    if not hole or len(hole) != 2:
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    # number of active opponents
    if street == "preflop":
        # use all active players
        num_opp = _active_opponents_still_in(action_log, players, seat_to_act)
        num_opp = max(1, min(num_opp, 5))
    else:
        num_opp = _active_opponents_still_in(action_log, players, seat_to_act)
        num_opp = max(1, min(num_opp, 5))

    # Monte Carlo budget: keep under ~1.5s
    if street == "preflop":
        iterations = 500 if num_opp <= 2 else (350 if num_opp <= 4 else 250)
    elif street == "flop":
        iterations = 800 if num_opp <= 2 else (500 if num_opp <= 4 else 350)
    elif street == "turn":
        iterations = 1200
    else:  # river
        iterations = 2000

    equity = _monte_carlo_equity(hole, board, num_opp, iterations)

    # Pot odds for calling
    call_cost = amount_owed
    pot_after_call = pot + call_cost
    if call_cost > 0:
        pot_odds = call_cost / (pot + call_cost)
    else:
        pot_odds = 0.0

    # Account for future streets with a small equity premium (implied odds / risk premium)
    # On later streets, we require higher edge to call because opponents have stronger ranges.
    if street == "preflop":
        edge_margin = 0.02
    elif street == "flop":
        edge_margin = 0.03
    elif street == "turn":
        edge_margin = 0.04
    else:
        edge_margin = 0.05

    # Decide
    if can_check and call_cost == 0:
        # we can check. Consider betting for value if equity strong.
        # Bet sizing based on equity vs break-even (opponent folds / value)
        # value threshold: equity strong versus 1 opponent
        if equity > 0.62:
            # strong value bet
            size_frac = 0.6 if equity > 0.75 else 0.45
            target = int(pot * size_frac) + your_bet
            # round to reasonable
            amount = max(min_raise_to, target)
            amount = min(amount, your_stack + your_bet)
            if amount >= min_raise_to and amount < your_stack + your_bet:
                return {"action": "raise", "amount": int(amount)}
            elif equity > 0.8 and your_stack + your_bet >= min_raise_to:
                # push all-in on monsters
                return {"action": "all_in"}
        if equity > 0.72 and min_raise_to > your_bet + pot * 0.3:
            # occasional smaller bet
            pass
        return {"action": "check"}

    # We are facing a bet (or not check-able, meaning we owe something)
    if call_cost == 0:
        # should not happen if not can_check, but be safe
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    # Compare equity to pot odds + margin
    if equity >= pot_odds + edge_margin:
        # Consider raising
        # Raise size as function of equity edge
        edge = equity - pot_odds
        if equity > 0.70 and amount_owed < your_stack * 0.7:
            # raise for value
            raise_size = int(pot * (0.4 + edge))
            raise_to = current_bet + raise_size
            raise_to = max(raise_to, min_raise_to)
            # cap
            max_total = your_stack + your_bet
            if raise_to >= max_total:
                return {"action": "all_in"}
            if raise_to >= min_raise_to:
                return {"action": "raise", "amount": int(raise_to)}
        return {"action": "call"}

    # Not enough equity: call if pot odds great and equity close
    if equity >= pot_odds - 0.01 and call_cost <= pot * 0.25:
        return {"action": "call"}

    # otherwise fold
    if can_check:
        return {"action": "check"}
    return {"action": "fold"}
