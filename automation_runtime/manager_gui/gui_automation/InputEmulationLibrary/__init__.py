"""Screph-side companions of the input emulation library ``screph_input``.

The library itself (unified keyboard/mouse API, device backends, settings
store, preflight, safety presentation, mouse tracks) lives in ``screph_input``
at the repository root and is imported without the rest of Screph. This
package keeps what needs Qt or Screph's settings registry: the settings tab
(``gui``), the Input Lab (``test_window``, ``windows_native.lab``), the
``settings_core`` mirror of the library's specs (``settings_schema``) and the
agent settings service (``agent_settings``).
"""
