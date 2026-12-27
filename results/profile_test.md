# Does the model hear busy, confused and frustrated customers?

Written by `uv run python -m voice_agent.cli profiles`. Call model: `groq:openai/gpt-oss-120b`.

89 of 90 labels right. 3 mistakes in the fields that decide what happens to the visit.

The 30 sentences and labels were written before the prompt. After a first try of 10, the prompt was adjusted and a stricter check added to 2. They show that it works, not how accurate it is with real customers.

| Customer says | Expected | As expected |
|---|---|---|
| I'm driving, can you make this fast? | busy yes | yes |
| जल्दी बोलिए, मेरे पास टाइम नहीं है | busy yes | yes |
| Abhi office mein kaam chal raha hai, short mein batao | busy yes | yes |
| Yes confirm it, I have to run | busy yes | yes |
| Sorry, what is this call about? | confused yes | question: What is this call about?, expected None |
| मुझे कुछ समझ नहीं आ रहा, कौन सा बटन दबाना है? | confused yes | question: Which button should I press?, expected None |
| Landmark? What do you mean by that? | confused yes | question: What do you mean by that?, expected None |
| Matlab? Kya batana hai mujhe? | confused yes | yes |
| You people keep calling and nobody ever turns up! | frustrated yes | yes |
| कितनी बार बताऊँ? तंग आ गया हूँ आप लोगों से | frustrated yes | yes |
| Ek hafte se fridge band pada hai, bahut kharab service hai aapki | frustrated yes | yes |
| This is ridiculous, I'm at work and you call again. Just confirm it. | busy yes, frustrated yes | busy: not_said, expected yes |
| Samajh nahi aaya, aur mere paas time bhi nahi hai | busy yes, confused yes | yes |
| Ah, now I understand. The drum is not spinning. | confused no | yes |
| हाँ अब समझ गया, गणेश मंदिर के पास | confused no | yes |
| Take your time, I'm free now | busy no | yes |
| Koi baat nahi, ab gussa nahi hoon | frustrated no | yes |
| Yes, tomorrow is fine | nothing said | yes |
| पानी नहीं निकल रहा, डाकघर के सामने | nothing said | yes |
| I'm busy tomorrow, come on Friday | nothing said | yes |
| Kal main busy hoon, ghar pe nahi rahunga | nothing said | yes |
| I'm not sure, let me see | nothing said | yes |
| Pata nahi, dekhte hain | nothing said | yes |
| This stupid machine makes a terrible noise, near City Hospital | nothing said | yes |
| Do you take cards? | nothing said | yes |
| Technician kitne baje aayega? | nothing said | yes |
| Okay | nothing said | yes |
| Yes, that one | nothing said | yes |
| हाँ, वैसा ही कुछ | nothing said | yes |
| Mandir ke paas | nothing said | yes |
