# Third-party notices

Vegapunk itself is released under the [MIT License](LICENSE). The image that `docker compose up --build` (or `scripts/setup.sh`) builds from this repository also bundles the software below, each under its own license. Versions are the ones pinned in `frontend/package-lock.json` and `backend/uv.lock` for this release.

Development tools (pytest, ruff, Vitest, Prettier, oxlint, Vite and the rest) are used to build and test Vegapunk but are not in the image, and are not listed here.

## Where the full license texts are

- **Python packages** ship their license files inside the image, in each package's metadata folder: `/app/.venv/lib/python3.12/site-packages/<package>-<version>.dist-info/licenses/` (psutil: the `dist-info` folder itself). In a checkout, run `uv sync` in `backend/` and look in `backend/.venv/` the same way.
- **The web interface's packages** (fonts, icons, React) are compiled into the files under `/app/static` in the image, which keep no license headers. Their license files are in each package, under `frontend/node_modules/<package>/` after `npm ci`, and on [npm](https://www.npmjs.com/).
- **The base image**, `python:3.12-slim`, is Debian with Python. Python is under the [PSF License](https://docs.python.org/3/license.html); the Debian packages' licenses are in the image under `/usr/share/doc/<package>/copyright`.

## Fonts

### SIL Open Font License 1.1 (`OFL-1.1`)

| Font | Package | Version | Copyright |
|---|---|---|---|
| IBM Plex Sans | `@fontsource/ibm-plex-sans` | 5.3.0 | Copyright 2019 IBM Corp. All rights reserved. |
| IBM Plex Mono | `@fontsource/ibm-plex-mono` | 5.3.0 | Copyright 2017 IBM Corp. All rights reserved. |

The full text of the license is the `LICENSE` file in each package, and at <https://openfontlicense.org>.

## Web interface

### ISC License

Lucide icons, `lucide-react` 0.460.0:

```text
ISC License

Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part of Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2022.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
```

### MIT License

| Package | Version | Copyright |
|---|---|---|
| `react` | 19.3.1 | Copyright (c) Meta Platforms, Inc. and affiliates. |
| `react-dom` | 19.3.1 | Copyright (c) Meta Platforms, Inc. and affiliates. |
| `scheduler` | 0.28.0 | Copyright (c) Meta Platforms, Inc. and affiliates. |
| `react-router` | 8.5.3 | Copyright (c) React Training LLC 2015-2019; Copyright (c) Remix Software Inc. 2020-2021; Copyright (c) Shopify Inc. 2022-2023 |
| `@remix-run/route-pattern` | 0.22.1 | Copyright (c) 2025 Shopify Inc. |
| `cookie-es` | 3.1.1 | Copyright (c) Pooya Parsa |

The MIT License's text, which each of these packages ships with its own copyright line:

```text
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Server (Python)

The agent library, [logpose](https://github.com/xdadwal/logpose) 0.2.0, is installed from its GitHub tag and is under the MIT License (Copyright (c) 2026 Akshay Dadwal). The other packages come from PyPI.

### MIT License

`aiosqlite` 0.22.1, `annotated-doc` 0.0.7, `annotated-types` 0.8.0, `anyio` 4.16.0, `argon2-cffi` 25.1.0, `argon2-cffi-bindings` 26.2.0, `attrs` 26.1.0, `charset-normalizer` 3.5.3, `fastapi` 0.165.0, `h11` 0.16.0, `httptools` 0.9.0, `jsonschema` 4.26.0, `jsonschema-specifications` 2025.9.1, `logpose` 0.2.0, `mcp` 2.3.0, `mcp-types` 2.3.0, `pydantic` 2.14.4, `pydantic-core` 2.50.5, `pyjwt` 2.15.1, `pyyaml` 6.0.4, `referencing` 0.37.0, `rpds-py` 2026.9.1, `truststore` 0.10.5, `typing-inspection` 0.4.5, `urllib3` 2.8.0, `watchfiles` 1.3.0.

### MIT No Attribution (`MIT-0`)

`cffi` 2.1.1.

### BSD 3-Clause License

`click` 8.5.1, `httpcore` 1.0.9, `httpcore2` 2.18.1, `httpx` 0.29.0, `httpx2` 2.18.1, `idna` 3.20, `psutil` 7.2.2, `pycparser` 3.12, `python-dotenv` 1.2.4, `sse-starlette` 3.7.1, `starlette` 1.10.0, `uvicorn` 0.54.0, `websockets` 17.4.

### Apache License 2.0

`docker` 7.2.0, `opentelemetry-api` 1.45.2, `python-multipart` 0.0.34, `requests` 2.34.2 (with a `NOTICE` file in its `licenses/` folder).

### Apache License 2.0 or BSD 3-Clause License, at your choice

`cryptography` 50.0.2.

### Apache License 2.0 and MIT License

`uvloop` 0.23.0 (both files are in its `licenses/` folder).

### Mozilla Public License 2.0 (`MPL-2.0`)

`certifi` 2026.11.20: the bundle of root certificates, used unchanged. Its source is at <https://github.com/certifi/python-certifi>.

### Python Software Foundation License 2.0 (`PSF-2.0`)

`typing-extensions` 4.16.0.

## Not bundled

The optional [socket proxy](docs/socket-proxy.md), `tecnativa/docker-socket-proxy`, is a separate image that `compose.socket-proxy.yaml` pulls only if you use it. It comes under its own license and is not part of Vegapunk's image.
