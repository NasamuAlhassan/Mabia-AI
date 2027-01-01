# Answers for the application form

These are the answers for the Google Form of the Ghana AI Innovation Challenge 2027. The form closes on 29 March 2027. Each answer is within the word limit the form gives.

## Dataset 1 (required)

**Name:** UGSpeechData (University of Ghana), as released in WAXAL

**Owner:** University of Ghana. Released by Google and its partners.

**Licence:** CC BY 4.0

**Link:** <https://huggingface.co/datasets/google/WaxalNLP>

**How we use it:** We trained our Dagbani speech recogniser on its Dagbani part only (9,273 clips, 45.3 hours). We also used its Ewe and Akan parts for our Ewe and Twi recognisers.

## Dataset 2

**Name:** Financial Inclusion Speech Dataset

**Owner:** Ashesi University and Nokwary Technologies

**Licence:** CC BY 4.0

**Link:** <https://github.com/Ashesi-Org/Financial-Inclusion-Speech-Dataset>

**How we use it:** It is one of the sources for our Twi speech recogniser.

## Link to the prototype

<https://mabia-ai.vercel.app>

Choose "Try the demo" on the first screen. No account is needed. "Watch a call happen" opens the four demo phones.

Code: <https://github.com/NasamuAlhassan/Mabia-AI>

## Data ethics (150 words)

Mabia holds no real patient data. Every household in the repository and in the public prototype is invented.

Our models were trained on published speech and text. The dataset we name first, UGSpeechData from the University of Ghana, is CC BY 4.0. Most of the other data and the base models allow non-commercial use only. We list each one with its owner, licence and limits in docs/DATA_AND_MODELS.md.

In a pilot, a woman's consent is recorded at enrolment and she can decline calls. Nothing she says on a real call is sent to a hosted service. A machine translation or voice is not played to her until a speaker of her language approves it.

A model never decides. What it hears only raises an alert for a health worker to confirm.

A pilot with real households will register under the Data Protection Act, 2012 (Act 843).

## AI/ML approach (250 words)

Mabia uses models for language and written rules for care.

We trained our own models and serve them from our own language service. Speech recognition is w2v-BERT 2.0 fine-tuned with a CTC head for Dagbani, Ewe, Twi and Kusaal, and Meta's MMS for Hausa. Translation is NLLB-200 (600M) fine-tuned on 862,468 sentence pairs, with Dagbani and Kusaal added. Each language has a voice fine-tuned from MMS-VITS.

When a woman speaks, the recogniser writes her words in her own language. A yes or a no is read from those words against a short word list. Danger signs are looked for in her own words and in the English translation. These are word lists, so a speaker of the language can read and correct them.

Risk, nutrition advice and the contact schedule are written rules that follow WHO and Ghana Health Service practice. A health worker can read a rule and overrule it. Every event is kept in an append-only log, so a pilot can produce the outcome data a trained risk model would need.

A model never acts alone. What it hears only raises an alert, and a health worker confirms before anyone is contacted.

On the WAXAL Dagbani test set our recogniser's word error rate fell from 0.872 to 0.358. In our own test of 365 round trips with a machine voice, Mabia raised no false alarm and never read a no as a yes, but it missed most spoken danger signs. So the keypad stays the complete path.
