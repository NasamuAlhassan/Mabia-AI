// The languages a household can be called in, in the order they are offered.
//
// Static for the same reason as regions.js: the enrolment form has to work with
// no signal. A backend test reads this file and fails if it differs from
// backend/app/prompts.py::LANGUAGES, so adding a language on one side and
// forgetting the other cannot ship.
//
// Dagbani, Kusaal and Frafra are the Mabia languages the platform began with.
// Gonja has no translation or speech model anywhere and is a recorded human
// voice only. Twi, Ewe and Hausa are served by our own language service.
export const LANGUAGES = [
  { key: 'dagbani', label: 'Dagbani' },
  { key: 'kusaal', label: 'Kusaal' },
  { key: 'frafra', label: 'Frafra' },
  { key: 'gonja', label: 'Gonja' },
  { key: 'twi', label: 'Twi' },
  { key: 'ewe', label: 'Ewe' },
  { key: 'hausa', label: 'Hausa' },
  { key: 'english', label: 'English' },
]

// The Voice workbench manages recorded prompts. English is the source text and
// is never translated, recorded or synthesised there.
export const VOICE_LANGUAGES = LANGUAGES.filter(l => l.key !== 'english')

// What her calls will sound like, said where the language is chosen. The form
// used to promise "her calls will be in this language" for all eight, which
// is not yet true of two of them, and a worker who is told it is will not go
// and check.
const OURS = 'Her calls are spoken in this language by our own language service.'
export const CALLS_SOUND = {
  dagbani: OURS,
  kusaal: OURS,
  twi: OURS,
  ewe: OURS,
  hausa: OURS,
  frafra: 'Frafra is spoken from recorded clips, or by the Khaya service where it is switched on. Where there is neither, her calls are read in English.',
  gonja: 'There is no speech model for Gonja yet. Her calls use recorded clips where they exist, and English where they do not.',
  english: 'Her calls are read in English.',
}
