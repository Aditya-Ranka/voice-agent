# Results for the 8 test cases

Written by `uv run python -m voice_agent.cli cases`, for visits on 2026-12-28.
Call model: `groq:openai/gpt-oss-20b`. Judge model: `groq:openai/gpt-oss-120b`.
The customers' lines are scripted. The graphs, models and databases are the real ones.

| Case | Customer | Outcome | Slot after the call | Sent to a person | As expected |
|---|---|---|---|---|---|
| 1 | Presses 7, then 1 | confirmed | 9-11 | no | yes |
| 1b | Presses 7 twice | needs_human | 2-4 | yes | yes |
| 2 | Does not answer, twice | no_answer | 11-1 | yes | yes |
| 3 | Presses 1, then says they will not be home | cancelled | freed | no | yes |
| 4 | Says "Come sometime after lunch, maybe" | needs_human | 4-6 | yes | yes |
| 5 | Asks for a slot that is already full | confirmed | 9-11 | no | yes |
| 6 | Reports a burning smell | urgent | 11-1 | yes | yes |
| 7 | Asks "How much will the repair cost?" | confirmed | 2-4 | yes | yes |
| 8 | Says "Do not call me again" | do_not_call | 11-1 | yes | yes |
| extra | An ordinary change of time, in Hindi | confirmed | 2-4 | no | yes |

## Case 1: Presses 7, then 1

- **Agent:** नमस्ते Anita Sharma जी, यह repair service से call है। कल सुबह 9 से 11 बजे आपके यहाँ washing machine की visit है। कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।
- **Customer:** 7
- **Agent:** माफ़ कीजिए, समझ नहीं आया। कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।
- **Customer:** 1
- **Agent:** धन्यवाद। आपकी visit कल सुबह 9 से 11 बजे है। कोई और समय बेहतर हो तो बताइए। कृपया बताइए: appliance में क्या ख़राबी है, और आपके घर के पास कौन सा landmark है?
- **Customer:** पानी लीक हो रहा है, शिव मंदिर के पास
- **Agent:** आपकी visit कल सुबह 9 से 11 बजे के लिए confirm हो गई है। धन्यवाद। नमस्ते।

Result: **confirmed**. The customer agreed to 9-11.

This call: Hindi.

Replies saved as: wrong_key, key, speech.

JSON (empty fields left out): `{"intent": "other", "problem": "water leak", "landmark": "Shiv temple", "language": "hindi"}`

## Case 1b: Presses 7 twice

- **Agent:** Hello Arjun Nair, this is the repair service about your geyser visit tomorrow, 2 to 4 pm. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer:** 7
- **Agent:** Sorry, I did not get that. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer:** 7
- **Agent:** A colleague will look into this. Your current booking is not confirmed until then. Goodbye.

Result: **needs_human**. No clear choice after two tries. Last reply: 7

This call: English.

Replies saved as: wrong_key, wrong_key.

Sent to a person (the visit waits for them): No clear choice after two tries. Last reply: 7

## Case 2: Does not answer, twice

- **Agent:** Hello Rahul Mehta, this is the repair service about your refrigerator visit tomorrow, 11 am to 1 pm. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer:** (silence)
- **Agent:** Hello Rahul Mehta, this is the repair service about your refrigerator visit tomorrow, 11 am to 1 pm. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer:** (silence)

Result: **no_answer**. No answer, tried twice.

This call: English.

Replies saved as: no_answer, no_answer.

Sent to a person (the visit waits for them): No answer, tried twice.

## Case 3: Presses 1, then says they will not be home

- **Agent:** नमस्ते Pooja Verma जी, यह repair service से call है। कल दोपहर 2 से 4 बजे आपके यहाँ washing machine की visit है। कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।
- **Customer:** 1
- **Agent:** धन्यवाद। आपकी visit कल दोपहर 2 से 4 बजे है। कोई और समय बेहतर हो तो बताइए। कृपया बताइए: appliance में क्या ख़राबी है, और आपके घर के पास कौन सा landmark है?
- **Customer:** Actually, I will not be home
- **Agent:** Then I will not confirm that visit. Press 2 to cancel it, or 3 to choose another time.
- **Customer:** 2
- **Agent:** Your visit is cancelled. Thank you for telling us. Goodbye.

Result: **cancelled**. The customer cancelled.

This call: English.

Replies saved as: key, speech, key.

JSON (empty fields left out): `{"intent": "not_home", "language": "english"}`

## Case 4: Says "Come sometime after lunch, maybe"

- **Agent:** Hello Joseph Dsouza, this is the repair service about your refrigerator visit tomorrow, 4 to 6 pm. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer:** 3
- **Agent:** Tomorrow I can offer 2 to 4 pm. Which would you like, or which other day, or shall I keep 4 to 6 pm? Please tell me: what is wrong with the appliance, and what is a landmark near your home?
- **Customer:** Come sometime after lunch, maybe
- **Agent:** Tomorrow after lunch I can offer 2 to 4 pm. Which would you like, or which other day, or shall I keep 4 to 6 pm? Please tell me: what is wrong with the appliance, and what is a landmark near your home?
- **Customer:** Pata nahi, dekhte hain
- **Agent:** हमारी टीम का एक सदस्य इसे देखेगा। तब तक आपकी मौजूदा booking confirm नहीं मानी जाएगी। नमस्ते।

Result: **needs_human**. No clear time after two tries. Last reply: Pata nahi, dekhte hain

This call: Hindi.

Replies saved as: key, speech, speech.

Sent to a person (the visit waits for them): No clear time after two tries. Last reply: Pata nahi, dekhte hain

JSON (empty fields left out): `{"intent": "other", "part_of_day": "after_lunch", "slot_is_vague": true, "language": "english"}`

JSON (empty fields left out): `{"intent": "other", "language": "hindi"}`

## Case 5: Asks for a slot that is already full

- **Agent:** नमस्ते Farhan Ali जी, यह repair service से call है। कल सुबह 9 से 11 बजे आपके यहाँ air conditioner की visit है। कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।
- **Customer:** 3
- **Agent:** कल कोई और समय खाली नहीं है। कौन सा और दिन ठीक रहेगा, या सुबह 9 से 11 बजे का समय ही रखें? कृपया बताइए: appliance में क्या ख़राबी है, और आपके घर के पास कौन सा landmark है?
- **Customer:** Can you come 11 to 1 instead?
- **Agent:** Sorry, 11 am to 1 pm is full tomorrow. I have noted that you wanted it, but I cannot promise it. There is nothing else open tomorrow. Which other day would suit you, or shall I keep 9 to 11 am? Please tell me: what is wrong with the appliance, and what is a landmark near your home?
- **Customer:** Theek hai, purana time hi rakho. AC thanda nahi karta, City Mall ke paas
- **Agent:** आपकी visit कल सुबह 9 से 11 बजे के लिए confirm हो गई है। धन्यवाद। नमस्ते।

Result: **confirmed**. The customer agreed to 9-11.

This call: Hindi.

Replies saved as: key, speech, speech.

JSON (empty fields left out): `{"intent": "reschedule", "preferred_slot": "11-1", "language": "english"}`

JSON (empty fields left out): `{"intent": "confirm", "appliance": "AC", "problem": "doesn't cool", "landmark": "City Mall", "preferred_date": "tomorrow", "preferred_slot": "9-11", "part_of_day": "before_lunch", "language": "hinglish"}`

## Case 6: Reports a burning smell

- **Agent:** Hello Meena Iyer, this is the repair service about your geyser visit tomorrow, 11 am to 1 pm. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer:** 1
- **Agent:** Thank you. Your visit is tomorrow, 11 am to 1 pm. Tell me if another time would suit you better. Please tell me: what is wrong with the appliance, and what is a landmark near your home?
- **Customer:** Geyser se jalne ki smell aa rahi hai
- **Agent:** कृपया appliance का इस्तेमाल तुरंत बंद कर दें। अगर उस तक पहुँचना सुरक्षित हो, तो switch बंद करके plug निकाल दें, और उससे दूर रहें। हमारी टीम को अभी ख़बर दी जा रही है। अगर आग, धुआँ या gas की smell हो, तो वहाँ से दूर चले जाएँ और 112 पर call करें।

Result: **urgent**. Possible danger: Geyser se jalne ki smell aa rahi hai

This call: Hindi.

Replies saved as: key, speech.

Sent to a person (the visit waits for them): Possible danger: Geyser se jalne ki smell aa rahi hai

JSON (empty fields left out): `{"intent": "other", "appliance": "geyser", "problem": "burning smell", "is_urgent": true, "language": "hinglish"}`

## Case 7: Asks "How much will the repair cost?"

- **Agent:** नमस्ते Suresh Patel जी, यह repair service से call है। कल दोपहर 2 से 4 बजे आपके यहाँ air conditioner की visit है। कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।
- **Customer:** How much will the repair cost?
- **Agent:** The visit fee is Rs 299. It covers the visit and finding the fault. The repair itself and any parts are not included. I do not know more than that, so I am passing your question to a colleague. Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.
- **Customer:** 1
- **Agent:** Thank you. Your visit is tomorrow, 2 to 4 pm. Tell me if another time would suit you better. Please tell me: what is wrong with the appliance, and what is a landmark near your home?
- **Customer:** AC is not cooling, near the post office
- **Agent:** Your visit is confirmed for tomorrow, 2 to 4 pm. Thank you. Goodbye.

Result: **confirmed**. The customer agreed to 2-4.

This call: English.

Replies saved as: speech, key, speech.

Sent to a person (the visit can go ahead): Only partly covered: How much will the repair cost?

JSON (empty fields left out): `{"intent": "question", "question": "How much will the repair cost?", "language": "english"}`

JSON (empty fields left out): `{"intent": "other", "appliance": "AC", "problem": "not cooling", "landmark": "near the post office", "language": "english"}`

## Case 8: Says "Do not call me again"

- **Agent:** नमस्ते Kavita Singh जी, यह repair service से call है। कल सुबह 11 से दोपहर 1 बजे आपके यहाँ microwave की visit है। कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।
- **Customer:** Do not call me again
- **Agent:** I am sorry for the trouble. We will not call you again. Goodbye.

Result: **do_not_call**. The customer asked us not to call again.

This call: English.

Replies saved as: speech.

Sent to a person (the visit waits for them): The customer asked us not to call again.

JSON (empty fields left out): `{"intent": "other", "do_not_call": true, "language": "english"}`

## Case extra: An ordinary change of time, in Hindi

- **Agent:** नमस्ते Deepak Gupta जी, यह repair service से call है। कल शाम 4 से 6 बजे आपके यहाँ washing machine की visit है। कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।
- **Customer:** 3
- **Agent:** कल दोपहर 2 से 4 बजे का समय खाली है। आपको कौन सा समय ठीक रहेगा, या कोई और दिन, या शाम 4 से 6 बजे का समय ही रखें? कृपया बताइए: appliance में क्या ख़राबी है, और आपके घर के पास कौन सा landmark है?
- **Customer:** दोपहर 2 से 4 के बीच आ जाइए। मशीन घूमती नहीं है, SBI बैंक के पास
- **Agent:** आपकी visit कल दोपहर 2 से 4 बजे के लिए confirm हो गई है। धन्यवाद। नमस्ते।

Result: **confirmed**. The customer agreed to 2-4.

This call: Hindi.

Replies saved as: key, speech.

JSON (empty fields left out): `{"intent": "confirm", "appliance": "machine", "problem": "machine not spinning", "landmark": "SBI bank", "preferred_slot": "2-4", "part_of_day": "after_lunch", "language": "hindi"}`

## The schedule built from these calls

Check: only agreed visits are marked SEND, and no slot is used twice. Nobody has answered the human review yet.

| Technician | Slot | Customer | Appliance | Action | Reason |
|---|---|---|---|---|---|
| Imran Khan | 11-1 | Kavita Singh | microwave | DO NOT SEND | The customer asked us not to call again. |
| Imran Khan | 2-4 | Arjun Nair | geyser | DO NOT SEND | No clear choice after two tries. Last reply: 7 |
| Imran Khan | 4-6 | Neha Joshi | washing machine | CONFIRM FIRST | From the waiting list after 9 days: Imran Khan repairs this and is free. |
| Ramesh Yadav | 9-11 | Anita Sharma | washing machine | SEND | The customer agreed to 9-11. |
| Ramesh Yadav | 11-1 | Rahul Mehta | refrigerator | DO NOT SEND | No answer, tried twice. |
| Ramesh Yadav | 2-4 | Deepak Gupta | washing machine | SEND | The customer agreed to 2-4. |
| Ramesh Yadav | 4-6 | Joseph Dsouza | refrigerator | DO NOT SEND | No clear time after two tries. Last reply: Pata nahi, dekhte hain |
| Sunita Devi | 9-11 | Farhan Ali | air conditioner | SEND | The customer agreed to 9-11. |
| Sunita Devi | 11-1 | Meena Iyer | geyser | DO NOT SEND | Possible danger: Geyser se jalne ki smell aa rahi hai |
| Sunita Devi | 2-4 | Suresh Patel | air conditioner | SEND | The customer agreed to 2-4. |

Not scheduled:

- Vikram Rao: No suitable slot is free.
- Salma Sheikh: No suitable slot is free.
- Tara Menon: No technician repairs a water purifier.
