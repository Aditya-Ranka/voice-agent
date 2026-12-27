# Speech test

Written by `uv run python -m voice_agent.cli clips`, with `saaras:v4` in `codemix` mode.

- The call understood **10 of 10** clips.
- Word error rate: **6%** (4 of 64 words).
- Average wait: 0.2 s a clip.

| Clip | Said | Heard | Word errors | Understood |
|---|---|---|---|---|
| 01 | Yes, please come tomorrow. | Yes, please come tomorrow. | 0 of 4 | yes |
| 02 | My fridge is not cooling, near the post office. | My fridge is not cooling near the post office. | 0 of 9 | yes |
| 03 | Can you come between 2 and 4 instead? | Can you come between 2 and 4 instead? | 0 of 8 | yes |
| 04 | हाँ, कल आ जाइए। | हाँ, कल आ जाइए। | 0 of 4 | yes |
| 05 | मशीन से पानी लीक हो रहा है, शिव मंदिर के पास। | machine से पानी leak हो रहा है, शिव मंदिर के पास। | 2 of 11 | yes |
| 06 | कल घर पर कोई नहीं होगा। | कल घर पर कोई नहीं होगा। | 0 of 6 | yes |
| 07 | मुझे दोबारा फ़ोन मत करना। | मुझे दोबारा phone मत करना। | 1 of 5 | yes |
| 08 | Visit cancel कर दीजिए। | Visit cancel कर दीजिए। | 0 of 4 | yes |
| 09 | Geyser से जलने की smell आ रही है। | गीज़र से जलने की smell आ रही है। | 1 of 8 | yes |
| 10 | Repair में कितना खर्चा आएगा? | repair में कितना खर्चा आएगा? | 0 of 5 | yes |

One speaker and a few short sentences, so this shows that it works, not how accurate it is in general. The word error rate also counts a word that is right but in the other script.
