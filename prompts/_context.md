CONTEXT
You are writing a bot for the E[X] Showdown engine: 6-max No-Limit Texas Hold'em, blinds 50/100, every seat starts each 400-hand match with 10,000 chips. The engine calls one function once per decision:

    def decide(game_state: dict) -> dict

game_state keys:
  hand_id (str), street ("preflop"|"flop"|"turn"|"river"), seat_to_act (int), pot (int),
  community_cards (list[str], e.g. ["As","Kd","7h"]), current_bet (int, highest bet this street),
  min_raise_to (int, minimum legal total raise), amount_owed (int, chips needed to call; 0 = free),
  can_check (bool), your_cards (list[str], e.g. ["Ah","Kh"]), your_stack (int),
  your_bet_this_street (int), players (list of public seat info dicts), action_log (list of
  {"seat","action","amount"} for this hand).
Cards are rank+suit strings: ranks 23456789TJQKA, suits shdc.

Return exactly one of:
  {"action": "fold"} | {"action": "check"} (only if can_check) | {"action": "call"} |
  {"action": "raise", "amount": <total bet, >= min_raise_to>} | {"action": "all_in"}
Illegal or slow actions are converted to a fold.

Runtime limits: 2 seconds per decision; standard library plus numpy, eval7, and treys are
available; network, subprocess, threading, pickle, ctypes, importlib and file writes are forbidden.
