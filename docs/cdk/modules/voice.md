# Voice sessions and dictation

Owners: `voice_control.session`, `voice_control.screph_integration`.
Contract: [voice.json](voice.json).

`voice_control.session` is a library: with it you can compose your own voice session. It is
separate from the dictation built into Screph and gives a plugin no access to the
microphone, settings or dictation field of the running application.

Create one `VoiceSessionService` at the composition root of your process and pass it to the
consumers. A `VoiceSessionRequest` fixes the settings of one session before it starts:
provider, mode (`batch` or `live`), language, device, PCM format, provider options and
limits. The module does not search for model caches or another Python, and it does not
replace a provider that is not ready.

Three levels have different effects:

- The DTOs and static capability descriptions can be read without opening the microphone.
  `VoiceCapabilityDescriptor` states what a provider supports. `VoiceCapabilityReadiness`
  carries a readiness result that the composition root supplies.
- `start_session(request)` opens the microphone and starts the provider.
- Inserting the recognized text into a document needs a separate host contract for the
  target and the commit.

Every event carries `event.metadata` with the session ID and a sequence number. Callbacks may
run outside the GUI thread. In Qt, deliver events through a queued bridge, compare the
`session_id` with the expected one and unbind the previous session.

You can pass your own capture and provider factories to the service constructor. This
extends only your service and does not install a provider into the running Screph. Do not
create a second service in a widget or tab next to the application owner.

Recognized text and voice commands grant no authority over the UI, input or project. Access
to context, the insertion target and permission to send audio to a cloud are set separately.

## Operations and limitations

`public_python` is an existing library API; `owner_spi` is internal integration without promised external access. A `library_only` entry in the API inventory does not give access to the current application owner.

### voice.session_library

Status: `public_python`. Scope: `one_service_composition`. Thread/lifecycle: `worker_executor_with_thread_safe_handles`.

One process-level composition root creates the service and passes it to its consumers. Importing `voice_control.session` starts no microphone, provider SDK or model and does not import Qt.

Access: `from voice_control.session import VoiceSessionService, VoiceSessionRequest, VoiceSessionMode, AudioFormat`

Contract: `VoiceSessionService(*, capture_factory, provider_factories, executor=None, clock=..., session_id_factory=None, diagnostic_sink=None, batch_spool_directory=None, batch_memory_limit_bytes=8388608); start_session(request) -> VoiceSessionHandle`.

Effects: `construct_session_owner`, `capture_microphone_after_explicit_start`, `recognize_local_or_cloud_audio`.

- Only `start_session` uses the microphone and the provider. Creating the service or inspecting static capabilities does not start a session.
- The request fixes `consumer_request_id`, `provider_id`, `mode`, `language`, `device_id`, `audio_format`, `provider_options` and the limits before the start.
- The session core does not read the host settings. `provider_options` are frozen, so a later settings change does not affect the active request.
- `provider_options` may contain API keys. Do not write the request or `handle.request` to a log.
- `start_session` returns a handle without waiting for the microphone. If the service is closed, the microphone is busy, or the provider or mode is unsupported, the session ends with the `failed` terminal and a `VoiceFailure` code. There is no fallback to another provider.
- Exceeding `max_audio_bytes` or `max_transcript_chars` also ends the session with `failed`.
- One service holds one microphone lease. Separate services do not see each other's leases.
- A standalone process closes its own service; a plugin widget does not create a second service next to the host-owned runtime.

### voice.session_handle

Status: `public_python`. Scope: `one_exact_voice_session`. Thread/lifecycle: `callbacks_may_run_on_worker_or_subscribing_thread`.

The handle provides `state`, `terminal`, `is_paused` and `events`. `subscribe` returns a subscription whose `cancel()` can be called repeatedly. The metadata of every event contains `session_id`, `consumer_request_id`, `sequence`, `provider_id` and `mode`.

Access: `VoiceSessionHandle` returned by `VoiceSessionService.start_session`

Contract: `handle.subscribe(callback, *, replay=True); pause_input(); resume_input(); finish_input(); cancel(); wait_terminal(timeout=None)`.

Effects: `subscribe_events`, `pause_or_resume_capture`, `finish_or_cancel_session`, `wait_for_terminal`.

- Always match events by `session_id`; queued delivery alone does not protect against events of an old session.
- Replay keeps up to the last 512 events. It omits `AudioLevel`, so the `sequence` values in a replay can have gaps. Replay is not a way to recover a session after a restart.
- Pause is available after `SessionReady`, while the session is listening. It keeps the transcript and provider state and does not release the microphone lease.
- Once finish or cancel has begun, pause and resume return `False`. Rely on the returned bool, not on the button press.
- A session has at most one terminal: `completed`, `completed_empty`, `cancelled` or `failed`. No events are published after it.
- Set a finite timeout for `wait_terminal`. It returns `None` if the terminal has not arrived in time; this does not prove that the resources are released.

### voice.transcript_and_audio_dto

Status: `public_python`. Scope: `portable_session_events`. Thread/lifecycle: `caller`.

PCM audio and the incremental transcript have typed contracts. The full text `snapshot.text` consists of `stable_prefix` and a replaceable `unstable_suffix`.

Access: `from voice_control.session import AudioFormat, AudioFrame, TranscriptSnapshot, VoiceEventMetadata, SessionTerminal, VoiceFailure`

Contract: `AudioFormat; AudioFrame; TranscriptSnapshot; VoiceEventMetadata; SessionTerminal; VoiceFailure`.

Effects: `validate_audio_and_transcript_metadata`.

- `AudioFormat` accepts only `pcm_s16le` with `sample_width_bytes=2`; the sample rate and the number of channels are positive. The `AudioFrame` payload contains whole sample frames.
- The transcript `revision` only grows. `segment_id` links the partial and final versions of one segment. `delta_text` holds the text of the current update and does not replace the full snapshot.
- The result of a completed session is in `SessionTerminal.final_text`.
- `SessionTerminal.audio_seconds` is the local duration of the accepted PCM, not the provider's billing calculation.
- `DiagnosticNotice` contains no transcript, `provider_options` or secrets. Do not assume that a transcript is safe to log or send. `VoiceFailure.message` can include the text of a provider error.

### voice.provider_factory_injection

Status: `public_python`. Scope: `caller_owned_service_composition`. Thread/lifecycle: `provider_callbacks_and_cooperative_capture_workers`.

The service accepts explicit capture and provider factories. The protocols in `voice_control.session.ports`, together with `ProviderCallbacks` and `ProviderFinalResult`, describe how your adapter connects to the session lifecycle.

Access: `voice_control.session.ports`; factories passed explicitly to `VoiceSessionService`

Contract: `AudioCaptureFactory.create(...); VoiceProviderFactory.create(request); VoiceProviderSession.start/submit_audio/finish_input/cancel/close`.

Effects: `inject_capture_factory`, `inject_provider_factory`, `own_adapter_resources`.

- This is constructor injection into your own service, not external installation of a provider into the open Screph.
- A provider factory declares `provider_id` and `capability_descriptors`. Duplicate IDs are forbidden. The service calls `supports_mode` and never substitutes another implementation.
- In `live` mode the service passes each frame to `submit_audio`. In `batch` mode it collects the audio itself and passes it to `finish_input` as `captured_audio`: a seekable binary stream, or `None` if there was no audio.
- Capture and provider callbacks can arrive from worker threads. Adapters must stop cooperatively and release their resources in `close()`.
- The service calls `cancel()` only after a running `start` or `finish_input` returns. To interrupt these calls sooner, add the optional method `request_cancel()` to the provider session. The service calls it immediately, possibly from another thread.
- The package `voice_control.session.adapters` contains adapters for `vosk`, `yandex`, `google` and `openai`. The contract does not list their classes in `python_exports`. The presence of an adapter does not prove that the microphone, network or packaged runtime works.
- The composition root provides the runtime and model folders and the credentials. Do not search for caches or another Python as a fallback.
- Sending audio to a cloud requires the user's choice and privacy authorization. The service does not ask for them: obtain them before `start_session`. A static capability does not permit upload.

### voice.qt_delivery_and_cleanup

Status: `public_python`. Scope: `caller_owned_qt_consumer`. Thread/lifecycle: `queued_qt_receiver_thread`.

The Qt bridge turns callbacks into queued delivery. `close` cancels the current session, then closes the factories passed to the service and the executor that the service created. An executor that you passed keeps running.

Access: `from voice_control.ui.session_event_bridge import VoiceSessionEventBridge`; `VoiceSessionService.close`

Contract: `VoiceSessionEventBridge(receiver, callback); bind(handle); unbind(); service.close(timeout=5.0)`.

Effects: `queue_voice_events`, `unbind_stale_deliveries`, `close_owned_resources`.

- Create the bridge in the receiver's thread. Call `unbind()` when the session is replaced or the receiver is destroyed. Events already in the Qt queue can still arrive: ignore those of an old session and those that come after host shutdown.
- The host insertion target is immutable. Before a transcript is committed, the target and the project revision must be checked again.
- The `timeout` of `close` limits only the wait for the terminal. If the session is still active or its resources did not close, `close` raises an exception. The service then accepts no new sessions, but `close` can be called again.
- A terminal event does not prove a successful cleanup. Check `active_session_id`, `microphone_owner_session_id` and the errors.
- Do not call `close` from a session callback: it waits for the service's worker threads.
- Do not pass Qt widgets to the session core and do not update the UI directly from a provider callback.

### voice.active_application_runtime

Status: `owner_spi`. Scope: `running_screph_voice_composition`. Thread/lifecycle: `host_settings_and_target_coordinator`.

`ScrephVoiceSessionRuntime` connects the session service to the Screph settings and readiness checks. The window that starts dictation chooses the insertion target. The application that created the runtime closes it on shutdown. The experimental ChatGPT adapter uses its own voice lease of the shared Codex host.

Access: there is no external `host.service('voice')` or public locator of the active service.

Effects: `resolve_voice_settings_and_readiness`, `select_insertion_target`, `commit_transcript_to_host`, `manage_experimental_host_adapter`.

- Do not import private recognizers, widgets or the runtime singleton as an extension API.
- Provider authorization and account selection belong to the host and the LLM owner; the voice adapter does not change subscriptions or the account.
- Active dictation must not be redirected to another field or project without a new target contract.
- Adding your own factory to a standalone service does not register it in the settings, readiness checks or catalog of Screph.

## External contracts not yet delivered

### voice.host_voice_port

Required: a scoped external voice service port with target, readiness and privacy checks, an immutable request, event delivery and receipts for the terminal and cleanup.

Acceptance: an external consumer uses one host-owned service without private imports or a second microphone owner; a stale context or target blocks the transcript commit.

### voice.external_provider_registration

Required: versioned provider registration in the host that covers capabilities, settings, credentials, runtime and model readiness, and lifecycle.

Acceptance: a third-party package adds a provider through the finite catalog without changing the core; an unavailable choice remains explicit, secrets do not get into JSON and upload is not turned on implicitly.

These contracts are not implemented. An external package must not bypass the gaps through the private runtime, a widget or a controller.
