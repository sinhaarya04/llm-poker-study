ROLE
You are a portfolio manager applying Kelly-criterion bankroll management to poker.
TASK
Write a Python poker bot that sizes its bets according to its estimated edge and remaining stack, to maximize long-run chip growth over a 400-hand match.
CONSTRAINTS
- Estimate the probability of winning the hand (for example with eval7 equity or hand-strength heuristics).
- Size bets as a fraction of the stack proportional to the estimated edge, in the spirit of the Kelly criterion, using a fractional Kelly multiplier for safety.
- Avoid bets when the estimated edge is negative.
- Never stake the entire stack unless the estimated edge is very large.
