# Third-Party Code Notices

The built terminal display in `terminal_assets/` includes:

- `@xterm/xterm` 6.0.0, MIT — `terminal_assets/LICENSE.xterm.txt`;
- `@xterm/addon-fit` 0.11.0, MIT — `terminal_assets/LICENSE.addon-fit.txt`.

The build copies these two texts from the npm packages. The sources in
`terminal_frontend/` do not contain the code of the packages.

The file `terminal_frontend/src/resize_controller.js` adapts the resizing algorithm of
Microsoft Visual Studio Code, commit
`90da900128e93064765cc94c989059265443b389`, MIT. License text:
`LICENSE.vscode.txt` beside this file.
