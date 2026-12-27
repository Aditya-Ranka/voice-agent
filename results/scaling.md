# Scaling check

Written by `uv run python tests/scale_check.py`. The queue, databases and worker programs are real. The model is a fake one and each simulated customer thinks for 1 second per reply.

| Run | Calls | Time | Parked | Check |
|---|---|---|---|---|
| 1 worker | 11 | 38 s | 0 | as expected |
| 3 workers | 11 | 18 s | 0 | as expected |
| 3 workers: one killed during a call, one job that cannot work | 11 | 23 s | 1 | as expected |

The check: every visit has a result, no reply is missing or saved twice, every call has one transcript, and the queue is empty. PostgreSQL itself refuses to book a slot twice.

## What happened to the cut-off call and the broken job

Worker w1 was killed (`kill -9`) during `visit5-try1-e930aa82`.

```
[w2] took visit999-try1-99cc00b6
[w2] will retry visit999-try1-99cc00b6 in 1s: ValueError: Visit 999 has no booking to call about.
[w2] took visit999-try1-99cc00b6, try 2
[w2] will retry visit999-try1-99cc00b6 in 2s: ValueError: Visit 999 has no booking to call about.
[w2] took visit999-try1-99cc00b6, try 3
[w2] parked visit999-try1-99cc00b6: ValueError: Visit 999 has no booking to call about.
[w3] took visit5-try1-e930aa82, try 2
[w3] finished visit5-try1-e930aa82: confirmed
```

This does not show that real calls speed up as much: Groq's free tier allows 10 requests a minute, however many workers there are.
