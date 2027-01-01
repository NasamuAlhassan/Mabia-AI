# Data and models

This page lists every dataset and model that Mabia AI depends on. For each one it says who owns it, what the licence is, and how Mabia uses it.

We wrote it for two reasons. The Ghana AI Innovation Challenge asks that all data sources are documented, with their owner, licence and restrictions (terms 5.3 and 8.3). And anyone who reviews the code should be able to check what we claim.

Checked on 1 January 2027. Where a model card and the training code disagreed, we followed the training code.

## 1. Where Mabia uses machine learning

Mabia has two kinds of logic, and we keep them apart.

**Rules, with no training data.** The risk engine, the nutrition engine and the contact schedule are written rules. A health worker can read a rule, question it and overrule it. The thresholds follow World Health Organization and Ghana Health Service practice:

| Rule | Value | Where it lives |
|---|---|---|
| Antenatal contacts | 8 contacts, at 12, 20, 26, 30, 34, 36, 38 and 40 weeks (WHO, 2016) | `backend/app/services.py` |
| Mother's arm measurement (MUAC) | below 23.0 cm is undernutrition in pregnancy | `backend/app/engines/risk.py` |
| Child's arm measurement (MUAC) | below 12.5 cm is moderate, below 11.5 cm is severe | `backend/app/engines/risk.py` |
| Diet of women (MDD-W) | at least 5 of 10 food groups | `backend/app/engines/nutrition.py` |
| Diet of children 6 to 23 months | at least 5 of 8 food groups | `backend/app/engines/nutrition.py` |
| Danger signs | eight signs that are an emergency on their own | `backend/app/engines/risk.py` |

**Models, for language.** Everything Mabia does with language goes through Tɛkyerɛma, our own language service. It is a Hugging Face Space: <https://huggingface.co/spaces/PrinceAlhassanNasamu/tekyerema-lang>. It serves models that Prince Nasamu Alhassan trained for Ghanaian languages.

| Capability | What Mabia uses it for | Where it lives |
|---|---|---|
| Translation, English to her language | Every line a call says is written once in English and translated once. A speaker of the language approves the wording before a real call uses it. | `backend/app/language/pipeline.py` |
| Speech (text to speech) | The approved lines are spoken in her language. A machine-made clip is held back on real calls until a worker has listened to it and approved it. | `backend/app/language/pipeline.py` |
| Recognition (speech to text) | On the demo phones a mother can say yes or no instead of pressing a key, and can leave a voice message in her own words. A worker can also test it on the Language screen. | `backend/app/language/listening.py`, `backend/app/api/simulator.py` |
| Translation, her language to English | What she said is put into English for the health worker, and for the danger sign finder. | `backend/app/language/tekyerema.py` |

The danger sign finder is not a model. It reads a spoken message twice. First it reads her own words against a table of words in her language (`backend/app/her_words.py`, with the table in `backend/app/language/danger_words.json`). Then it reads the English translation against a list of words and phrases for each danger sign (`backend/app/understanding.py`). A sign found either way is named, and the health worker is shown which word was heard and what it means. It can only raise an alert for a health worker to confirm. It cannot send anything by itself.

The table of words is short, and no speaker has checked it yet. Every language in it is marked `reviewed: false`, and every entry says where it came from. Hausa has words for 10 of the 12 signs, Twi and Ewe for 4, Dagbani for 3 and Kusaal for 1. A sign with no entry cannot be found in her own words. When a danger word is heard right after a word for "not", no alert is raised, and the health worker is shown what was heard so that a wrong reading is seen.

The recogniser's output is checked before anyone sees it. Text that is not Latin letters, digits and plain punctuation is refused and is never shown as what she said (`backend/app/language/listening.py`). We added this after our evaluation, in which the service's English recogniser returned symbols and letters from other scripts for every clip.

For the same reason Mabia does not listen in English for now. An English answer is pressed on the keypad. An English voice message is kept and reaches her health worker as a recording, with a note that it was not written down, and no danger sign is claimed or ruled out from it. The model's own card reports good results, so we think the fault is in how our service runs the model. `TEKYEREMA_ENGLISH_HEARING=1` turns listening on once that is fixed (`backend/app/language/tekyerema.py`).

Recognition is not used on a real telephone call yet. Nothing a patient says on a real line is sent to a hosted service. The note at the top of `backend/app/language/tekyerema.py` explains this rule, and the code enforces it. Before spoken answers are used on real calls, the recogniser has to run on the programme's own machine: `TEKYEREMA_URL` pointed at a self-hosted copy of the service.

There is a second guard for a database that holds real people. Once one call or one text has left it through a real telephone provider, the demo phones and the Language screen stop sending recordings to the recogniser. They start again only if the operator states that the service runs on the programme's own machine (`TEKYEREMA_SELF_HOSTED=1`). `backend/tests/test_voice_safety.py` checks this.

## 2. The Ghanaian dataset we name first

**UGSpeechData**, collected by the University of Ghana (HCI Lab, Wiafe and others), as released in **WAXAL** by Google and its partners.

| | |
|---|---|
| What it is | Speech from native speakers of Akan, Ewe, Dagaare, Dagbani and Ikposo, recorded in Ghana. 970,148 audio files (5,384 hours), of which 93,262 are transcribed (518 hours). |
| Owner | University of Ghana |
| Licence | CC BY 4.0, as stated on the WAXAL dataset card and on the Science Data Bank record |
| Where to get it | <https://huggingface.co/datasets/google/WaxalNLP> and <https://doi.org/10.57760/sciencedb.22298> |
| What we used | The Dagbani training split: 9,273 clips, 45.3 hours. Also the Ewe and Akan parts, for the Ewe and Twi recognisers. |
| What it gave us | `tekyerema-asr-dag`, the Dagbani recogniser. It was trained on this dataset only. |

Dagbani is the default language of a Mabia patient, so this is the model that hears a mother in the Northern Region say yes, no, or what is wrong.

One thing a reviewer should know. The lab's own GitHub page gives a different licence for UGSpeechData (CC BY-NC-ND 4.0). We used the WAXAL release, which is CC BY 4.0, and we cite that release.

## 3. The models, by language

Mabia's product languages are Dagbani, Kusaal, Twi, Ewe and Hausa, with English as the fallback. Frafra and Gonja are on the enrolment form but have no model in our service. The form says so.

All models below are at `https://huggingface.co/PrinceAlhassanNasamu/<name>`.

### Recognition

| Language | Model | Built on | Trained with | Reported result | Licence |
|---|---|---|---|---|---|
| Dagbani | `tekyerema-asr-dag` | w2v-BERT 2.0, from a KhayaAI base model (Apache-2.0) | WAXAL Dagbani only: 9,273 clips, 45.3 h | Word error rate on the WAXAL Dagbani test set fell from 0.872 to 0.358. Character error rate fell from 0.335 to 0.122. | CC BY 4.0 |
| Ewe | `tekyerema-asr-ctc-ewe-v3` | the same KhayaAI base | 25,730 clips (96.5 h): WAXAL Ewe and Ewe Bible narration | WAXAL Ewe word error rate 0.361 to 0.344. Bible Ewe 0.581 to 0.236. | CC BY-NC 4.0 |
| Twi | `tekyerema-asr-ctc-twi-v2` | w2v-BERT 2.0, from a GhanaNLP community Twi model | About 56,000 rows: Ashesi Financial Inclusion Speech Dataset, KasaSpeech, WAXAL Akan, a navigation corpus and our own recordings | The card reports a gain on its training sources and says itself that this is not a benchmark. We do not quote it. | CC BY-NC 4.0 |
| Kusaal | `tekyerema-asr-ctc-kus-v2` | w2v-BERT 2.0, from a KhayaAI Kusaal model (Apache-2.0) | About 6,700 rows: Kusaal scripture audio, GhanaNLP Ghana Speech and 70 of our own recordings | The card asks that its numbers are not quoted as benchmark quality. We do not quote them. | CC BY-NC 4.0 |
| Hausa | `facebook/mms-1b-all` with the Hausa adapter | Meta MMS, not fine-tuned by us | Meta's own data | None from us | CC BY-NC 4.0 |
| English | `whisper-large-v3-turbo-tekyerema-eng` | `openai/whisper-large-v3-turbo` | Ghana Speech and related Ghanaian corpora | The card reports a word error rate of 17.85 on Ghanaian English (AfriSpeech), against 29.74 for the base model. Served through our language service it did not return usable text in our evaluation, so Mabia does not listen in English yet. See the note in section 1. | CC BY-NC 4.0 |

### Translation

| Pairs | Model | Built on | Trained with | Licence |
|---|---|---|---|---|
| All pairs except English to Twi | `tekyerema-nllb600m-v3` | `facebook/nllb-200-distilled-600M`, with Kusaal and Dagbani added | 862,468 sentence pairs from many sources, listed in section 4 | CC BY-NC 4.0 |
| English to Twi | `tekyerema-nllb600m-v2` | the same | Up to 60,000 Twi and English pairs from the GhanaNLP community, and command pairs we wrote | CC BY-NC 4.0 |

Reported chrF++ scores for version 3 (higher is better), from the model card:

| Direction | Score |
|---|---|
| English to Dagbani | 37.52 |
| Dagbani to English | 49.94 |
| English to Kusaal | 40.80 |
| Kusaal to English | 61.84 |
| English to Twi | 34.88 |
| Twi to English | 44.74 |
| English to Ewe | 39.60 |
| Ewe to English | 38.70 |
| English to Hausa | 53.83 |
| Hausa to English | 55.82 |

These scores need care. The Twi, Ewe and Hausa scores use only the first 200 sentences of the FLORES+ test set. The Kusaal scores use a Wikipedia set whose own card warns that some of it may overlap with training data. The Dagbani scores use a held-out part of our own data.

### Voices

Each language has one voice.

| Language | Model | Built on | Trained with | Reported check | Licence |
|---|---|---|---|---|---|
| Dagbani | `tekyerema-tts-dag` (female) | MMS-VITS, from the Dagaare MMS voice | Dagbani Bible narration, 101 hours | 40 held-out sentences were spoken and then recognised. Character error rate 0.284, against 0.322 for the base voice. | CC BY-NC 4.0 |
| Kusaal | `tekyerema-tts-kus` (male) | MMS-VITS, from `facebook/mms-tts-kus` | 4,252 Old Testament clips, 10.5 hours | The same check on 40 Kusaal Wikipedia lines: 0.381, against 0.457 for the base voice. A native speaker preferred the new voice. | CC BY-NC 4.0 |
| Twi | `tekyerema-tts-twi` (male) | MMS-VITS, from `facebook/mms-tts-aka` | Asante Twi Bible narration | The same check on 40 FLORES sentences: 0.265, down from 0.342. A native listener approved it. | CC BY-NC 4.0 |
| Ewe | `tekyerema-tts-ewe` | MMS-VITS, from `facebook/mms-tts-ewe` | BibleTTS Ewe and WAXAL Ewe | None yet | CC BY-NC 4.0 |
| Hausa | `tekyerema-tts-hau` | MMS-VITS, from `facebook/mms-tts-hau` | BibleTTS Hausa and WAXAL Hausa | None yet | CC BY-NC 4.0 |
| English | `tekyerema-ghen-f5` | F5-TTS, from `SWivid/F5-TTS` | About 36 hours of Ghanaian English from two public speech datasets (26 h and 10 h, both listed in section 4), then 1,924 clips (3.7 h) of one speaker | None yet | CC BY-NC 4.0 |

The English voice is our own model like the others, and Mabia uses it for English lines. A deployment can switch it off with `TEKYEREMA_ENGLISH_VOICE=0` (`backend/app/language/tekyerema.py`). English lines are then read by the telephone provider's own voice on a real call, and by the browser on the demo phones.

### Other services Mabia can fall back to

| Service | Owner | Used for | Terms |
|---|---|---|---|
| Khaya API | GhanaNLP | Translation for Dagbani, Kusaal, Frafra, Twi and Ewe when our service does not answer | GhanaNLP's API terms, free tier |
| MMS voices (`facebook/mms-tts-*`) | Meta | A local Kusaal voice when neither service answers | CC BY-NC 4.0 |

## 4. Every dataset behind those models

"Ghanaian" below means the data was collected in Ghana or by a Ghanaian institution. "Ghanaian language" means the language is Ghanaian but the recording or collection was done by a body outside Ghana, or the collector is not documented.

| Dataset | Owner | What it holds | Licence | Ghanaian? | Link |
|---|---|---|---|---|---|
| UGSpeechData, in WAXAL | University of Ghana; released by Google and partners | Speech in Akan, Ewe, Dagbani, Dagaare, Ikposo | CC BY 4.0 | Yes | <https://huggingface.co/datasets/google/WaxalNLP> |
| Financial Inclusion Speech Dataset | Ashesi University and Nokwary Technologies | About 148 h in Akuapem Twi, Asante Twi, Fanti and Ga | CC BY 4.0 | Yes | <https://github.com/Ashesi-Org/Financial-Inclusion-Speech-Dataset> |
| KasaSpeech | Hugging Face account `Kennethdot` | 54,855 recordings, 95.6 h of Twi and English speech | Apache-2.0 | Yes | <https://huggingface.co/datasets/Kennethdot/Ghana_English-Twi_Code-switching_Speech> |
| Ghana Speech | GhanaNLP community | 2,247 h of Bible audio in 41 languages | CC BY-NC 4.0 | Ghanaian host, Ghanaian languages | <https://huggingface.co/datasets/ghananlpcommunity/ghana-speech> |
| Kusaal ASR dataset | Aligned and packaged by us. Audio from Davar Partners, Faith Comes By Hearing and Global Recordings Network. Text from GILLBT. | 30,820 clips, 81.7 h | Non-commercial for the audio | Ghanaian language | <https://huggingface.co/datasets/PrinceAlhassanNasamu/kusaal-asr-dataset> |
| Kusaal and English parallel corpus | Compiled by us | 34,568 sentence pairs | CC BY 4.0 on the compilation | Yes | <https://huggingface.co/datasets/PrinceAlhassanNasamu/kusaal-english-parallel-corpus> |
| Kusaal Wikipedia benchmark | Built by us | 1,000 sentence pairs, used for testing | CC BY-SA 4.0 | Yes | <https://huggingface.co/datasets/PrinceAlhassanNasamu/kusaal-wikipedia-benchmark> |
| Our own command recordings | Recorded by us | 286 clips in Twi, English and Kusaal | Not released | Yes, self-collected | Private |
| Pristine Twi and English sentences | GhanaNLP community | Up to 60,000 pairs used | CC BY-NC 4.0 | Yes | <https://huggingface.co/datasets/ghananlpcommunity/pristine-twi-english-parallel-sentences> |
| Kusaal and English parallel text | GhanaNLP | About 3,490 pairs used | Stated as CC BY 4.0, with a non-commercial note in the text | Yes | <https://huggingface.co/datasets/Ghana-NLP/KUSAAL_ENGLISH_PARALLEL_TEXT> |
| Navigation corpora | Hugging Face account `ghanaopenai` | Twi and Ewe speech, and 4,584 Dagbani sentence pairs | CC BY-NC 4.0 | Yes | <https://huggingface.co/datasets/ghanaopenai/navigation-corpus-twi-speech> |
| Kafui Dey Interviews English TTS | Hugging Face account `ghanaopenai` | About 113 h of conversational Ghanaian English, cut from published interviews. 26 h used. | CC BY-NC 4.0 | Yes | <https://huggingface.co/datasets/ghanaopenai/kafui-dey-english-tts> |
| The Peswa Podcast English TTS | Hugging Face account `ghanaopenai` | About 43.6 h of conversational Ghanaian English, cut from a published podcast. 10 h used. | CC BY-NC 4.0 | Yes | <https://huggingface.co/datasets/ghanaopenai/peswa-podcast-english-tts> |
| Dagbani Bible audio | Hugging Face account `fiifinketia`, from a GhanaNLP community set | 53,410 clips, 101 h | The tag says CC BY 4.0 and the source says non-commercial. We treat it as non-commercial. | Ghanaian language | <https://huggingface.co/datasets/fiifinketia/dagbani-bible-audio-text-tts> |
| BibleTTS | OpenSLR (SLR129), from Biblica | Bible narration in Asante Twi, Akuapem Twi, Ewe and Hausa | CC BY-SA 4.0 | Ghanaian languages, except Hausa | <https://www.openslr.org/129/> |
| open-bible-resources | Hugging Face account `davidguzmanr` | Bible narration in many languages | No licence stated | Not documented | <https://huggingface.co/datasets/davidguzmanr/open-bible-resources> |
| FLORES+ | Open Language Data Initiative | 1,012 test sentences, used for testing only | CC BY-SA 4.0 | No | <https://huggingface.co/datasets/openlanguagedata/flores_plus> |

The translation training set also draws on sources from outside Ghana: OPUS wikimedia, eBible, Gamayun (Hausa), MAFAND and AI4D. Most of the Hausa data is Nigerian or international. The Dagbani part is small, about 12,700 sentence pairs.

## 5. Data that Mabia itself holds

| Data | What it is | Where it lives |
|---|---|---|
| The call catalogue | Every line a call can say, written by us in English, with its translations | `backend/app/prompts.py` and the prompt table |
| Yes and no words | The words for yes and no in each language. They are marked as not yet reviewed by a speaker. | `backend/app/language/yesno_words.json` |
| Danger sign phrases | The English words and phrases the sign finder looks for | `backend/app/understanding.py` |
| Local food table | Foods of northern and southern Ghana, with the months each is available and what it costs. Compiled by our team. It is provisional and says so in the file. | `backend/app/data/foods.py` |
| Demo households | Invented women, families, drivers and facilities near Tamale. No real person is in this repository or in the public demo. | `backend/app/seed.py` |

## 6. Limits we want reviewers to know

1. **Most of the models are for non-commercial use only.** Only the Dagbani recogniser is CC BY 4.0. The base models from Meta (NLLB and MMS) are CC BY-NC 4.0, and so is much of the data. This is fine for research and for a pilot run without profit. A commercial service would need new licences or new data.
2. **Hausa does not rest on Ghanaian data.** The Hausa recogniser is Meta's model as it is, and the Hausa voice and translation data are Nigerian or international.
3. **The voices learnt from Bible narration.** The rights to that audio belong to the groups that recorded it, and they allow non-commercial use. One source states no licence at all.
4. **Some base models do not say what they were trained on.** The KhayaAI base models say only "religious texts". The Twi base model states no licence and no dataset.
5. **Our own recordings were in the training data.** So a score on them is not a fair test, and we do not report one.
6. **None of these models was tested on maternal health speech before this project.** Section 7 is our first step towards that.
7. **Machine output is never trusted alone.** A machine translation is not used on a real call until a speaker approves it. A machine clip is held back in the same way. What the recogniser hears only ever raises an alert for a health worker to confirm.

## 7. Our own evaluation

There are two tests in [`docs/evaluation/`](evaluation/). Each has the script that made it, so the numbers can be produced again.

| Test | What it asks | Whose speech | Script | Page |
|---|---|---|---|---|
| The whole pipeline | Is a danger sign still found after a sentence is translated, spoken, heard and translated back? | The service's own voice | `backend/scripts/eval_voice.py` | [`voice-understanding.md`](evaluation/voice-understanding.md) |
| The recogniser on real speech | Does the Dagbani recogniser, as we run it, hear people the way its card says? Does real speech raise false alarms? | 100 clips of 87 people from the WAXAL Dagbani test split, 32 minutes | `backend/scripts/eval_real_speech.py` | [`recogniser-real-speech.md`](evaluation/recogniser-real-speech.md) |

On real speech the recogniser's word error rate was 0.372 (95% interval 0.341 to 0.406), against 0.358 on its card. Its character error rate was 0.127, against 0.122. So the model we run is the model the card describes.

None of the 100 clips names a danger sign, so any sign found in one is a false alarm. Read the way the app reads a message, one clip raised one: the recogniser wrote "fiila", which is one letter from "fiiba", our table's word for fever. Fever is an amber sign, so it would have reached the health worker with the message and raised no emergency.

The weak step is the one after the recogniser. These clips are long descriptions, a median of 41 words with no full stops, and in 44 of the 100 the English translation repeats the same four words three times or more. The English of a long message cannot be relied on to carry a danger sign. That is why Mabia also reads her own words and always sends the recording to her health worker.

The clips are people describing pictures. They are not mothers reporting symptoms on a phone, so this does not yet tell us how well Mabia hears a mother.

We ran the real-speech test on Kaggle with `backend/scripts/kaggle_real_speech.py`, so the audio never came to a laptop. [`recogniser-real-speech.run-info.json`](evaluation/recogniser-real-speech.run-info.json) records the commit, the time and the number of clips fetched.

## 8. Personal data and consent

- The repository and the public demo hold no real patient data. Every household in the demo is invented.
- A woman's consent is recorded at enrolment, and she can decline calls. A woman who has declined is not called.
- On a real call, nothing a patient says is sent to a hosted service.
- The public demo is open to everyone, so a visitor who records a voice message there is told first that it goes to our language service and that other visitors can play it. The recording is deleted after 15 minutes. Only the words stay, and "Start again" removes those too.
- A voice message can only be written by the server. A worker's device cannot add one to a woman's record.
- Mabia does not track location automatically.
- A pilot with real households will need to follow Ghana's Data Protection Act, 2012 (Act 843), including registration with the Data Protection Commission.
