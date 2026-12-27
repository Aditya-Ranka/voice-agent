# Voice AI agent for repair visits

A home appliance repair service has 10 visits booked for tomorrow. This system calls each customer, confirms the visit, collects the details, and builds tomorrow's schedule, so technicians do not reach locked or unready homes.

It works as a **text simulation** of the calls: you type the customer's side. It understands Hindi, English and Hinglish, and replies in English. All data is made up.

## How it works

Three agents, connected as two LangGraph graphs. The call graph runs once per customer during the day. The scheduling graph runs once, after the calls. PostgreSQL and MongoDB carry the results from one to the other.

```mermaid
flowchart LR
    C([Customer]) <--> A[Calling agent<br/>1, 2 or 3]
    A <--> D[Detail agent<br/>problem, landmark, time]
    D <--> F[FAQ lookup<br/>RAG]
    A --> DB[(PostgreSQL<br/>MongoDB)]
    D --> DB
    DB --> J[Decision agent<br/>judge, then solver]
    J <--> H([Person at the office])
    J --> S[Tomorrow's schedule]
```

The [flow diagram](docs/flow.md) shows every step and handoff.

| Decision | Made by | Why |
|---|---|---|
| What the customer meant | Model, as checked JSON | People say the same thing in many ways |
| What happens next | Plain Python | It can be read, tested and explained |
| What the agent says | Fixed text, or an FAQ entry word for word | It cannot invent a price or a promise |
| Who must see a case | Rules first; the judge model can only add cases | A model's mistake never sends a technician |
| Who goes where | OR-Tools solver | Skills and slots are hard rules, not opinions |
| No double booking | A `UNIQUE` rule in PostgreSQL | It holds even if the code is wrong |

## Why each kind of data is where it is

**PostgreSQL** holds customers, technicians, visits, the waiting list, call responses and the schedule. This data has a fixed shape and strict rules, and its parts refer to each other. A technician's slot must never be booked twice, and moving a visit must either happen completely or not at all. Constraints and transactions guarantee that. It also holds the FAQ embeddings (pgvector), which saves running another database for 14 entries. The tables are in [schema.sql](sql/schema.sql).

**MongoDB** holds call transcripts, the JSON extracted from each reply, and the decision logs. Each record is one self-contained document whose length and shape vary: a call may have one turn or twelve. They are written once and read whole, so joins and fixed columns would add work and no safety.

**Rule of thumb:** if a mistake in it would send a technician to the wrong place, it is in PostgreSQL. If it explains what happened, it is in MongoDB.

## Setup

You need [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com), and free accounts for [Groq](https://console.groq.com), [Supabase](https://supabase.com) and [MongoDB Atlas](https://www.mongodb.com/atlas). [LangSmith](https://smith.langchain.com) is optional: without it, set `LANGSMITH_TRACING=false`.

1. Install the packages and the embedding model (about 640 MB), and create your settings file.

   ```bash
   uv sync
   ollama pull qwen3-embedding:0.6b
   cp .env.example .env
   ```

2. Fill in `.env`. For Supabase, use the *session pooler* connection string. In Atlas, allow your IP address.

3. Check each service on its own, then load the mock data for tomorrow. Ollama must be running. With LangSmith, add `langsmith` to the first command.

   ```bash
   uv run python -m voice_agent.smoke groq postgres mongo
   uv run python -m voice_agent.cli seed
   ```

`seed --reset` deletes this project's PostgreSQL tables and loads them again. Use it on a new day, because the visits are always for tomorrow (India time).

## Using it

| Command (after `uv run python -m voice_agent.cli`) | What it does |
|---|---|
| `call 6` | Play customer 6. Type `1`, `2`, `3` or a sentence; Enter alone means silence |
| `call 6 --resume CALL_ID` | Continue a call that was cut off |
| `plan` | Build the schedule, asking you about unclear or urgent cases |
| `schedule` | Tomorrow's schedule by technician, using [queries.sql](sql/queries.sql) |
| `handoffs` | Cases sent to a person, from MongoDB |
| `ask "How can I pay?"` | Try the FAQ and price list |
| `cases` | Run the 8 test cases on freshly loaded data and write the results |

In MongoDB Atlas, the filter for cases sent to a person is `{ "sent_to_human": true }` on `decision_logs`.

To change a model, edit `CALL_MODEL` or `JUDGE_MODEL` in `.env`. Another provider also needs its key and its LangChain package.

## Test cases

All 8 gave the expected result in one full run with the real models and databases. The customers' lines were scripted. The [full results](results/test_cases.md) have every conversation.

| # | Customer | What the system does |
|---|---|---|
| 1 | Presses 7 | Saves the wrong key and repeats the menu. A second wrong key goes to a person |
| 2 | Does not answer | Saves it, calls once more, then sends it to a person |
| 3 | Presses 1, then "I will not be home" | Withdraws the confirmation and offers to cancel or change the time |
| 4 | "Come sometime after lunch, maybe" | Offers only the open afternoon slots. Still unclear: a person decides |
| 5 | Asks for a full slot | Says it is full, notes the wish without promising, and offers what is open |
| 6 | Burning smell | Gives safety advice and alerts a person during the call |
| 7 | "How much will the repair cost?" | Gives the visit fee, says it does not know the rest, and passes the question on |
| 8 | "Do not call me again" | Apologises, ends the call and blocks later calls |

Unit tests cover the same cases with a fake model. They need only `DATABASE_URL`: they create a temporary schema there and delete it afterwards.

```bash
uv run pytest
```

## When something fails

- **Rate limit:** wait as long as the provider asks, up to 30 seconds, then use the other model.
- **Model error or invalid JSON:** try again once, then the other model twice, then a person.
- **Crash during a call:** each step is saved, so the call resumes where it stopped, with nothing saved twice.
- **FAQ search down:** the question goes to a person and the call continues.
- **Nobody reviews a case:** the visit is marked DO NOT SEND.

## Limits

- Real speech and phone calls are not built yet.
- The test cases are one run of scripted conversations, so they do not measure accuracy with real customers.
- Groq's free tier allows 100 requests a day per model, enough for a few full runs.
- Waiting-list customers are given a slot before anyone asks them, so they are marked CONFIRM FIRST.

## Where things are

| Path | Contents |
|---|---|
| [src/voice_agent](src/voice_agent) | `call_graph.py`, `schedule_graph.py`, `solver.py`, `rag.py`, `prompts.py`, `models.py` |
| [docs/flow.md](docs/flow.md) | Flow diagram |
| [docs/integration.md](docs/integration.md) | How this would plug into an existing booking platform |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Each choice, with its reason |
| [results](results) | Test cases, LangSmith traces, embedding comparison |
| [data/finetune_samples.jsonl](data/finetune_samples.jsonl) | 10 training examples: customer reply to JSON |
