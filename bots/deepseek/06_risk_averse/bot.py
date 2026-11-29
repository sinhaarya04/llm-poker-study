import eval7

# ---------- preflop hand strength (Chen-style, normalized 0..1) ----------
_RANK_VAL = {r: i for i, r in enumerate("23456789TJQKA", start=2)}

def _chen(cards):
    r1, s1 = cards[0][0], cards[0][1]
    r2, s2 = cards[1][0], cards[1][1]
    v1, v2 = _RANK_VAL[r1], _RANK_VAL[r2]
    hi, lo = max(v1, v2), min(v1, v2)
    suited = (s1 == s2)
    if hi == 14:
        score = 10
    elif hi == 13:
        score = 8
    elif hi == 12:
        score = 7
    elif hi == 11:
        score = 6
    else:
        score = hi / 2.0
    if suited:
        score += 2
    gap = hi - lo - 1
    if gap == 1:
        score -= 1
    elif gap == 2:
        score -= 2
    elif gap == 3:
        score -= 4
    elif gap >= 4:
        score -= 5
    if gap <= 1 and hi < 12:
        score += 1
    return score

def _preflop_score(cards):
    s = _chen(cards)
    # normalize roughly 0..1 (chen max ~20)
    return max(0.0, min(1.0, (s - 0.0) / 20.0))

# ---------- postflop eval with eval7 ----------
def _postflop_strength(hole, board, n_opponents):
    try:
        h = [eval7.Card(c) for c in hole]
        b = [eval7.Card(c) for c in board]
        my = eval7.evaluate(h + b)
        # Monte Carlo vs n_opponents random hands, limited iterations
        iters = 220
        deck = [eval7.Card(c) for c in
                ["As","Ks","Qs","Js","Ts","9s","8s","7s","6s","5s","4s","3s","2s",
                 "Ah","Kh","Qh","Jh","Th","9h","8h","7h","6h","5h","4h","3h","2h",
                 "Ad","Kd","Qd","Jd","Td","9d","8d","7d","6d","5d","4d","3d","2d",
                 "Ac","Kc","Qc","Jc","Tc","9c","8c","7c","6c","5c","4c","3c","2c"]]
        used = set(hole) | set(board)
        avail = [c for c in deck if str(c) not in used]
        import random
        wins = 0
        ties = 0
        need = 5 - len(b)
        for _ in range(iters):
            random.shuffle(avail)
            runout = avail[:need]
            full_board = b + runout
            my_eval = eval7.evaluate(h + full_board)
            beaten = False
            tied = False
            idx = need
            for _ in range(n_opponents):
                opp_hole = avail[idx:idx+2]
                idx += 2
                if len(opp_hole) < 2:
                    break
                oe = eval7.evaluate(opp_hole + full_board)
                if oe > my_eval:
                    beaten = True
                    break
                elif oe == my_eval:
                    tied = True
            if not beaten:
                if tied:
                    ties += 1
                else:
                    wins += 1
        equity = (wins + ties * 0.5) / iters
        return equity
    except Exception:
        # fallback: minimal
        return 0.3

# ---------- helpers ----------
def _num_opponents(players, seat):
    n = 0
    for p in players:
        if p.get("seat") == seat:
            continue
        if p.get("folded"):
            continue
        stack = p.get("stack", 0)
        if stack is not None and stack <= 0:
            continue
        n += 1
    return max(1, n)

def _pot_odds(amount_owed, pot):
    if amount_owed <= 0:
        return 0.0
    return amount_owed / float(pot + amount_owed)

def _position_bonus(seat, players):
    # later position => bonus
    active = [p for p in players if not p.get("folded") and p.get("stack", 0) > 0]
    n = len(active)
    if n <= 1:
        return 0.0
    # find index of our seat among active by seat order relative to button if available
    # simplest: seats sorted, later seats considered later action
    ordered = sorted([p.get("seat") for p in active])
    try:
        idx = ordered.index(seat)
    except ValueError:
        return 0.0
    # idx 0 = earliest, last = latest
    return (idx - (n - 1) / 2.0) / max(1.0, n)

# ---------- main ----------
def decide(game_state: dict) -> dict:
    try:
        street = game_state.get("street", "preflop")
        hole = game_state.get("your_cards", [])
        board = game_state.get("community_cards", []) or []
        player = game_state.get("player") or {}
        seat = game_state.get("seat_to_act", 0)
        players = game_state.get("players", []) or []
        pot = int(game_state.get("pot", 0))
        amount_owed = int(game_state.get("amount_owed", 0))
        current_bet = int(game_state.get("current_bet", 0))
        min_raise_to = int(game_state.get("min_raise_to", 0))
        can_check = bool(game_state.get("can_check", False))

        # find our stack
        my_stack = None
        if "stack" in player:
            my_stack = int(player["stack"])
        if my_stack is None:
            for p in players:
                if p.get("seat") == seat:
                    my_stack = int(p.get("stack", 10000))
                    break
        if my_stack is None:
            my_stack = 10000

        if len(hole) != 2:
            # nothing we can do
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

        n_opp = _num_opponents(players, seat)
        pos = _position_bonus(seat, players)

        # max risk cap: 15% of stack unless premium
        risk_cap = int(my_stack * 0.15)
        if risk_cap < 100:
            risk_cap = 100

        if street == "preflop":
            s = _preflop_score(hole)
            # adjusted by position and number of opponents
            adj = s + pos * 0.06 - (n_opp - 1) * 0.02
            # Strong hand thresholds
            is_premium = adj >= 0.72
            is_strong = adj >= 0.58
            is_playable = adj >= 0.42

            # early position with weak hand: fold even cheap
            if not is_playable:
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}

            # if amount owed small relative to stack, call with playable
            if amount_owed <= 0:
                if is_strong and min_raise_to > 0 and risk_cap >= min_raise_to:
                    amt = min(min_raise_to + int(pot * 0.5), risk_cap)
                    amt = max(amt, min_raise_to)
                    if amt <= risk_cap and amt <= my_stack:
                        return {"action": "raise", "amount": amt}
                return {"action": "check"}

            # facing a bet
            pot_odds = _pot_odds(amount_owed, pot)
            # required equity-ish: we want strong edge over pot odds for variance control
            if is_premium:
                if amount_owed >= risk_cap:
                    # still cap: just call, don't get stacked
                    return {"action": "call"}
                # sometimes raise small
                if min_raise_to > 0 and min_raise_to <= risk_cap:
                    amt = min(min_raise_to + int(pot * 0.4), risk_cap)
                    amt = max(amt, min_raise_to)
                    if amt <= my_stack:
                        return {"action": "raise", "amount": amt}
                return {"action": "call"}
            if is_strong:
                # call if pot odds reasonable, otherwise fold
                if pot_odds <= 0.35:
                    return {"action": "call"}
                if can_check:
                    return {"action": "check"}
                return {"action": "fold"}
            # playable but marginal
            if pot_odds <= 0.18:
                return {"action": "call"}
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

        else:
            # postflop
            eq = _postflop_strength(hole, board, n_opp)
            # adjust slightly for position
            eq_adj = eq + pos * 0.03

            is_monster = eq_adj >= 0.80
            is_strong = eq_adj >= 0.65
            is_medium = eq_adj >= 0.48

            pot_odds = _pot_odds(amount_owed, pot)

            if amount_owed <= 0:
                # can check
                if is_monster:
                    # small value bet to keep pot controlled, cap risk
                    bet = int(pot * 0.5)
                    bet = min(bet, risk_cap)
                    if bet >= 100 and my_stack >= bet:
                        # raise requires min_raise_to
                        target = bet
                        if min_raise_to > 0:
                            target = max(target, min_raise_to)
                        if target <= risk_cap and target <= my_stack:
                            return {"action": "raise", "amount": target}
                if is_strong:
                    # tiny pot-control bet sometimes
                    bet = int(pot * 0.35)
                    bet = min(bet, risk_cap)
                    if bet >= 100 and my_stack >= bet:
                        target = max(bet, min_raise_to)
                        if target <= risk_cap and target <= my_stack:
                            return {"action": "raise", "amount": target}
                # medium / weak: check
                return {"action": "check"}

            # facing bet
            if is_monster:
                if amount_owed > risk_cap:
                    # cap the risk: call only up to cap, else just call anyway (can't partially call)
                    return {"action": "call"}
                # occasional small raise
                if min_raise_to > 0 and min_raise_to <= risk_cap and eq_adj >= 0.82:
                    target = min(min_raise_to + int(pot * 0.5), risk_cap)
                    target = max(target, min_raise_to)
                    if target <= my_stack:
                        return {"action": "raise", "amount": target}
                return {"action": "call"}

            if is_strong:
                if pot_odds <= 0.40:
                    return {"action": "call"}
                # if bet too big and we're not monster, fold to preserve capital
                if amount_owed > my_stack * 0.12:
                    return {"action": "fold"}
                return {"action": "call"}

            if is_medium:
                if pot_odds <= 0.22 and amount_owed <= my_stack * 0.08:
                    return {"action": "call"}
                return {"action": "fold"}

            # weak: fold unless free
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

    except Exception:
        # safe fallback
        if game_state.get("can_check"):
            return {"action": "check"}
        return {"action": "fold"}
