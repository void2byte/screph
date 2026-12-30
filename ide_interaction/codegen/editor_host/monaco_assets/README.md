# Monaco Editor Assets

The [Monaco frontend build](../monaco_frontend/README.md#build) writes the
editor bundle here. Generated assets are ignored by Git. Run `npm ci` and
`npm run build` in `../monaco_frontend` before using the editor in a fresh checkout.

The [asset server](../asset_server.py) serves `index.html` to Qt WebEngine
and loads the frontend bundle from `assets/`.
