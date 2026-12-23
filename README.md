# demo-backend

A small, standalone FastAPI app standing in for "a client's backend" in
this experiment. It does **not** touch, depend on, or resemble
`client-edelweiss-backend` — this round of the PoC was deliberately built
as two brand-new, unrelated repos (this one and `canvas-logic-poc`) so
nothing about the real product or its pipeline is at risk. See
`../ip_lock_rnd_docs/` for the full background, and
`../edelweiss-gate-patch/PATCH.md` for what the real integration looks
like once this round has proven the mechanism.

## What it does

- `POST /demo/compliance-score` runs the real, locked
  `ComplianceHealthComputer` — loaded purely from an encrypted release
  file this app never contains the plaintext of — against fixed demo
  inputs, and returns the computed score.
- `GET /health` says whether the locked slice is currently loaded.
- On startup, it tries to activate/renew a licence against
  `canvas-logic-poc`'s licence service (`gateway/logic_loader.py`). If
  that fails for any reason — no licence service configured, no licence
  issued yet, licence expired — it starts anyway, with the locked
  endpoint simply returning 503 (`gateway/logic_gate.py`).

## Running it locally

```
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest tests/ -v
uvicorn app:app --reload
curl http://127.0.0.1:8000/health
```

Without `MEMINTEL_LICENCE_SERVICE_URL` set, it starts with the slice
unloaded — `/health` says `"intelligence_slice_loaded": false` and
`/demo/compliance-score` returns 503. See `../DEPLOY-GUIDE.md` for wiring
it to a real licence service and a real release file.

## Why `common/` and `gateway/` look identical to canvas-logic-poc's own files

They are — copied on purpose. Two independent repos, each buildable and
testable on its own, cost one small duplication (about 10 files, all
generic, none specific to either app) instead of a shared-package
dependency neither repo's pipeline needs yet at this scale. If this grows
past one demo app, that tradeoff is worth revisiting.
