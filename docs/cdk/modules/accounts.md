# Accounts and remote authority

Owners: `auth_core`, `auth`, `llm.core.chatgpt`.
Contract: [accounts.json](accounts.json).

## Separate account scopes

The Screph account and provider/native accounts are independent. A shared host or model
setting does not merge them. A credential in secure storage, a local readiness snapshot,
a right on the server and permission to send a request are four different facts: one does
not prove another.

`ModernAuthManager` owns the Screph account. Use only the instance that its owner passes
to you, and call it from the GUI thread.

- `is_logged_in()` reports whether a token is available locally. If secure storage cannot
  be read, it raises `SecretBackendError`.
- `get_user_info()` returns `username`, `email` and `remaining_minutes` from the settings.
  The current login flows do not save these fields, so they can be empty or outdated.
  Take the current profile from the `account_updated` payload.

The signals `account_updated`, `auth_error`, `auth_success`, `device_flow_started` and
`oauth_callback_terminal` publish changes inside the application. The `auth_success`
payload contains the access token and, if issued, the refresh token: do not log, store or
forward it. Neither the local state nor a signal proves that server-side scopes are valid
or permits a request on behalf of the user.

## Login lifecycle

The library methods `open_login_page`, `handle_secure_oauth_callback_async`,
`login_with_device_flow`, `refresh_account`, `logout`, `stop` serve the existing auth
flows. Each call needs the instance passed by the owner and a separate instruction for the
action. Do not create a second manager to reach the global account: it would read the same
stored credentials and start its own refresh timer.

- Device flow: `login_with_device_flow` requests a code and opens the confirmation page.
  The Screph account page signs in this way.
- Browser flow: `open_login_page` opens the authorization page, and
  `handle_secure_oauth_callback_async` processes the `screph://oauth/callback` redirect.
  The interface does not currently call `open_login_page`.
- `refresh_account` requests the profile in the background; the result arrives in
  `account_updated`. A timer in the manager also calls it every 30 seconds until `stop()`.

The browser flow saves a one-time `state` and a PKCE verifier in secure storage; they are
valid for 10 minutes. The callback must match the redirect address and the saved `state`.
In the device flow the server decides when the code expires. Both flows record the HTTPS
origin that issued the token. Scopes are sent with the login request; the manager does not
compare them with the scopes that the server granted.

Credentials stay in secure storage. The existing Python token/key getters are not exported
as CDK agent tools. Plaintext settings, diagnostics and query strings must not receive
secrets. A refused origin/scope must not be replaced by a guest session or another provider.

Login may open a browser, make a network request and write to secure storage.
Logout is a separate change: it deletes the locally saved tokens. `stop()` stops the
manager's timers and discards the results of background requests that are still running;
a request already sent may continue until its timeout. Hiding the UI is not proof of
cleanup.

## Provider/native account

`ChatGPTAccountService` manages the separate ChatGPT/Codex account. Its `snapshot`
property returns the last known state without a network request. The explicit methods are
`refresh`, `start_login`, `cancel_login`, `logout` and `close`. They can block, so call
them from a worker thread.

The account, service and history are bound to the permitted native home and a scoped host
lease. If the user selected their main Codex profile as that home, `logout` applies to
that profile. A consumer releases only its own lease. It does not stop a shared runtime
that it does not own and does not copy account data into a new home.
Updating the account state does not change model assignments.

## External API gap

There is no general external auth-provider/plugin account SPI. The public Python exports
here have the `library_only` audience; they do not allow an agent to read credentials,
change an account or start a login.

A future revocable host port must issue minimal account/capability metadata and explicit
owner actions. Acceptance: raw tokens are inaccessible, origin/scope are separated,
revocation acts on stale callers, a refusal does not create a fallback.
Until such a port exists, an extension uses the standard user account flow.
