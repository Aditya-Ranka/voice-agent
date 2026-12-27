# Embedding model test

16 questions the FAQ answers and 6 it does not, in Hindi, Hinglish and English. The questions were written before the first run.
This is a small test on our own questions: it can rule a model out, but not separate close scores.

| Model | Right entry first | Right entry in top 3 | Lowest score, right entry | Highest score, question not covered | Median time |
|---|---|---|---|---|---|
| ollama:embeddinggemma | 13/16 | 13/16 | 0.29 | 0.53 | 25 ms |
| ollama:qwen3-embedding:0.6b | 15/16 | 15/16 | 0.38 | 0.49 | 47 ms |
| ollama:bge-m3 | 13/16 | 14/16 | 0.37 | 0.64 | 41 ms |

## Right entry not first

| Model | Question | Right entry | Its rank | Ranked first |
|---|---|---|---|---|
| ollama:embeddinggemma | Technician ke aane ka kitna charge hai? | Visit fee | 4 | How can I pay? |
| ollama:embeddinggemma | How many hours will the technician need? | How long does a visit take? | 5 | How do I know the technician is genuine? |
| ollama:embeddinggemma | Kitna time lagega repair mein? | How long does a visit take? | 4 | Is there a warranty on the repair? |
| ollama:qwen3-embedding:0.6b | Kitna time lagega repair mein? | How long does a visit take? | 4 | Is there a warranty on the repair? |
| ollama:bge-m3 | Technician ke aane ka kitna charge hai? | Visit fee | 8 | How can I pay? |
| ollama:bge-m3 | Kitna time lagega repair mein? | How long does a visit take? | 4 | Is there a warranty on the repair? |
| ollama:bge-m3 | गीज़र की सफाई का क्या रेट है? | Geyser descaling | 2 | Washing machine deep cleaning |
