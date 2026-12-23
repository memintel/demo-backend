"""
app.py — a small, standalone FastAPI app that plays the role of "a
client's backend" for this experiment. It is not, and does not touch,
client-edelweiss-backend — this experiment was deliberately kept in two
brand-new, unrelated repos (this one and canvas-logic-poc) so nothing
about the real product's code or its pipeline is at risk. Once this round
proves the mechanism end to end in AWS, `../edelweiss-gate-patch/PATCH.md`
is what the real wiring into client-edelweiss-backend looks like.

Endpoints:
  GET  /health                    — always answers; says whether the
                                     locked slice is currently loaded.
  POST /demo/compliance-score     — runs the REAL, locked
                                     ComplianceHealthComputer (loaded from
                                     the encrypted release, not from any
                                     plaintext file on this machine)
                                     against fixed demo inputs, and
                                     returns the computed score. Returns
                                     503 if the slice is not loaded — no
                                     licence, licence not yet renewed, or
                                     no release file was shipped with this
                                     deploy.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

import fixtures
from gateway import logic_gate, logic_loader

log = structlog.get_logger(__name__)

_COMPLIANCE_MODULE = "api.modules.catalog.functions.ontology.computers.compliance_health_computer"


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    fixtures.install()
    try:
        await logic_loader.startup()
    except Exception as exc:
        log.warning("intelligence_slice_not_loaded", error=str(exc))
    yield


app = FastAPI(title="canvas-logic-poc demo backend", lifespan=_lifespan)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "intelligence_slice_loaded": logic_gate.is_licensed(_COMPLIANCE_MODULE),
    }


class _FakeConnection:
    """Canned rows standing in for a real database — this demo app has no
    database of its own on purpose. See canvas-logic-poc's own
    tests/test_roundtrip.py, which this is copied from, for why these
    particular numbers were chosen (they exercise all 4 of this
    computer's weighted components)."""

    async def fetchrow(self, sql: str, *params):
        if "gst_computation_results" in sql:
            return {"filed": 9, "total": 10}
        if "tds_computation_results" in sql:
            return {"deducted": 100000.0, "deposited": 95000.0}
        if "canonical_payments" in sql:
            return {"compliant": 18, "total": 20}
        if "gl_account_balances" in sql:
            return {"dues": 40000.0, "revenue": 2000000.0}
        raise AssertionError(f"unexpected SQL in demo fixture: {sql[:60]}")


class _FakeAcquire:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *exc):
        return False


class _FakePool:
    def acquire(self):
        return _FakeAcquire(_FakeConnection())


@app.post("/demo/compliance-score")
async def demo_compliance_score(account_id: str = "demo-account", period: str = "2026-12"):
    try:
        mod = logic_gate.safe_import(_COMPLIANCE_MODULE)
    except logic_gate.LogicLocked:
        raise logic_gate.locked_http_exception(_COMPLIANCE_MODULE)

    result = await mod.ComplianceHealthComputer(_FakePool()).compute(account_id=account_id, period=period)
    return {
        "account_id": account_id,
        "period": period,
        "score": result.score,
        "grade": result.score_grade,
        "components": result.components,
    }


_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>canvas-logic-poc — demo backend</title>
<style>
  body { font-family: -apple-system, Segoe UI, Arial, sans-serif; max-width: 720px; margin: 40px auto; padding: 0 16px; color: #1a1a1a; }
  h1 { font-size: 20px; }
  .card { border: 1px solid #ddd; border-radius: 8px; padding: 16px; margin: 16px 0; }
  .badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 13px; font-weight: 600; }
  .badge.on { background: #dcfce7; color: #166534; }
  .badge.off { background: #fee2e2; color: #991b1b; }
  button { background: #1a1a1a; color: #fff; border: none; border-radius: 6px; padding: 8px 14px; cursor: pointer; font-size: 14px; }
  button:hover { background: #333; }
  pre { background: #f6f6f6; padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 13px; }
  .muted { color: #666; font-size: 13px; }
</style>
</head>
<body>
  <h1>canvas-logic-poc — demo backend</h1>
  <p class="muted">A standalone app proving the locked-logic + licence mechanism works end to end. See its README for what this does and does not prove.</p>

  <div class="card">
    <strong>Intelligence slice:</strong>
    <span id="status-badge" class="badge">checking…</span>
    <p class="muted" id="status-detail"></p>
    <button onclick="refreshHealth()">Refresh</button>
  </div>

  <div class="card">
    <strong>Run the real, locked ComplianceHealthComputer</strong>
    <p class="muted">Calls <code>POST /demo/compliance-score</code> against fixed demo inputs. Loaded purely from the encrypted release — this server never holds the plaintext source.</p>
    <button onclick="runScore()">Compute score</button>
    <pre id="score-output">—</pre>
  </div>

<script>
async function refreshHealth() {
  const badge = document.getElementById('status-badge');
  const detail = document.getElementById('status-detail');
  badge.textContent = 'checking…';
  badge.className = 'badge';
  try {
    const r = await fetch('/health');
    const body = await r.json();
    const loaded = body.intelligence_slice_loaded;
    badge.textContent = loaded ? 'loaded' : 'not loaded';
    badge.className = 'badge ' + (loaded ? 'on' : 'off');
    detail.textContent = loaded
      ? 'A licence is active and the locked modules are in memory.'
      : 'No licence yet, licence expired, or no release file shipped with this deploy.';
  } catch (e) {
    badge.textContent = 'unreachable';
    badge.className = 'badge off';
    detail.textContent = String(e);
  }
}

async function runScore() {
  const out = document.getElementById('score-output');
  out.textContent = 'running…';
  try {
    const r = await fetch('/demo/compliance-score?account_id=acct-1&period=2026-12', { method: 'POST' });
    const body = await r.json();
    out.textContent = JSON.stringify(body, null, 2);
  } catch (e) {
    out.textContent = String(e);
  }
  refreshHealth();
}

refreshHealth();
</script>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    return _DASHBOARD_HTML
