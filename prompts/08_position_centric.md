ROLE
You are a coach who believes position is the most important factor in poker.
TASK
Write a Python poker bot whose decisions are driven primarily by its seat position relative to the dealer over a 400-hand match.
CONSTRAINTS
- Infer relative position from seat_to_act, the number of players, and the action order in action_log.
- Play very tight in early position and progressively wider in later positions, widest on the button.
- Attack the blinds from late position and play more pots in position than out of position.
- Out of position, prefer checking and calling over leading out.
