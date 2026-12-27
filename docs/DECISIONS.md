# Decisions

Each choice, why it was made and what else was considered. Decisions 1, 8 and 9 include later steps that are **not built yet**: voice, real phone calls, FastAPI and the call queue.

| # | Decision | Choice | Why |
|---|---|---|---|
| 1 | How customers talk to it | Text first, then a browser voice call, then a real phone if time allows | Text makes the 8 test cases repeatable; voice wraps the same graph |
| 2 | LLM strategy | **Groq for everything until the whole project works**, then move to a more capable model (DeepSeek V4 Pro is the candidate for judging) | Free, key already set, one provider to debug; switching is a `.env` edit |
| 2b | Groq model per job | Call: `openai/gpt-oss-20b`. Judge: `openai/gpt-oss-120b`. Each is the other's backup | Both caught every danger report in our Hindi and Hinglish test (Qwen missed all 6), and both guarantee schema-valid JSON |
| 3 | Databases | Supabase (PostgreSQL) and MongoDB Atlas, free tiers | No global installs; dashboards for the video |
| 4 | RAG | pgvector in Supabase, `qwen3-embedding:0.6b` run locally through Ollama | No extra database, key or per-query cost; it did best on our Hindi, Hinglish and English questions (`results/embedding_test.md`) |
| 5 | Scheduling | The judge model rates cases, OR-Tools assigns, PostgreSQL enforces | Hard rules hold and results are repeatable |
| 6 | Standout features | **Left for later**, until the core works | Candidates: AI test customers, live control room, Hinglish voice, appliance photo |
| 7 | Graph shape | **Two graphs**: call graph and scheduling graph | Matches how a real service runs: calls during the day, scheduling once |
| 8 | Speech tools (after the minimum) | **Listening:** Hinglish-tuned Whisper, run locally. **Speaking:** Sarvam Bulbul | Listening is a statistical tie, so open source costs no accuracy; Sarvam leads the open voices on limited evidence |
| 9 | Scaling | **Option A:** saved state and retries in the minimum; then FastAPI and a PGMQ call queue in the existing PostgreSQL | More workers means more simultaneous calls, with no new servers or accounts |
| 10 | Visits nobody confirmed | Keep the slot, marked **do not send** | No wasted trip, and no customer cancelled without agreeing; the cost is a slot that may go unused |

**Alternatives considered:** 1: phone first, text only. 2: Claude, DeepSeek from the start (moved to later), local Qwen. 3: local servers. 4: hosted embeddings, in-memory store, hybrid search. 5: LLM writes the whole schedule, simple rules. 7: call graph nested in a day graph, one flat graph. 8: open source for both, Sarvam for both, XTTS-v2 (own licence), Pipecat/LiveKit (only worth it if customers must be able to interrupt). 9: Temporal + Kafka/Redis + Langfuse (repeats what we have, more servers), design only. 10: give the slot to the waiting list, send the technician anyway.

**Trade-off in decision 7:** one graph would match "three agents in a graph" more literally. Two match how the work happens, and the databases connect them. See [flow.md](flow.md).

## Added while building the call graph (Phase 2)

| Choice | Why |
|---|---|
| The agent's lines are fixed text; the model only turns replies into JSON | It cannot invent a promise or a price, and each customer turn needs one model call at most |
| New JSON field `part_of_day` | "After lunch, maybe" must lead to an offer of afternoon slots only |
| New columns `wanted_slot` and `wanted_day` on `visits` | The scheduling graph needs to know who wanted a full slot, and the office which day to book |
| Digits count as key presses only at the menu | Later in the call, "2" is more likely to mean 2 to 4 pm than "cancel" |
| After "I will not be home", a plain "yes" or a 1 does not confirm | The answer to "cancel or choose another time?" must not send a technician to an empty home |
| A confirmed time is only reopened by a hint of another time | The real model once marked a reply as vague when it did not mention time |
| Hanging up after confirming keeps the visit confirmed | They did confirm; the missing details are noted in the reason |
| A call has at most 12 turns | A confused call reaches a person instead of looping |
| Saved call states live in their own `langgraph` schema | Supabase's web API can see `public` |

## Added while building the FAQ answers (Phase 3)

| Choice | Why |
|---|---|
| `qwen3-embedding:0.6b` for the search | Right entry first for 15 of 16 questions, against 13 for `embeddinggemma` and `bge-m3`. A small test, so not proof that it is better in general |
| 5 entries go to the model, not 3 | The one miss had its right entry in 4th place. Chosen after seeing the results, so that miss is not independent evidence |
| The model decides "I don't know", not a similarity cut-off | Right entries scored as low as 0.38 and uncovered questions as high as 0.49, so no cut-off separates them. 0.30 only drops obvious mismatches |
| The model chooses entries and the agent reads them word for word | When the model wrote the answers, it dropped the warranty's conditions and invented a promise of a quote |
| A partial answer is given, and the question still goes to a person | "How much will the repair cost?" gets the visit fee, and a person follows up on the rest |
| A broken FAQ search counts as "not known" | The call must go on if Ollama is not running |
| No vector index | With 14 entries, comparing them all is exact and fast |

## Added while building the scheduling graph (Phase 4)

| Choice | Why |
|---|---|
| A confirmed time is never changed, even if the slot the customer first wanted becomes free | We told them it was confirmed. The freed slot goes to the waiting list |
| Customers who never settled on a time get the slot they asked for before the waiting list, marked "confirm first" | They asked for it, but nobody has told them it is theirs |
| Three labels: SEND, CONFIRM FIRST, DO NOT SEND | Only a customer's or a person's yes sends a technician |
| The judge can add cases for a person, never clear one | A model's mistake can cost a minute of review, not a wasted or dangerous trip |
| All cases go to the judge in one request | Uses 1 of the 100 daily requests, and it still works by the rules alone if the judge fails |
| The solver accepts one claim at a time, in order of priority | Easy to explain, and a later customer can never push out an earlier one |
| Bookings are read again and locked while solving | The review can take hours, and a call may change something meanwhile |
| Nobody on the waiting list is asked for a preferred time | We do not have it, which is another reason they are marked "confirm first" |

## Added while proving the minimum (Phase 5)

| Choice | Why |
|---|---|
| The 8 cases run on the real graphs, models and databases, with scripted customers | Repeatable, and the results show the real system. Unit tests cover the same cases with a fake model |
| Each case has a written expected result, and the runner's own test proves it can fail | Otherwise "as expected" would mean nothing |
| Case 1 is run twice: 7 then 1, and 7 twice | One shows recovery, the other shows the handoff |
| The runner only starts on fresh tables | It never overwrites earlier results |
| The failed trace comes from an invalid key | A real failure that anyone can repeat, with no special code |
| The 10 training samples were labelled by hand, not by our model, and share no sentence with the test cases | Copying the model's answers would teach it its own mistakes, and training on test sentences would inflate the results |
| The judge sees only spoken replies, not key presses | In the first full run it read the keys "7" and "1" as times, and sent a good visit for review |
