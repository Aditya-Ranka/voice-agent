# Voice AI agent for repair visits

A home appliance repair service has 10 visits booked for tomorrow. This system calls each customer, confirms the visit, collects the details, and builds tomorrow's schedule, so technicians do not reach locked or unready homes.

It works as a **text simulation** of the calls: you type the customer's side. It understands Hindi, English and Hinglish, and replies in Hindi or English. All data is made up.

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

`seed --reset` deletes this project's PostgreSQL tables and loads them again. Add `--demo` to leave out one of the 10 visits, so that a [new customer](#a-new-customers-first-call) can take its slot. Use it on a new day, because the visits are always for tomorrow (India time).

## Using it

| Command (after `uv run python -m voice_agent.cli`) | What it does |
|---|---|
| `call 6` | Play customer 6. Type `1`, `2`, `3` or a sentence; Enter alone means silence |
| `call --new` | Play a new customer, who has no visit yet |
| `call 6 --resume CALL_ID` | Continue a call that was cut off |
| `plan` | Build the schedule, asking you about unclear or urgent cases |
| `schedule` | Tomorrow's schedule by technician, using [queries.sql](sql/queries.sql) |
| `handoffs` | Cases sent to a person, from MongoDB |
| `ask "How can I pay?"` | Try the FAQ and price list |
| `cases` | Run the 8 test cases on freshly loaded data and write the results |
| `serve` | Start the web API and the browser voice call on this computer |
| `clips` | Test the speech recognition on your own recordings |
| `profiles` | Test whether the model hears busy, confused and frustrated customers (30 requests, about 10 minutes) |
| `worker` | Take calls from the queue, with simulated customers |

In MongoDB Atlas, the filter for cases sent to a person is `{ "sent_to_human": true }` on `decision_logs`.

To change a model, edit `CALL_MODEL` or `JUDGE_MODEL` in `.env`. Another provider also needs its key and its LangChain package.

## Test cases

All 8 gave the expected result in one full run with the real models and databases: 20b for the calls, 120b for the judging. The customers' lines were scripted. The [full results](results/test_cases.md) have every conversation.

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

## Hindi and English

The agent opens in the language on the customer's record, then follows the customer. A reply in Hindi or a mix changes it to Hindi. An English reply changes it to English only from 4 words, because Hindi speakers also say "OK" or "yes, confirm". Danger is the exception: it is answered in the language it was reported in, however short.

Every line and every FAQ entry is written in both languages, not translated by a model, so a price or a promise cannot change on the way. A test compares the numbers in each pair. Questions are matched against the English entries only, and reasons for the office stay in English.

## Adapting to the customer

Every call has a profile: Hindi-speaking, busy, confused, frustrated, each on or off. The call model notes them in the same request that reads the reply, so this adds no waiting.

| The customer is | The agent |
|---|---|
| busy | uses short lines |
| confused | uses plain words and asks one question at a time: time, fault, landmark |
| frustrated | apologises when it first notices and at the end, and nothing more |

- For each reply the model says `yes`, `no` or `not_said` for each flag. `not_said` keeps the flag as it was, so a busy customer stays busy until they say otherwise. Confused wins over busy.
- **The profile changes how the agent asks, never what happens to the visit.** A test replays the 8 cases, the schedule and 23 more calls under all 8 combinations in both languages, and compares them with the results from before this feature. A confused customer may give a detail the agent would otherwise have stopped asking for.
- The one intended exception: a confused customer gets one extra chance per call before an unclear reply sends them to a person.
- With the real 120b model, [89 of 90 mood labels](results/profile_test.md) were right on 30 sentences we wrote. That shows it works, not how accurate it is with real customers.
- All lines are still written by hand. Safety advice, "do not call", handovers and FAQ answers are the same for everyone.
- A mood often sounds like a question ("can you make this fast?"). If the FAQ has nothing on it, the agent does not say "I am passing your question to a colleague" and simply goes on. The office still gets the question.
- The agent gives a confused customer examples, such as "a temple". The model never sees them, so it cannot mistake them for the customer's landmark.

## A new customer's first call

Someone who asked about a repair is not in the data yet. The agent calls, takes their details, and turns them into a customer with a visit. After that they are an ordinary customer: they get the normal confirmation call and appear in the schedule.

```mermaid
flowchart LR
    E[Enquiry:<br/>only a phone number] --> Q[Name, appliance,<br/>fault, address, time]
    Q --> R{Read back:<br/>is this right?}
    R -- a correction --> Q
    R -- yes --> S[(Customer, visit and booking,<br/>in one transaction)]
    S --> C[Later: the normal<br/>confirmation call]
```

- To try it, load the data with `seed --reset --demo`, run `serve` and choose **A new customer**. The free slot is 4 to 6 pm with a technician who repairs washing machines, geysers and microwaves.
- **Nothing is saved as a customer before they agree to the read-back.** If they hang up, report danger or ask not to be called, there is no profile, and the office sees the call.
- The agent offers only times that are free with a technician who has the skill. If there are none, they join the waiting list. If they name another day, the office arranges it.
- It starts in English, follows the customer, and saves the language they end up using.
- This call has its own prompt and JSON format. The other calls keep theirs, so their results and the training samples still apply.

## Talk to the agent

This needs a Sarvam key in `.env` (`SARVAM_API_KEY`; a new account comes with free credit). On freshly loaded data, run:

```bash
uv run python -m voice_agent.cli serve
```

Open `localhost:8000`, choose a customer to play and start the call. Press a key, hold the red button (or the space bar) to talk, or type.

```mermaid
flowchart LR
    You -- recording --> STT[Sarvam speech to text]
    STT -- text --> G[Call graph]
    G -- agent line --> TTS[Sarvam text to speech]
    TTS -- sound --> You
```

It is the same call graph as in the text calls. Speech is turned into text before it and back into speech after it.

To test the speech recognition on your own voice, record the 10 sentences at `localhost:8000/record`, then run the `clips` command. The recordings stay out of Git, but the test sends them to Sarvam.

On my voice, the call understood [10 of 10 sentences](results/speech_test.md) in Hindi, English and a mix. All 4 of the 64 words counted as wrong were the right word in the other script, such as "phone" for "फ़ोन". This is one person reading short sentences aloud, so noisy lines and other accents are untested.

## Many calls at once

`POST /calls` puts the day's calls in a queue. Any number of workers take calls from it, each running the same call graph. The queue is PGMQ, which lives inside PostgreSQL, so there is no extra server.

```mermaid
flowchart LR
    API[Web API] -- queue the day --> Q[(Call queue)]
    Q --> W1[Worker 1]
    Q --> W2[Worker 2]
    Q --> W3[Worker 3]
    W1 & W2 & W3 --> G[Call graph]
    W1 & W2 & W3 -- keeps failing --> P[(Parked calls)]
    P -- a person retries --> Q
```

Start the server and as many workers as you like, each in its own terminal, on freshly loaded data:

```bash
uv run python -m voice_agent.cli serve
uv run python -m voice_agent.cli worker --reply-seconds 2
curl -X POST localhost:8000/calls
```

The API also has `GET /calls` (progress), `GET /parked`, `POST /parked/{id}/retry`, `GET /schedule` and `GET /handoffs`. Try them at `localhost:8000/docs`.

In a [check with real worker programs](results/scaling.md) and a fake model, three workers took about half the time of one. When one was killed during a call, another finished that call, with no reply lost or saved twice.

## When something fails

- **Rate limit:** wait as long as the provider asks, up to 30 seconds, then use the other model.
- **Model error or invalid JSON:** try again once, then the other model twice, then a person.
- **Crash during a call:** each step is saved, so the call resumes where it stopped, with nothing saved twice.
- **A worker dies:** its job reappears after 30 seconds and another worker continues the call.
- **A call keeps failing:** it is tried 3 times, with longer waits, then parked for a person. The visit is marked DO NOT SEND.
- **Speech recognition fails:** the page says so and the call waits. Talk again, press a key or type.
- **The agent's voice fails:** its lines still appear as text.
- **A reply arrives twice, or again after an error:** it is used once, and never for the next question.
- **The page is closed during a call:** that counts as hanging up.
- **FAQ search down:** the question goes to a person and the call continues.
- **Nobody reviews a case:** the visit is marked DO NOT SEND.

## Limits

- The voice call is in the browser. Real phone calls are not built yet.
- It is press-to-talk: the customer takes turns with the agent.
- The agent changes language on what the model hears, so a wrong guess means one line in the other language. A Hindi customer who gives only short English replies keeps hearing Hindi.
- Customer audio is sent to Sarvam. This project does not store it, only the text.
- The test cases are one run of scripted conversations, so they do not measure accuracy with real customers.
- Groq's free tier allows 10 requests a minute and 100 a day per model. More workers do not raise that limit.
- Each worker holds 3 database connections, and Supabase's free session pooler allows 15 in all. So run at most 3 workers next to the web server.
- The API has no login, so it only listens on your own computer.
- The workers' customers are simulated. On a real phone, continuing a call would mean ringing back.
- A new customer can take a free slot while others are on the waiting list. That list is filled once, in the evening, from the slots still free. A real service might offer the slot to the longest-waiting customer first.
- The first call was tried twice with the real model, in English and in Hindi, with typed replies. It does not recognise someone who is already a customer.
- Waiting-list customers are given a slot before anyone asks them, so they are marked CONFIRM FIRST.

## Where things are

| Path | Contents |
|---|---|
| [src/voice_agent](src/voice_agent) | `call_graph.py`, `schedule_graph.py`, `solver.py`, `rag.py`, `call_queue.py`, `worker.py`, `api.py`, `speech.py`, `pages/`, `prompts.py`, `models.py` |
| [docs/flow.md](docs/flow.md) | Flow diagram |
| [docs/integration.md](docs/integration.md) | How this would plug into an existing booking platform |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Each choice, with its reason |
| [results](results) | Test cases, LangSmith traces, scaling check, speech test, embedding comparison |
| [data/finetune_samples.jsonl](data/finetune_samples.jsonl) | 10 training examples: customer reply to JSON |
