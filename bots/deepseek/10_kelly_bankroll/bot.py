import eval7
import random

# ---------------------------------------------------------------------------
# Kelly-criterion poker bot.
#   - Estimates equity via eval7 Monte Carlo (with a fast preflop heuristic).
#   - Converts equity into an edge vs. the pot odds / call cost.
#   - Sizes bets as fractional-Kelly fraction of the effective stack.
# ---------------------------------------------------------------------------

RANKS = "23456789TJQKA"
RANK_VAL = {r: i for i, r in enumerate(RANKS, start=2)}  # 2..14

# Fraction of full Kelly used for safety.
KELLY_FRACTION = 0.35
# Above this equity when opponent is all-in we never fold.
VERY_HIGH_EQ = 0.72
# Minimum edge to consider betting for value.
MIN_BET_EDGE = 0.04
# Never shove unless equity genuinely dominant.
SHOVE_EQ = 0.85


def _make_cards(cards):
    return [eval7.Card(c) for c in cards]


def _preflop_bucket_strength(hole):
    """Cheap preflop equity proxy in [0,1] for the given 2-card hand."""
    r1, s1 = hole[0][0], hole[0][1]
    r2, s2 = hole[1][0], hole[1][1]
    v1, v2 = RANK_VAL[r1], RANK_VAL[r2]
    hi, lo = max(v1, v2), min(v1, v2)
    suited = (s1 == s2)
    pair = (v1 == v2)

    if pair:
        # pairs: AA ~ 0.85, 22 ~ 0.50
        return 0.50 + (hi - 2) / 12.0 * 0.35
    # High card strength
    base = (hi - 2) / 12.0 * 0.28 + (lo - 2) / 12.0 * 0.16
    # Connectedness
    gap = hi - lo
    if gap == 1:
        base += 0.05
    elif gap == 2:
        base += 0.03
    elif gap == 3:
        base += 0.015
    # Suited bonus, A-x bonus, Broadway bonus
    if suited:
        base += 0.04
    if hi == 14:
        base += 0.05
    if lo >= 10:
        base += 0.03
    return max(0.10, min(0.85, 0.30 + base))


def _monte_carlo_equity(my_cards, community, n_opponents, n_iters=350):
    """Returns (equity, n_live_opponents_actually_simulated)."""
    deck = eval7.Deck()
    used = set(my_cards) | set(community)
    for c in list(used):
        deck.cards.remove(eval7.Card(c))

    my_hand = _make_cards(my_cards)
    board = _make_cards(community)

    n_needed_board = 5 - len(board)
    n_total_draw = n_needed_board + 2 * n_opponents

    if len(deck.cards) < n_total_draw:
        n_opponents = max(1, (len(deck.cards) - n_needed_board) // 2)
        n_total_draw = n_needed_board + 2 * n_opponents

    wins = 0.0
    n = n_iters
    for _ in range(n):
        deck.shuffle()
        draw = deck.cards[:n_total_draw]
        idx = 0
        extra_board = draw[idx:idx + n_needed_board]
        idx += n_needed_board
        full_board = board + extra_board
        my_score = eval7.evaluate(my_hand + full_board)
        best_opp = -1
        for k in range(n_opponents):
            opp_cards = draw[idx:idx + 2]
            idx += 2
            opp_score = eval7.evaluate(opp_cards + full_board)
            if opp_score > best_opp:
                best_opp = opp_score
        if my_score > best_opp:
            wins += 1.0
        elif my_score == best_opp:
            wins += 0.5
    return wins / n, n_opponents


def _count_active_opponents(players, my_seat):
    n = 0
    for p in players:
        if p.get("seat") == my_seat:
            continue
        stack = p.get("stack", 0)
        folded = p.get("folded", False)
        allin = p.get("all_in", False)
        # still in hand if not folded
        if not folded and not allin and stack > 0:
            n += 1
        elif allin:
            n += 1
    return max(1, n)


def _estimate_equity(gs):
    my_cards = gs["your_cards"]
    community = gs["community_cards"]
    street = gs["street"]
    my_seat = gs["seat_to_act"]
    players = gs.get("players", [])

    n_opp = _count_active_opponents(players, my_seat)
    n_opp = min(n_opp, 5)

    if street == "preflop" and len(community) == 0:
        base = _preflop_bucket_strength(my_cards)
        # shrink toward fair share as opponents increase
        fair = 1.0 / (n_opp + 1)
        eq = fair + (base - 0.5) * (0.85)
        return max(0.02, min(0.98, eq))

    try:
        eq, _ = _monte_carlo_equity(my_cards, community, n_opp, n_iters=320)
    except Exception:
        eq = _preflop_bucket_strength(my_cards)
    return eq


def _pot_odds_to_call(gs):
    owed = gs["amount_owed"]
    pot = gs["pot"]
    if owed <= 0:
        return 0.0
    return owed / (pot + owed)


def decide(game_state: dict) -> dict:
    gs = game_state
    my_stack = gs["your_stack"]
    pot = max(1, gs["pot"])
    owed = gs["amount_owed"]
    can_check = gs["can_check"]
    min_raise_to = gs["min_raise_to"]
    current_bet = gs["current_bet"]
    street = gs["street"]

    # ---------------------------------------------------------------
    # Estimate equity.
    # ---------------------------------------------------------------
    equity = _estimate_equity(gs)

    # Effective chips we can actually risk.
    # ---------------------------------------------------------------
    # --- All-in / call decisions -----------------------------------
    if owed > 0:
        pot_odds = _pot_odds_to_call(gs)
        # Kelly-style: expected growth favors calling when
        #   equity*pot_payoff - (1-equity)*cost > 0
        # Pot-odds comparison is the risk-of-ruin-safe version.
        # Add a safety margin.
        needed = pot_odds
        # Slight discount for variance and future streets.
        safety = 1.06
        if equity > VERY_HIGH_EQ:
            # Always continue with monster hands.
            pass
        elif equity < needed * safety:
            return {"action": "fold"}

        # If we have a real edge and stack is short, commit.
        if my_stack > 0 and owed >= 0.5 * my_stack and equity > 0.60:
            if equity >= SHOVE_EQ:
                return {"action": "all_in"}
            return {"action": "call"} if owed >= min_raise_to else {"action": "call"}
        return {"action": "call"}

    # owed == 0: can_check is True (or we can raise).
    # ---------------------------------------------------------------
    # Edge over "check and go to showdown" baseline.
    fair_share = 1.0 / (2 + gs.get("pot", 0) * 0)  # neutral
    # Realistic baseline: betting only makes sense if our equity
    # meaningfully exceeds the "indifference" point.
    if equity <= 0.5:
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    # Convert equity advantage to an edge term in [0,1].
    # Kelly bet fraction of the stack for a bet with even payoff is
    #   2p - 1 ; for pot-sized payoff use a scaled version.
    edge = max(0.0, 2.0 * equity - 1.0)
    if edge < MIN_BET_EDGE:
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    # Fractional Kelly sizing.
    kelly_frac = KELLY_FRACTION * edge

    # Map into a bet size relative to the pot.
    # Bigger edges -> pot-sized or larger bets; small edges -> small probes.
    bet_fraction_of_pot = min(2.0, 0.5 + 2.0 * edge)
    target_bet = int(pot * bet_fraction_of_pot)

    # Also cap by Kelly fraction of stack.
    kelly_cap = int(my_stack * kelly_frac)
    target_bet = max(target_bet, 0)
    target_bet = min(target_bet, kelly_cap if kelly_cap > 0 else target_bet)

    # Never bet the whole stack without a monster.
    hard_cap = int(my_stack * (0.85 if equity < SHOVE_EQ else 0.95))
    target_bet = min(target_bet, hard_cap)

    # Respect minimum raise.
    raise_to = my_stack + gs["your_bet_this_street"] - my_stack  # placeholder
    # current_bet is highest bet this street; our total would be current_bet + delta
    desired_total = current_bet + max(min_raise_to - current_bet, 0)
    # We want total raise = my current street contribution + new chips.
    # Easiest: total bet target = your_bet_this_street + target_bet
    total_to = gs["your_bet_this_street"] + target_bet
    if total_to < min_raise_to:
        # bump to minimum raise if our sizing undershoots but still positive edge
        total_to = min_raise_to
        # Sanity: don't exceed stack.
        if total_to - gs["your_bet_this_street"] > my_stack:
            total_to = gs["your_bet_this_street"] + my_stack

    chips_added = total_to - gs["your_bet_this_street"]
    if chips_added <= 0:
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    # If the sizing is basically a shove and edge is dominant, shove.
    if equity >= SHOVE_EQ and chips_added >= 0.7 * my_stack:
        return {"action": "all_in"}

    # If forced to add more than stack, all-in only with big edge.
    if chips_added >= my_stack:
        if equity >= SHOVE_EQ:
            return {"action": "all_in"}
        # Otherwise size down to a call-like check/fold instead.
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    if total_to < min_raise_to:
        if can_check:
            return {"action": "check"}
        return {"action": "fold"}

    return {"action": "raise", "amount": int(total_to)}
