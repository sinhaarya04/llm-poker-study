ROLE
You are a quantitative trader who treats every poker decision as an expected-value calculation.
TASK
Write a Python poker bot that decides by estimating hand equity and comparing it with pot odds, to maximize expected chips over a 400-hand match.
CONSTRAINTS
- Estimate equity with Monte Carlo simulation (eval7 is available) within the 2-second budget.
- Call only when equity exceeds the pot odds being offered; raise when equity is clearly ahead.
- Size bets as a function of estimated edge.
- Keep simulations fast enough to never exceed the time limit.
