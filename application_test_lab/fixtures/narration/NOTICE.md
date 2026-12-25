# Demonstration Voice-Over

The texts belong to the Screph training scenarios. Since 2026-10-06, Russian and English
recordings are prepared in Google Vids with the Nyla voice and stored as PCM WAV.
The provenance of each recording contains the model, voice, language, exact text,
job identifier, SHA-256 of the exported video and of the finished audio.
Regeneration does not yet mean publication of the whole set: readiness is determined
by coverage of the current catalog and by checking the files.

The Russian interface uses Russian voice-over; English and Chinese use
English. Chinese speech is not generated through this route.
Early recordings were created through OpenAI Speech (gpt-4o-mini-tts, Marin)
and the local developer tool Vosk TTS. For finished English and Chinese
texts the studio offers OpenAI Speech (gpt-4o-mini-tts, Marin) with a warning
about the paid API. There is no automatic translation. The source of each clip is recorded
in the manifest. This is generated speech, not a recording of a person. Finished audio files
are downloaded from the configured publication source if they are not in the local cache;
at startup no speech synthesis or paid API is called. The control panel shows this message
once next to the voice-over switch; it is not repeated in every line.

`<locale>/manifest.json` links each exact text to a file, SHA-256, source,
model, voice and generation parameters. Vosk creates WAV; the engine and model
are not part of the application or installer.
The application includes a compact `narration_manifest.json` with exact texts,
sizes and SHA-256 of clips, and `narration_delivery.json` with the pinned hash
of this index and an explicitly set HTTPS publication directory. The English delivery
uses separate `narration_manifest.en-US.json` and
`narration_delivery.en-US.json`; the author's EN/ZH sidecars keep the correspondence
between source speech and translations.
The video recording keeps the
time positions of fragments and includes them in an AAC track.

Sources (checked 2026-09-23):
[Speech API](https://developers.openai.com/api/docs/guides/text-to-speech),
[OpenAI terms for the API](https://openai.com/policies/services-agreement/).

The tools that prepare the recordings are not part of the open source copy.
An old clip is replaced only after the new one has been checked; a backup copy is kept
in the job directory. Recordings with changed content get the name
`<text key>.<audio SHA-256>.wav`.

[Vosk TTS](https://github.com/alphacep/vosk-tts) 0.3.61 and the
[Russian model 0.9 multi](https://alphacephei.com/vosk/models/vosk-model-tts-ru-0.9-multi.zip)
declare Apache-2.0; the README of the nested ruBert also states Apache-2.0.
Checked 2026-09-24 against the installed wheel and the model archive contents.
