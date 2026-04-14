# Requirements Layout

`requirements.txt` installs the default Screph desktop runtime for the public/community app.

Layered files:

- `base.txt` - shared desktop/runtime dependencies.
- `windows.txt` - Windows-specific integrations.
- `cv.txt` - computer-vision and imaging stack.
- `voice_local.txt` - offline/local speech recognition.
- `voice_cloud.txt` - cloud speech backends.
- `llm.txt` - public/provider-facing LLM integrations.
- `dev.txt` - local development and test tooling.
- `compliance.txt` - public release / secret scanning tooling.
- `build.txt` - packaging and build tooling.

Private or premium-only stacks should stay outside the default public install path.
