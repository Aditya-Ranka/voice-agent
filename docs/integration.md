# Integration design: plugging into an existing booking platform

This is a design. The call queue and workers exist (see the README); the webhooks, the outbox and the links to a platform do not. **The booking platform stays the owner of bookings.** We keep a working copy, make the calls, and send back results.

```mermaid
flowchart LR
    P[Booking platform] -- "webhook: booking changed" --> API[Our API]
    API --> DB[(PostgreSQL)]
    DB --> Q[Call queue]
    Q --> W[Call workers<br/>call graph]
    W <--> T[Phone provider]
    T -- "webhook: call status" --> API
    W --> DB
    DB --> G[Scheduling graph]
    G <--> H[Office review screen]
    G --> O[Outbox]
    O -- "update booking" --> P
```

## APIs and webhooks

| Direction | Call | Purpose |
|---|---|---|
| Platform to us | `POST /webhooks/bookings` | Booking created, changed or cancelled |
| Website or missed call to us | `POST /enquiries` | Somebody new asked about a repair, so call them (built, for the browser call) |
| Phone provider to us | `POST /webhooks/calls` | Ringing, answered, no answer, ended |
| We ask the platform | `GET /bookings?date=` and `GET /technicians?date=` | Load the day, and each evening catch any webhook that was missed |
| We tell the platform | `PATCH /bookings/{id}` | Confirmed, cancelled or moved, with the reason |
| Office to us | `GET /handoffs`, `POST /handoffs/{id}/decision` | See and decide the cases sent to a person |

Paths on the platform's side are examples; its real API decides them. Webhooks are signed, and we check the signature before reading them. We reply `200` once the event is saved, and do the work afterwards.

## Tables

The existing tables stay. We add:

| Table or column | Why |
|---|---|
| `external_id`, `version` on customers, technicians and visits | Match the platform's records, and notice when our copy is old |
| `webhook_events` (event ID is the key) | The same event arriving twice is handled once |
| `calls`, `calls_parked` (PGMQ queues, already built) | Calls to make, and calls that kept failing |
| `outbox` | Updates to send. Written in the same transaction as the change, so none is lost |
| `handoffs` | Who took a case, what they decided and when |

## When something fails

| Failure | What happens |
|---|---|
| A webhook arrives twice, or late | The event ID removes repeats; an older `version` is ignored |
| A webhook never arrives | The evening `GET /bookings` finds the difference |
| The platform is down | The outbox retries with longer waits. After 10 tries, a person is alerted |
| The booking changed while we were calling | `PATCH` sends the `version` we knew. On a conflict we reload it and a person decides |
| A worker dies during a call | The job returns to the queue. We ring back and continue from the saved step |
| A call job keeps failing | After 3 tries it is set aside for a person, never dropped |
| The model provider is down | The other model, then a person |
| Someone asks not to be called | Checked again just before every call, and sent to the platform |

**Privacy:** phone numbers and recordings are personal data. Keep only what is needed, delete transcripts after an agreed time, and leave phone numbers out of model prompts and traces.

**Rollout:** first run beside the current process without changing any booking and compare the results. Then switch on updates for one area.
