# Cadence

A Home Assistant add-on that gives a building a daily storyline: chapters through the day
(Coffee Bar, Breakfast, Daytime, Daytime Meal, Default Evening, Late Night Crowd, Nightlight),
each with variants chosen by light level (lux + sun), motion, sleep and occupancy. Chapters activate
Lutron RA2 phantom scenes, native Home Assistant scenes, lamp scenes (levels for ordinary Home
Assistant lights such as Wi-Fi bulbs, with the same slow fades) and music (Bose CSP zones,
SpotifyPlus, Sonos), track keypad LEDs to see fades finish and to notice hands-on changes, and publish it all to
Home Assistant for dashboard cards on phones and wall tablets.

Built for [Barnabas Landing](https://barnabaslanding.com)'s station building; configurable for
any Home Assistant install.

## Install

Add this repository to the Home Assistant add-on store:

```
https://github.com/bwilky/cadence
```

then install **Cadence**, start it with **Dry run** on, and open it from the sidebar.
Full documentation lives in [`cadence/DOCS.md`](cadence/DOCS.md).
How the add-on works inside (the engine, what is stored, how it talks to Home Assistant, and what to
check before changing something) is in [`ARCHITECTURE.md`](ARCHITECTURE.md).
The scenarios that went wrong, or would have, and the rule that stops each one, are in
[`EDGE_CASES.md`](EDGE_CASES.md); read the sections for what you are changing before you build.

The dashboard cards for phones and wall tablets live in their own repository,
[`cadence-card`](https://github.com/BWilky/cadence-card).

## Repository layout

```
repository.yaml          add-on repository manifest
ARCHITECTURE.md          how the add-on works inside; read before changing it
EDGE_CASES.md            scenarios that went wrong and the rule that stops each; read before building
cadence/                 the add-on
  config.yaml            add-on manifest (ingress, options, schema)
  Dockerfile             node build of the UI + python runtime
  backend/               FastAPI service, engine, tests
  frontend/              Vite + React web UI
.github/workflows/       tests + multi-arch image build to GHCR
```

## Development

Backend (Python 3.11+):

```bash
cd cadence/backend
pip install -e ".[dev]"
ruff check . && pytest
HA_URL=http://homeassistant.local:8123 HA_TOKEN=<long-lived token> CADENCE_DEV_NO_AUTH=1 \
  CADENCE_PORT=8199 CADENCE_DATA_DIR=./.data CADENCE_STATIC_DIR=../frontend/dist python -m cadence
```

Frontend (Node 22):

```bash
cd cadence/frontend
npm ci
npm run dev        # http://localhost:5173, proxies /api to the backend on :8199
npm run build      # emits dist/, which the backend serves
```

## Releasing

Bump `version` in `cadence/config.yaml` and `cadence/backend/pyproject.toml`, add a
`CHANGELOG.md` entry, push to `main`. Home Assistant offers the update once the version in
`config.yaml` changes, and builds the add-on on its own machine from the `Dockerfile`: the `image:`
line in `config.yaml` is commented out. The workflow also builds `ghcr.io/bwilky/cadence-{aarch64,amd64}`
tagged with that version, when its tests pass; nothing pulls those yet.
