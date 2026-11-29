import math
import random
import time

import eval7


# Fractional Kelly limits variance and accounts for imperfect equity estimates.
KELLY_FRACTION = 0.25
MAX_REGULAR_STACK_FRACTION = 0.35
ALL_IN_EQUITY = 0.90
SIMULATION_SECONDS = 0.15
MAX_SIMULATIONS = 1800

_DECK = tuple(
    eval7.Card(rank + suit)
    for rank in "23456789TJQKA"
    for suit in "shdc"
)
_RNG = random.Random()


def _integer(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _opponents(state):
    """Infer opponents still in this hand from public flags and the action log."""
    hero = _integer(state.get("seat_to_act"), -1)
    folded = {
        _integer(entry.get("seat"), -2)
        for entry in state.get("action_log", [])
        if isinstance(entry, dict)
        and str(entry.get("action", "")).lower() == "fold"
    }

    players = state.get("players") or []
    if not players:
        return 5

    count = 0
    for index, player in enumerate(players):
        if not isinstance(player, dict):
            continue

        seat = _integer(player.get("seat", player.get("seat_id", index)), index)
        if seat == hero or seat in folded:
            continue

        status = str(player.get("status", "")).lower()
        if status in {"folded", "fold", "out", "eliminated", "sitting_out"}:
            continue
        if player.get("folded") or player.get("is_folded"):
            continue
        if player.get("in_hand") is False:
            continue
        if player.get("is_in_hand") is False:
            continue

        # A zero stack may represent an opponent already all-in.
        count += 1

    return min(count, 5)


def _equity(hole_strings, board_strings, opponents):
    """
    Monte Carlo showdown equity against uniformly distributed legal hands.
    Split pots count fractionally. Return equity and its standard error.

    This is a baseline range model, not an exact prediction of opponents'
    betting ranges. The decision layer applies an additional safety discount.
    """
    if len(hole_strings) != 2 or len(board_strings) > 5:
        raise ValueError("Invalid card count")

    hole = [eval7.Card(card) for card in hole_strings]
    board = [eval7.Card(card) for card in board_strings]
    known = hole + board
    if len(set(known)) != len(known):
        raise ValueError("Duplicate cards")

    if opponents == 0:
        return 1.0, 0.0

    deck = [card for card in _DECK if card not in set(known)]
    missing = 5 - len(board)
    draw_count = missing + 2 * opponents
    deadline = time.perf_counter() + SIMULATION_SECONDS

    total = 0.0
    total_squared = 0.0
    samples = 0

    for iteration in range(MAX_SIMULATIONS):
        if iteration % 16 == 0 and time.perf_counter() >= deadline:
            break

        draw = _RNG.sample(deck, draw_count)
        full_board = board + draw[:missing]
        hero_score = eval7.evaluate(hole + full_board)

        tied = 1
        beaten = False
        offset = missing
        for _ in range(opponents):
            score = eval7.evaluate(draw[offset:offset + 2] + full_board)
            offset += 2
            if score > hero_score:
                beaten = True
                break
            if score == hero_score:
                tied += 1

        share = 0.0 if beaten else 1.0 / tied
        total += share
        total_squared += share * share
        samples += 1

    if samples < 2:
        return 0.0, 0.5

    mean = total / samples
    variance = max(
        0.0,
        (total_squared - samples * mean * mean) / (samples - 1),
    )
    return mean, math.sqrt(variance / samples)


def _range_discount(state, opponents, owed, pot):
    """Conservatively compensate for using random opponent ranges."""
    hero = _integer(state.get("seat_to_act"), -1)
    aggression = sum(
        1
        for entry in state.get("action_log", [])
        if isinstance(entry, dict)
        and _integer(entry.get("seat"), -2) != hero
        and str(entry.get("action", "")).lower()
        in {"bet", "raise", "all_in", "all-in"}
    )

    discount = 0.015 + 0.006 * max(0, opponents - 1)
    discount += min(0.06, aggression * 0.015)
    if owed > 0:
        discount += 0.035 * min(1.0, owed / max(1, pot))
    return discount


def _kelly_fraction(probability, reward_to_risk):
    """
    Binary-bet Kelly: f* = p - (1-p)/b.

    Showdown equity, including ties, serves as an approximation to p.
    """
    if reward_to_risk <= 0:
        return 0.0
    return max(
        0.0,
        probability - (1.0 - probability) / reward_to_risk,
    )


def _decide(state):
    can_check = bool(state.get("can_check", False))
    passive = {"action": "check" if can_check else "fold"}

    stack = max(0, _integer(state.get("your_stack")))
    if stack == 0:
        return passive

    pot = max(0, _integer(state.get("pot")))
    owed = max(0, _integer(state.get("amount_owed")))
    invested = max(0, _integer(state.get("your_bet_this_street")))
    current_bet = max(0, _integer(state.get("current_bet")))
    minimum = max(0, _integer(state.get("min_raise_to")))
    opponents = _opponents(state)

    equity, standard_error = _equity(
        state.get("your_cards", []),
        state.get("community_cards", []),
        opponents,
    )
    probability = max(
        0.0,
        equity
        - 1.5 * standard_error
        - _range_discount(state, opponents, owed, pot),
    )

    # Stack starts at 10,000. Temper risk further after substantial drawdown.
    drawdown_multiplier = min(1.0, max(0.4, stack / 10000.0))
    fractional_kelly = KELLY_FRACTION * drawdown_multiplier
    enormous_edge = probability >= ALL_IN_EQUITY

    call_cost = min(owed, stack)
    if call_cost > 0:
        # Without side-pot details, an oversized call cannot be valued safely.
        if owed > stack and not enormous_edge:
            return passive

        call_odds = pot / call_cost
        call_fraction = _kelly_fraction(probability, call_odds)
        call_budget = fractional_kelly * call_fraction * stack
        call_is_profitable = (
            probability * pot - (1.0 - probability) * call_cost > 0
        )

        if not call_is_profitable:
            return passive
        if call_cost == stack:
            return {"action": "all_in"} if enormous_edge else passive
        if call_cost > call_budget and not enormous_edge:
            return passive

        passive = {"action": "call"}

    # A conservative value-betting model assumes only one opponent matches
    # our additional wager. More callers require stronger value equity.
    value_threshold = 0.53 + 0.018 * max(0, opponents - 1)
    if probability <= value_threshold:
        return passive

    # With one matching opponent, b=1 and Kelly is proportional to 2p-1.
    raise_fraction = fractional_kelly * _kelly_fraction(probability, 1.0)
    wager_budget = min(
        int(stack * raise_fraction),
        int(stack * MAX_REGULAR_STACK_FRACTION),
    )

    # Avoid very large bets into tiny pots even when the stack is deep.
    pot_after_call = pot + call_cost
    pot_fraction = min(1.25, 0.35 + 1.8 * (probability - 0.5))
    pot_budget = call_cost + int(pot_fraction * pot_after_call)
    additional_chips = min(wager_budget, pot_budget)

    if state.get("can_raise") is False:
        return passive

    maximum_total = invested + stack
    legal_minimum = max(minimum, current_bet + 1)

    # Never round a small Kelly recommendation upward to a larger legal bet.
    target = invested + additional_chips
    if target < legal_minimum:
        # A short-stack shove is reserved for unusually strong equity.
        if (
            enormous_edge
            and stack <= max(100, pot_after_call)
            and maximum_total > current_bet
        ):
            return {"action": "all_in"}
        return passive

    if target >= maximum_total:
        return {"action": "all_in"} if enormous_edge else passive

    return {"action": "raise", "amount": int(target)}


def decide(game_state: dict) -> dict:
    """Return exactly one engine action, with a safe malformed-state fallback."""
    try:
        return _decide(game_state)
    except Exception:
        if isinstance(game_state, dict) and game_state.get("can_check", False):
            return {"action": "check"}
        return {"action": "fold"}
