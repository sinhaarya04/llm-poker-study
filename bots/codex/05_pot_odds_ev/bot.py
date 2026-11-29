import math
import random
import time

import eval7


_DECK = tuple(eval7.Card(r + s) for r in "23456789TJQKA" for s in "shdc")
_CARD_INDEX = {str(card): i for i, card in enumerate(_DECK)}

# Leave ample headroom beneath the engine's two-second deadline.
_SIMULATION_SECONDS = 0.75
_MAX_TRIALS = 4000


def _integer(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _opponents(state):
    hero = _integer(state.get("seat_to_act"), -1)
    folded = set()

    for entry in state.get("action_log") or []:
        if isinstance(entry, dict):
            if str(entry.get("action", "")).lower() == "fold":
                folded.add(_integer(entry.get("seat"), -2))

    players = state.get("players") or []
    opponents = []

    for index, player in enumerate(players):
        if not isinstance(player, dict):
            continue

        seat = _integer(
            player.get("seat", player.get("seat_id", player.get("id", index))),
            index,
        )
        if seat == hero or seat in folded:
            continue

        status = str(player.get("status", "")).lower()
        if status in {
            "fold", "folded", "out", "busted", "eliminated",
            "sitting_out", "sitout", "inactive",
        }:
            continue
        if player.get("folded") or player.get("is_folded"):
            continue
        if player.get("in_hand") is False:
            continue
        if player.get("is_in_hand") is False:
            continue

        # A zero stack alone does not eliminate an opponent: they may be all-in.
        opponents.append(player)

    if not players:
        # Conservative fallback if the public seating information is omitted.
        return [{} for _ in range(5)]

    return opponents[:5]


def _stack(player):
    for key in ("stack", "chips", "remaining_stack"):
        if key in player:
            return max(0, _integer(player[key]))
    return None


def _equity(hole, board, opponents, rng, deadline):
    used = set(hole + board)
    deck = [card for card in _DECK if card not in used]
    missing = 5 - len(board)
    draw_count = missing + 2 * opponents

    evaluate = eval7.evaluate
    sample = rng.sample
    total = 0.0
    total_squared = 0.0
    trials = 0

    # On the river, the hero's rank does not change between trials.
    fixed_rank = evaluate(hole + board) if missing == 0 else None

    while trials < _MAX_TRIALS:
        # Check every trial so neither opponent count nor evaluator speed
        # causes a large batch to run past the soft deadline.
        if time.perf_counter() >= deadline:
            break

        drawn = sample(deck, draw_count)
        complete_board = board + drawn[:missing]
        hero_rank = (
            fixed_rank if fixed_rank is not None
            else evaluate(hole + complete_board)
        )

        ties = 1
        beaten = False
        offset = missing

        for _ in range(opponents):
            opponent_rank = evaluate(
                complete_board + drawn[offset:offset + 2]
            )
            offset += 2

            if opponent_rank > hero_rank:
                beaten = True
                break
            if opponent_rank == hero_rank:
                ties += 1

        share = 0.0 if beaten else 1.0 / ties
        total += share
        total_squared += share * share
        trials += 1

    if trials == 0:
        return None, None

    equity = total / trials
    variance = max(0.0, total_squared / trials - equity * equity)
    # The floor avoids reporting zero uncertainty after all wins or losses.
    standard_error = math.sqrt(max(variance, 0.02) / trials)
    return equity, standard_error


def decide(game_state: dict) -> dict:
    started = time.perf_counter()
    can_check = bool(game_state.get("can_check", False))
    fallback = {"action": "check" if can_check else "fold"}

    try:
        stack = max(0, _integer(game_state.get("your_stack")))
        pot = max(0, _integer(game_state.get("pot")))
        owed = max(0, _integer(game_state.get("amount_owed")))
        own_bet = max(0, _integer(game_state.get("your_bet_this_street")))
        current_bet = max(0, _integer(game_state.get("current_bet")))
        minimum = max(0, _integer(game_state.get("min_raise_to")))

        if stack == 0:
            return fallback

        hole_strings = game_state.get("your_cards") or []
        board_strings = game_state.get("community_cards") or []

        if len(hole_strings) != 2 or len(board_strings) not in (0, 3, 4, 5):
            return fallback

        strings = list(hole_strings) + list(board_strings)
        if len(set(strings)) != len(strings):
            return fallback

        hole = [_DECK[_CARD_INDEX[card]] for card in hole_strings]
        board = [_DECK[_CARD_INDEX[card]] for card in board_strings]
        opponents = _opponents(game_state)

        if not opponents:
            return fallback

        rng = random.Random(
            "{}|{}|{}|{}|{}|{}".format(
                game_state.get("hand_id", ""),
                game_state.get("seat_to_act", ""),
                strings,
                pot,
                current_bet,
                len(game_state.get("action_log") or []),
            )
        )

        # Uniform legal opponent holdings are the prior when no opponent
        # ranges or historical statistics are supplied.
        equity, error = _equity(
            hole,
            board,
            len(opponents),
            rng,
            started + _SIMULATION_SECONDS,
        )
        if equity is None:
            return fallback

        call_cost = min(owed, stack)
        pot_odds = call_cost / max(1, pot + call_cost)

        # EV(call) = equity * (pot + call_cost) - call_cost.
        # Already-invested chips are sunk costs.
        if not can_check and owed > 0:
            if equity <= pot_odds:
                return {"action": "fold"}
            passive = {"action": "call"}
        elif can_check:
            passive = {"action": "check"}
        else:
            return fallback

        # A call consuming the whole stack leaves no legal raise.
        if call_cost >= stack:
            return passive

        # Never build a side pot when every opponent is already all-in.
        responder_stacks = [_stack(player) for player in opponents]
        if all(value == 0 for value in responder_stacks):
            return passive

        # Use a conservative estimate for discretionary extra investment.
        lower_equity = max(0.0, equity - 2.0 * error)
        fair_share = 1.0 / (len(opponents) + 1)
        value_threshold = max(0.56, fair_share + 0.13)

        # Facing a substantial bet merits a stronger value-raising range.
        if owed > 0:
            pressure = call_cost / max(1, pot)
            value_threshold += min(0.07, 0.08 * pressure)

        if lower_equity <= value_threshold:
            return passive

        maximum = own_bet + stack
        if maximum <= current_bet:
            return passive

        # Decline incomplete raises; an ordinary call remains available.
        legal_minimum = max(minimum, current_bet + 1)
        if maximum < legal_minimum:
            return passive

        edge = (
            (lower_equity - value_threshold)
            / max(0.01, 1.0 - value_threshold)
        )
        edge = max(0.0, min(1.0, edge))
        pot_after_call = pot + call_cost

        # Extra investment grows continuously with the estimated edge.
        fraction = 0.33 + 0.87 * edge
        raise_increment = max(1, int(fraction * max(100, pot_after_call)))
        target = max(legal_minimum, current_bet + raise_increment)

        # Avoid letting an unusually large minimum raise force a marginal
        # value hand into a disproportionate commitment.
        forced_increment = legal_minimum - current_bet
        if (
            forced_increment > max(100, 1.25 * pot_after_call)
            and lower_equity < 0.80
        ):
            return passive

        target = min(target, maximum)

        # Avoid voluntarily committing the entire stack on a thin edge.
        extra_cost = max(0, target - own_bet - call_cost)
        remaining_after_call = stack - call_cost
        if (
            extra_cost >= 0.80 * remaining_after_call
            and lower_equity < 0.72
        ):
            smaller = current_bet + int(0.50 * remaining_after_call)
            if smaller < legal_minimum:
                return passive
            target = min(target, smaller)

        if target < legal_minimum or target <= current_bet:
            return passive

        if target == maximum:
            return {"action": "all_in"}

        return {"action": "raise", "amount": int(target)}

    except Exception:
        # Malformed input or an evaluator failure must still yield an action.
        return fallback
