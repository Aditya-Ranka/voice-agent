# LangSmith traces

Both are in the `shramii-voice-agent` LangSmith project. Their share links are sent with the submission.

| | Successful | Failed |
|---|---|---|
| Trace ID | `01a2b52d-2f46-7754-b27c-a8734bb2cf3d` | `01a2b52b-9139-70d5-bc13-21de8d855a92` |
| Thread ID | `visit7-try1-5c716fcc` | `visit2-try1-94c43ee0` |
| What happens | Test case 7: the customer asks what the repair costs, hears the visit fee, then confirms | The model key is invalid, so both models fail twice |
| How it ends | `confirmed`; the question goes to a person | The case goes to a person, the customer is told, then `fail_run` raises an error so that the run is marked as failed |

The failure is real, not simulated: the call was made with an invalid key.

```bash
GROQ_API_KEY=invalid-test-key uv run python -m voice_agent.cli call 2
```
