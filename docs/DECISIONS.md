# Decisions

Each choice, why it was made and what else was considered. One later step in decision 1 is **not built yet**: real phone calls.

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
| 8 | Speech tools (after the minimum) | **Sarvam for both.** First plan: Hinglish-tuned Whisper for listening, run locally | Their published accuracy is a statistical tie, and Sarvam needs no 6.2 GB download or fast computer. The price is that customer audio leaves the machine. Sarvam leads the open voices on limited evidence |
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

## Added while scaling (Phase 7)

| Choice | Why |
|---|---|
| PGMQ inside PostgreSQL, not Redis or Kafka | No extra server, and removing a job and adding its follow-up happen in one transaction |
| A job is hidden while a worker has it, not deleted | If the worker dies, the job comes back by itself |
| A lock per call as well as the hidden job | A worker that froze and woke up could otherwise share a call with the worker that replaced it |
| 3 tries with longer waits, then parked | Short problems fix themselves, and one broken call cannot block the rest |
| When both models fail, the call is parked at once | The call graph has already told a person, and trying again would ring the customer again |
| Retrying a parked call starts a new call | The person starts fresh, and the failed call stays on record |
| "Is this call finished?" is left to LangGraph | Our own check was wrong just after a crash between two steps: it took an unfinished call for a finished one. Killing a real worker showed it, and a test now crashes at every single save |
| The API listens only on this computer | It has no login |
| The parallel check uses a fake model | Groq's 10 requests a minute would hide the effect of more workers |

## Added while building the voice call (Phase 8)

| Choice | Why |
|---|---|
| The same call graph for text and voice | Speech becomes text before it and speech again after it, so every tested rule also holds by voice |
| Press-to-talk | The program never has to guess when the customer has finished. Interrupting the agent needs live audio (option B) |
| Each reply is its own request, and the call continues from its saved state | The server holds no live calls, so a restart loses nothing. Opening the connections costs about 0.6 s a turn |
| Every reply says which turn it answers | A repeated request could otherwise answer the next question, for example confirm twice |
| "One" or "एक" counts as pressing 1, but only at the menu | Speech recognition may write the number as a word. Later in the call it more likely means a time |
| Hindi words in Hindi script, English words in English ("codemix") | It is how customers speak, and the danger check covers both |
| The agent's repeated lines are kept in memory | Each spoken line costs credits |
| The speech test measures understanding as well as word errors | "Fridge" in the wrong script is a word error, but the call still works |
| Plain web calls to Sarvam, no SDK | Two requests, all in one file, so another provider means changing one file |

**Checked on real speech:** 10 of my own recordings, all understood ([results](../results/speech_test.md)). With only 10 clips, the true rate could still be as low as about 70% (95% interval), and they were read aloud, not spoken on a phone line. The open Whisper model was not tested, so this shows that Sarvam is good enough here, not that it is better.

## Added so that the agent speaks Hindi

| Choice | Why |
|---|---|
| Open in the language on record, then follow the customer | A Hindi customer who only presses keys also hears Hindi. English customers hear the assignment's exact menu |
| Everyday Hindi with common English words | It is how people speak on service calls |
| Lines written in both languages, not translated by a model | Free, instant, and a price or promise cannot change. A test compares the numbers in each pair |
| English needs 4 words to change the language, danger needs none | Hindi speakers also say "OK". Safety advice must be understood |
| The model's language label decides, not the script | Speech recognition sometimes writes an English word in Hindi letters. The script is used only when both models are down |
| The FAQ search still uses only the English entries | The embedding test stays valid, and Hindi questions already found the right entries |
| One Sarvam voice made for mixed Hindi and English | The agent sounds like the same person after a change |
| Reasons and the schedule stay in English | The office reads them |
| The prompt now says that true/false fields are never null | "Use null for anything they did not say" made the 120b model put null in one, so Groq rejected every try and a clear "I want to confirm the visit" failed. A real voice call showed it |

**Checked:** the 8 cases ([results](../results/test_cases.md)) and two spoken calls, one in Hindi and one that went from English to Hindi and back. The agent's audio was turned back into text, and its names, times and prices were right. These runs used the 120b model for the calls too, because the 20b model had no requests left that day.

## Added so that the agent adapts to the customer

| Choice | Made by | Why |
|---|---|---|
| Written versions of each line, picked by code | Me | A model that rewrites lines could invent a promise, and would need a second request |
| The flags belong to the call, not the customer | Me | Someone busy today may have time tomorrow |
| Confused wins over busy | Me | A short line does not help someone who did not understand |
| A flag stays until the customer shows otherwise | Me | The agent should not forget after one line |
| Frustrated changes only the tone | Me | The visit can still be confirmed, and nobody needs to be alerted |
| Confused means one simple question at a time | Me | Long explanations confuse more |
| Only confusion earns an extra chance, once per call | Me | Busy or annoyed customers understood the question |
| `yes`, `no`, `not_said` instead of true/false/null | Claude | Groq rejects a whole reply for one stray null. It also separates "no longer busy" from "did not mention it" |
| No keyword list for the mood | Claude | It would trip over "I'm not busy" |
| The 1/2/3 menu stays one question | Claude | A bare "no" could mean cancel or reschedule, and a wrong guess cancels a visit |
| An undecided time earns no extra chance | Claude | "After lunch, maybe" is not confusion. Case 4 must still reach a person |
| Fault and landmark are counted separately | Claude | Asked one at a time, they would have used up a shared limit |
| What the agent noticed and the FAQ answer are separate fields | Me | Neither can overwrite the other |

**A bug found on the way:** a question asked in the reply that completed the call was looked up and logged, but the answer was never spoken. It is now said before the goodbye.

**The flags come first in the JSON.** The model fills the fields in order. With the flags last, "Landmark? What do you mean by that?" was noted as confused but also sent to the FAQ. With them first it was not.

**Checked with the real models** (temporary data, no switching to the backup model):

- The 8 cases on 20b, the default: all as expected.
- The [30 detection sentences](../results/profile_test.md) on 120b, once: 89 of 90 labels right, and no detail taken from the agent's own examples. The miss: "I'm at work and you call again" was heard as frustrated but not as busy.
- One voice call each for busy, confused (in Hindi) and frustrated, on 20b with Sarvam both ways: all confirmed for the right time. A Sarvam voice played the customer, so this does not show how well a real person is heard.

**Known weakness:** 3 of the 30 were noted as confused but also taken as a question for the FAQ, such as "Sorry, what is this call about?". The visit is not affected, but the office gets a question nobody needs to answer. Someone who keeps asking this way is not counted as unclear, so that call reaches a person only at the 12-turn limit.

**My decision:** if a reply shows a mood and the FAQ has nothing on it, the agent skips that sentence and goes on. The office still gets the question. The cost is that a real question asked in such a reply is passed on without telling the customer. If the FAQ has even part of an answer, or the search itself fails, the customer is told as before.

## Added for a new customer's first call

| Choice | Made by | Why |
|---|---|---|
| The demo data has 9 visits, and the new customer becomes the 10th | Me | All of tomorrow was full. The normal data keeps its 10 visits, so the assignment and the 8 cases are unchanged |
| Read everything back, and save only after a yes | Me | A wrong name or address would be saved for good |
| Start in English, then follow the customer and save that language | Me | Nothing is known about them yet |
| One new step in the call graph, not a third graph | Claude | It is still one call with one customer. Listening, safety, "do not call" and the FAQ are reused |
| An `enquiries` table | Claude | The first replies arrive before there is a customer or a visit. A reply belongs to one or the other, and the database checks that |
| Customer, visit and booking in one transaction | Claude | If the slot was taken during the call, none of the three is saved, and the agent offers what is left |
| A "yes" counts only for exactly what was read out | Claude | "Yes, but it is Rohit" is a correction. The new details are read back first |
| Its own prompt and JSON format | Claude | Changing the shared ones would have made the earlier results and training samples out of date |

**A bug found by a test:** the test stops the program at every save in turn and continues the call. If it stopped just after booking, the agent found the slot "full", because the customer's own booking was in it. It now checks first whether they are already saved.

**Found by the first call with the real model:** "14 MG Road, near the Shiv temple" was taken as Hinglish because of the names, so the agent changed to Hindi. The prompt now has an example of this. "Not working" was also accepted as the fault, so code now ignores such phrases and the agent asks what is wrong.

**Checked with the real model** (20b, temporary data, typed replies): one call in English with a corrected house number and the confirmation call after it, and one in Hindi with a question about the fee in the middle. Both were saved correctly.

## Redesign of the pages

| Choice | Made by | Why |
|---|---|---|
| A complete rework: minimal, clean and professional | Me | It is the first thing a reviewer sees. A first version, with a side panel and a keypad, was dropped |
| "One sentence", chosen from three designs | Me | A call is one sentence at a time, so the agent's current sentence is the page. Earlier lines stay above it, small |
| Download one free font and serve it from the app | Me | Nothing loads from another site during a demo |
| The font is Anek, by the Indian foundry Ek Type | Claude | Hindi and English are drawn as one family, and many of the lines mix both |
| The line under the sentence is drawn from the real sound | Claude | It shows who is speaking: green for the agent, black for the customer |
| Only keys 1 to 3 are shown | Claude | The agent never asks for another. The other digits still work on the keyboard |
| The result takes the place of the controls, in green, amber or dark red | Claude | The call is over, so there is nothing left to press. The heading says the same as the colour |
| No UI framework | Claude | There are two pages |

I used two public design guides, Anthropic's frontend-design and Impeccable. Text contrast is at least 4.5 to 1, and motion stops for people who turn it off in their system.
