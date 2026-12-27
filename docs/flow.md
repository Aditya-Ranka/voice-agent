# Flow diagram

## Graph 1: one call, once per customer

```mermaid
flowchart TD
    start([Start]) --> dnc{Asked not to<br/>be called?}
    dnc -- yes --> save
    dnc -- a new customer --> intake[New customer<br/>who, where, when, read back]
    intake --> listen
    intake -- saved after a yes,<br/>or unclear twice --> save
    understand -- new customer --> intake
    faq --> intake
    dnc -- no --> calling[Calling agent<br/>1 confirm, 2 cancel, 3 reschedule]
    calling --> listen[/Wait for the reply/]
    detail[Detail agent<br/>time, problem, landmark] --> listen
    listen --> understand[Understand<br/>save the reply, turn speech into JSON]
    understand -- danger --> safety[Safety advice,<br/>alert a person now]
    understand -- do not call --> stop[Apologise,<br/>block later calls]
    understand -- a question --> faq[FAQ lookup<br/>answer, or pass to a person]
    understand -- menu or change of mind --> calling
    understand -- details --> detail
    understand -- no answer, or models failed --> save
    faq --> calling
    faq --> detail
    calling -- confirm or reschedule --> detail
    calling -- cancelled or unclear twice --> save
    detail -- agreed or unclear twice --> save
    safety --> save
    stop --> save
    save[Save the call] --> done([End])
```

- The checks after "Understand" run in that order, so danger always comes first.
- "Understand" also notes whether the customer is busy, confused or frustrated. That changes the wording and the order of the questions, not the arrows above. The one exception: a confused customer gets one extra chance before an unclear reply ends the call.
- "New customer" replaces the calling and detail agents in the first call after an enquiry. The checks after "Understand" are the same ones, in the same order.
- "Wait for the reply" pauses the graph. Its state is in PostgreSQL, so a stopped call can continue later.
- An unanswered call is tried once more. If both models fail, the call is saved, sent to a person and marked as failed in LangSmith.

## Graph 2: the schedule, once after the calls

```mermaid
flowchart TD
    load[Load the call results<br/>and waiting list] --> judge[Judge<br/>rules, then the model]
    judge -- unclear or urgent cases --> review[/Human review<br/>send, remove or move/]
    judge -- nothing to review --> solve
    review --> solve[Solver<br/>assign technicians, save the schedule]
    solve --> log[Log each decision<br/>with a one-line reason]
    log --> done([End])
```

The solver keeps booked visits first, then customers who asked for a full slot and never settled on a time, then the waiting list, longest wait first.

| Label | Meaning |
|---|---|
| SEND | The customer or a person said yes |
| CONFIRM FIRST | From the waiting list, or moved to a new time |
| DO NOT SEND | Nobody has settled this visit |

## Why two graphs

Calls happen through the day, one per customer. The schedule can only be built once, when they are done. As one graph, a single slow call would hold up everything. The databases connect the two, so either can be rerun alone.
