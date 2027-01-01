# Mabia AI: technical abstract

**Ghana AI Innovation Challenge 2027, Healthcare**

**Prototype:** <https://mabia-ai.vercel.app> · **Code:** <https://github.com/NasamuAlhassan/Mabia-AI>

## 1. Problem and objectives

Mabia AI calls a pregnant woman on any phone, in her own language, asks her about danger signs, and brings a driver and a ready health facility when she reports one.

In Ghana, 234 women died for every 100,000 live births in 2023. The target for 2030 is under 70. The north carries more of the risk: in the Northern Region 70.3% of births take place in a health facility, against 86% for the country (2022 Ghana Demographic and Health Survey).

Most health lines wait for the woman to call. That only works if she knows something is wrong, has airtime, and can use English or read a screen. Many women in the north cannot count on these. But 94% of Ghanaian households own a mobile phone, and a basic phone is enough for a voice call.

Our objectives are:

1. Reach her first. Call every enrolled woman at the eight antenatal contacts the World Health Organization recommends, in her language.
2. Let her answer in her own voice, and understand her well enough to alert a health worker.
3. When she reports a danger sign, get a health worker to confirm it, ring community drivers in turn until one accepts, and tell the facility before she arrives.
4. Keep a person in charge. The system recommends and a health worker decides.

## 2. Datasets

Our primary dataset is **UGSpeechData**, collected by the University of Ghana and released in WAXAL under CC BY 4.0 (<https://huggingface.co/datasets/google/WaxalNLP>). We trained our Dagbani speech recogniser on its Dagbani part only: 9,273 clips, 45.3 hours. Most women in our first area, around Tamale, speak Dagbani, so this is the model that hears them.

We also used the Financial Inclusion Speech Dataset from Ashesi University (CC BY 4.0) and KasaSpeech (Apache-2.0) for Twi, GhanaNLP community sets for Twi and Kusaal, and Bible narration for the voices. Most of this other data, and the base models from Meta, allow non-commercial use only. `docs/DATA_AND_MODELS.md` in the repository lists every dataset and model with its owner, licence and limits.

Mabia holds no real patient data. Every household in the prototype is invented.

## 3. Methodology

Mabia has two kinds of logic, and we keep them apart.

**Models, for language.** We trained our own models and serve them from our own language service. Recognition is w2v-BERT 2.0 fine-tuned with a CTC head for Dagbani, Ewe, Twi and Kusaal, and Meta's MMS for Hausa. Translation is NLLB-200 (600M) fine-tuned, with Dagbani and Kusaal added because the base model has neither. Each language has one voice, fine-tuned from MMS-VITS.

When a woman speaks, the recogniser writes her words in her own language. A yes or a no is read from those words against a short word list. Danger signs are looked for twice: in her own words, and in the English translation that her health worker reads.

**Rules, for care.** Risk, nutrition advice and the contact schedule are written rules that follow World Health Organization and Ghana Health Service practice. We chose rules because a health worker can read a rule and overrule it, and because no Ghanaian dataset of outcomes exists yet to train on. Every event is kept in an append-only log, so a pilot can produce that dataset.

**Safety.** A model never acts alone. What it hears only raises an alert, and a health worker confirms before a family or a driver is contacted. A machine translation or voice is not played on a real call until a speaker approves it. Nothing a patient says on a real call is sent to a hosted service. The keypad path is complete, so a call still works where the models are weak.

The health worker's app works offline and syncs later. Calls run on Africa's Talking or on a built-in simulator, so the whole service can be shown on four on-screen phones at no cost.

## 4. Preliminary results

The prototype is live and works from start to finish. On four on-screen phones, Mabia calls a mother, she reports bleeding, her health worker confirms it, two drivers are rung in turn and the facility is told. More than 900 automated tests cover the backend.

**The recogniser on real speech.** On the WAXAL Dagbani test set, fine-tuning cut the word error rate from 0.872 to 0.358 and the character error rate from 0.335 to 0.122. We checked this ourselves through the live service, on 100 test clips from 87 speakers: word error rate 0.372 (95% interval 0.341 to 0.406), and one amber false alarm in 100 clips that name no danger sign. Translation scores 37.52 chrF++ from English to Dagbani and 49.94 from Dagbani to English.

**The whole pipeline on maternal health sentences.** We wrote 36 sentences with a danger sign and 16 with none, added yes and no answers, and ran them in each language: 365 round trips in all. The service's own voice spoke them, so this tests the pipeline and not yet real speech.

| Result | Dagbani | Kusaal | Twi | Ewe | Hausa |
|---|---|---|---|---|---|
| False alarms | 0 of 16 | 0 of 16 | 0 of 16 | 0 of 16 | 0 of 16 |
| Yes or no read as the opposite | 0 of 7 | 0 of 6 | 0 of 6 | 0 of 5 | 0 of 7 |
| Spoken yes or no read correctly | 0 of 7 | 0 of 6 | 4 of 6 | 1 of 5 | 3 of 7 |
| Danger sign found in a spoken message, in 24 wordings kept aside | 0 | 1 | 4 | 2 | 3 |
| Danger sign still found after translation alone, with no speech, of 36 | 2 | 0 | 9 | 10 | 25 |

Mabia raised no false alarm and never took a no for a yes. But it misses most spoken danger signs today, and the last row shows why: most are lost when her words are translated into English, before speech is involved. So the keypad is the complete path, every voice message reaches her health worker with the recording, and Mabia now reads her own words as well as the English. One spoken message takes 3 to 5 seconds.

## 5. Impact and scale

Mabia needs no smartphone, no data and no reading from the mother. It fits Ghana's CHPS structure: the person who confirms an alert is the community health officer who already serves that zone, and the drivers live in her community.

It is cheap to run. One Ghanaian provider, Arkesel, publishes a voice rate of GHS 0.15 a minute. At that rate, eight calls of three to five minutes cost about GHS 4 to 6 for a whole pregnancy. The language models are ours, so they add no cost per call.

The service speaks Dagbani, Kusaal, Twi, Ewe and Hausa today. A new language needs speech and text data, and a speaker to approve the wording.

The next step is a pilot in one CHPS zone near Tamale with the Ghana Health Service, with consent at enrolment and registration under the Data Protection Act, 2012. Before it, we will test the recognisers on real recordings, ask speakers to check our word lists, and record a small, consented set of maternal health speech to tune the models.

## 6. Team

| Member | Role | Institution |
|---|---|---|
| Prince Nasamu Alhassan | Engineering and AI lead. Trained the speech and translation models and built the backend. | University of Ghana, Legon (Mathematical Science with Computer Science) |
| Joshua Akum Winyelsum | Full-stack and design. Builds the health worker's app. | University for Development Studies, Tamale (Computer Science) |
| Dawuda Mardia | Nutrition and community research. Owns the local food model. | University for Development Studies, Tamale (Food and Nutrition) |
