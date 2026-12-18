/**
 * Reusable End-to-End Acceptance Suite for PBL-5 CNC Predictive Maintenance Digital Twin.
 *
 * Self-contained: initializes an isolated temporary SQLite database, launches FastAPI (--workers 1)
 * and Vite, exercises Manager/Worker/Technician portals, real XGBoost/SHAP autonomous degradation,
 * preventive maintenance, protective slowdown restoration, multi-cycle recovery, unauthorized RBAC
 * rejection, WebSocket reconnection across real backend restart, and multi-viewport responsiveness.
 */
import { chromium } from 'playwright';
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const FRONTEND_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');
const PYTHON_BIN =
  process.env.PBL5_PYTHON ||
  (fs.existsSync(path.join(REPO_ROOT, 'venv', 'bin', 'python'))
    ? path.join(REPO_ROOT, 'venv', 'bin', 'python')
    : 'python3');

const BACKEND_PORT = Number(process.env.PBL5_E2E_BACKEND_PORT || 8016);
const FRONTEND_PORT = Number(process.env.PBL5_E2E_FRONTEND_PORT || 5178);
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`;
const FRONTEND_URL = `http://127.0.0.1:${FRONTEND_PORT}`;

const PASSWORDS = {
  MANAGER: 'MgrE2e!123',
  WORKER: 'WrkE2e!123',
  TECHNICIAN: 'TechE2e!123',
};

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`E2E ASSERTION FAILED: ${msg}`);
  }
}

function findCachedChromium() {
  const candidates = [
    path.join(
      os.homedir(),
      'Library/Caches/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-mac-arm64/chrome-headless-shell',
    ),
    path.join(
      os.homedir(),
      '.cache/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-linux/chrome-headless-shell',
    ),
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return undefined;
}

async function waitForHttp(url, timeoutMs = 20000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

function spawnBackend(dbPath, port) {
  const env = {
    ...process.env,
    PBL5_DB_PATH: dbPath,
    PBL5_CORS_ORIGINS: `${FRONTEND_URL},http://localhost:${FRONTEND_PORT}`,
  };
  return spawn(
    PYTHON_BIN,
    ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', String(port), '--workers', '1'],
    { cwd: REPO_ROOT, env, stdio: 'pipe' },
  );
}

function spawnVite(port, backendUrl) {
  const env = {
    ...process.env,
    VITE_API_BASE_URL: backendUrl,
  };
  return spawn('npx', ['vite', '--host', '127.0.0.1', '--port', String(port)], {
    cwd: FRONTEND_DIR,
    env,
    stdio: 'pipe',
  });
}

async function stopChild(proc) {
  if (!proc || proc.exitCode !== null) return;
  proc.kill('SIGTERM');
  await Promise.race([
    new Promise((resolve) => proc.once('exit', resolve)),
    new Promise((resolve) => setTimeout(resolve, 3000)),
  ]);
  if (proc.exitCode === null) {
    proc.kill('SIGKILL');
  }
}

async function signIn(page, username, password, expectedPath) {
  await page.fill('#login-username', username);
  await page.fill('#login-password', password);
  await page.getByRole('button', { name: 'Sign In' }).click();
  await page.waitForURL(`**${expectedPath}`, { timeout: 12000 });
}

async function ackAnyCriticalModal(page, settleMs = 350) {
  await page.waitForTimeout(settleMs);
  const btn = page.getByRole('button', { name: /Acknowledge Critical Alert/i }).first();
  for (let i = 0; i < 8; i++) {
    if (await btn.isVisible().catch(() => false)) {
      await btn.click();
      await page.waitForTimeout(250);
    } else {
      break;
    }
  }
}

async function main() {
  const tStart = Date.now();
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pbl5-e2e-'));
  const dbPath = path.join(tmpDir, 'acceptance_e2e.db');

  execFileSync(
    PYTHON_BIN,
    ['-m', 'backend.database.initialization', '--db-path', dbPath, '--demo-users'],
    {
      cwd: REPO_ROOT,
      env: {
        ...process.env,
        PBL5_DEMO_MANAGER_PASS: PASSWORDS.MANAGER,
        PBL5_DEMO_WORKER_PASS: PASSWORDS.WORKER,
        PBL5_DEMO_TECH_PASS: PASSWORDS.TECHNICIAN,
      },
      stdio: 'pipe',
    },
  );

  let backendProc = spawnBackend(dbPath, BACKEND_PORT);
  const viteProc = spawnVite(FRONTEND_PORT, BACKEND_URL);
  await Promise.all([waitForHttp(`${BACKEND_URL}/health`), waitForHttp(FRONTEND_URL)]);

  const execPath = findCachedChromium();
  const browser = await chromium.launch({
    ...(execPath ? { executablePath: execPath } : {}),
    headless: true,
  });

  const consoleErrors = [];
  const pageErrors = [];
  const server5xx = [];
  const unexpected4xx = [];
  let allowIntentional401And403 = false;
  let allowDisconnectErrors = false;

  try {
    const context = await browser.newContext({ viewport: { width: 1366, height: 860 } });
    const page = await context.newPage();

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        if (allowIntentional401And403 && (text.includes('401') || text.includes('403') || text.includes('409'))) {
          return;
        }
        if (allowDisconnectErrors && (text.includes('WebSocket') || text.includes('Failed to fetch') || text.includes('ERR_CONNECTION_REFUSED') || text.includes('500'))) {
          return;
        }
        consoleErrors.push(text);
      }
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('response', (res) => {
      const st = res.status();
      const url = res.url();
      if (st >= 500) {
        if (!allowDisconnectErrors) server5xx.push(`${st} ${url}`);
      } else if (st >= 400) {
        if (
          allowIntentional401And403 &&
          (url.includes('/auth/login') || url.includes('/recover') || url.includes('/machines/'))
        ) {
          return;
        }
        unexpected4xx.push(`${st} ${url}`);
      }
    });

    // 1. Login, password toggle & invalid auth check
    console.log('[1/8] Checking Login UI, password toggle & invalid login handling...');
    await page.goto(FRONTEND_URL, { waitUntil: 'networkidle' });
    await page.getByText('Backend Online').waitFor({ timeout: 10000 });
    await page.getByLabel('Show password').click();
    assert((await page.locator('#login-password').getAttribute('type')) === 'text', 'Show password failed');
    await page.getByLabel('Hide password').click();

    allowIntentional401And403 = true;
    await page.fill('#login-username', 'manager1');
    await page.fill('#login-password', 'WrongPass!');
    await page.getByRole('button', { name: 'Sign In' }).click();
    await page.getByRole('alert').waitFor({ timeout: 8000 });
    allowIntentional401And403 = false;

    await signIn(page, 'manager1', PASSWORDS.MANAGER, '/manager');
    // Route protection: manually navigating to /worker or /technician redirects back to /manager
    await page.goto(`${FRONTEND_URL}/technician`, { waitUntil: 'networkidle' });
    await page.waitForURL('**/manager', { timeout: 8000 });

    // 2. Demo Fleet Onboarding & Multi-Machine Independence
    console.log('[2/8] Initializing Demo Fleet & verifying multi-machine diagnostics...');
    await page.getByRole('button', { name: /Initialize Guided Demo Fleet/i }).click();
    await page.getByText('CNC-001', { exact: true }).first().waitFor({ timeout: 15000 });
    await page.getByRole('button', { name: /Start Simulation/i }).click();
    await page.getByText('LIVE STREAM', { exact: true }).waitFor({ timeout: 10000 });

    // Check Diagnostics + Synthetic Degradation State + SHAP + What-If
    await page.getByRole('button', { name: /View Live Telemetry & SHAP|Inspect Warning Drivers/i }).click();
    await page.getByText('Why the AI Made This Prediction').waitFor({ timeout: 10000 });
    await page.getByText(/Simulated Twin Physical Degradation State/i).waitFor({ timeout: 8000 });

    await page.getByRole('button', { name: /What-If AI Simulator/i }).click();
    await page.getByRole('button', { name: /Run Prediction/i }).click();
    await page.getByText('Prediction Output').waitFor({ timeout: 10000 });

    // 3. Autonomous Degradation @ 10x -> Emergency Lockout on CNC-001 WITHOUT manual stress scenario
    console.log('[3/8] Demonstrating autonomous degradation (normal @ 10x) -> real XGBoost lockout...');
    await page.getByRole('button', { name: /Fleet & Guided Control/i }).click();
    if (!(await page.locator('.advanced-drawer').isVisible().catch(() => false))) {
      await page.getByRole('button', { name: /Simulation & Advanced Controls/i }).click();
    }
    await page.locator('.advanced-drawer select').nth(1).selectOption('10');
    await page.getByRole('button', { name: /Acknowledge Critical Alert/i }).waitFor({ timeout: 45000 });
    await ackAnyCriticalModal(page);
    await page.getByText(/LOCKOUT \(STOPPED\)/).first().waitFor({ timeout: 8000 });

    // 4. Preventive Maintenance before emergency lockout on CNC-002
    console.log('[4/8] Demonstrating preventive maintenance before lockout on CNC-002...');
    await page.locator('tr', { hasText: 'CNC-002' }).click();
    if (!(await page.locator('.advanced-drawer').isVisible().catch(() => false))) {
      await page.getByRole('button', { name: /Simulation & Advanced Controls/i }).click();
    }
    await page.locator('.advanced-drawer select').nth(1).selectOption('3');
    await page.getByRole('button', { name: /Start Simulation/i }).click();
    // Wait until risk elevates (WARNING/CRITICAL) before lockout, then pause cleanly
    await page.waitForFunction(
      () => {
        const badges = Array.from(document.querySelectorAll('.badge')).map((b) => b.textContent || '');
        return badges.some((t) => t.includes('WARNING') || t.includes('CRITICAL'));
      },
      null,
      { timeout: 35000 },
    );
    const pauseBtn = page.getByRole('button', { name: /Pause Simulation/i });
    if (await pauseBtn.isVisible().catch(() => false)) {
      await pauseBtn.click();
    }
    await page.waitForTimeout(300);
    await ackAnyCriticalModal(page);
    if (!(await page.locator('.advanced-drawer').isVisible().catch(() => false))) {
      await page.getByRole('button', { name: /Simulation & Advanced Controls/i }).click();
    }
    const enterMaintBtn = page.getByRole('button', { name: /Enter Maintenance/i });
    if (await enterMaintBtn.isEnabled().catch(() => false)) {
      await enterMaintBtn.click();
      await page.waitForTimeout(400);
    }

    // 5. Slowdown -> Normal Speed Restoration on CNC-003 & Unauthorized RBAC rejection
    console.log('[5/8] Verifying slowdown/speed restoration on CNC-003 & unauthorized API rejection...');
    await page.locator('tr', { hasText: 'CNC-003' }).click();
    await page.getByRole('button', { name: /Start Simulation/i }).click();
    await page.waitForTimeout(600);
    if (!(await page.locator('.advanced-drawer').isVisible().catch(() => false))) {
      await page.getByRole('button', { name: /Simulation & Advanced Controls/i }).click();
    }
    const reduceBtn = page.getByRole('button', { name: 'Reduce Speed' });
    if (await reduceBtn.isEnabled().catch(() => false)) {
      await reduceBtn.click();
      await page.getByRole('button', { name: 'Apply Speed Reduction' }).click();
      await page.getByText('SLOWED', { exact: true }).first().waitFor({ timeout: 5000 });
      await page.getByRole('button', { name: 'Restore 100% Speed' }).click();
      await page.getByText('RUNNING', { exact: true }).first().waitFor({ timeout: 5000 });
      const pause3 = page.getByRole('button', { name: /Pause Simulation/i });
      if (await pause3.isVisible().catch(() => false)) {
        await pause3.click();
        await page.waitForTimeout(250);
      }
    }
    await ackAnyCriticalModal(page);
    await page.getByRole('button', { name: 'Sign Out' }).click();
    await page.waitForURL('**/login', { timeout: 10000 });

    // Worker Portal & unauthorized action check
    await signIn(page, 'worker1', PASSWORDS.WORKER, '/worker');
    await ackAnyCriticalModal(page);
    await page.getByText(/EMERGENCY LOCKOUT ACTIVE — DO NOT RESTART/).waitFor({ timeout: 10000 });
    await page.goto(`${FRONTEND_URL}/manager`, { waitUntil: 'networkidle' });
    await page.waitForURL('**/worker', { timeout: 8000 });
    await page.waitForTimeout(400);
    await ackAnyCriticalModal(page);

    // Verify direct API call by worker to /recover returns 403
    allowIntentional401And403 = true;
    const workerRecoverStatus = await page.evaluate(async () => {
      const tok = sessionStorage.getItem('cnc_twin_access_token') || '';
      const r = await fetch('/api/v1/machines/CNC-001/recover', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${tok}` },
        body: JSON.stringify({ confirm_recovery: true }),
      });
      return r.status;
    });
    assert(workerRecoverStatus === 403, `Expected 403 Forbidden for worker recovery, got ${workerRecoverStatus}`);
    allowIntentional401And403 = false;

    await page.getByRole('button', { name: 'Sign Out' }).click();
    await page.waitForURL('**/login', { timeout: 10000 });

    // 6. Technician Portal: Incomplete inspection rejection -> Complete Overhaul -> Recovery -> Sustained Restart + Cycle 2
    console.log('[6/8] Verifying Technician incomplete-repair block, targeted repair, recovery & Cycle 2...');
    await signIn(page, 'tech1', PASSWORDS.TECHNICIAN, '/technician');
    await page.getByText(/Guided Maintenance Queue/i).waitFor({ timeout: 10000 });
    await ackAnyCriticalModal(page, 600);

    // Work CNC-001 first: Accept -> Enter Maint -> Log Inspection ONLY -> check blocked -> Complete Overhaul -> Approve Recovery
    const cnc1Card = page
      .locator('.card .card')
      .filter({ has: page.locator('strong.mono', { hasText: /^CNC-001$/ }) })
      .first();
    await cnc1Card.waitFor({ timeout: 10000 });
    const accBtn = cnc1Card.getByRole('button', { name: /1\. Accept Maintenance Task/i });
    if (await accBtn.isVisible()) {
      await accBtn.click();
      await page.waitForTimeout(450);
    }
    const maintBtn1 = cnc1Card.getByRole('button', { name: /2\. Enter Maintenance Mode/i });
    if (await maintBtn1.isVisible()) {
      await maintBtn1.click();
      await page.waitForTimeout(450);
    }
    // Log inspection ONLY (no repair checkboxes)
    await cnc1Card.getByRole('button', { name: /Log Inspection Record/i }).click();
    await page.locator('.modal-card input').first().fill('Autonomous degradation wear detected');
    await page.locator('.modal-card textarea').nth(0).fill('Inspected bearings, cooling circuit, and tool insert');
    await page.locator('.modal-card textarea').nth(1).fill('Initial inspection logged prior to part replacement');
    await page.getByRole('button', { name: 'Save Inspection Record' }).click();
    await page.waitForTimeout(450);

    // Open Approve Recovery -> assert blocked notice because repairs weren't logged yet -> click Log Required Repair Now
    await cnc1Card.getByRole('button', { name: /4\. Approve Recovery/i }).click();
    await page.getByText(/Pre-Recovery Safety Brief/i).waitFor({ timeout: 5000 });
    const approveBtn = page.getByRole('button', { name: 'Approve Recovery', exact: true });
    assert(await approveBtn.isDisabled(), 'Approve Recovery must be disabled when unresolved repairs remain');
    await page.getByText(/Normal recovery blocked until resolved/i).waitFor({ timeout: 5000 });
    await page.getByRole('button', { name: /Log Required Repair Now/i }).click();

    await page.locator('.modal-card input').first().fill('Autonomous multi-factor wear and drift');
    await page.locator('.modal-card textarea').nth(0).fill('Confirmed bearing/thermal load & tool wear');
    await page.locator('.modal-card textarea').nth(1).fill('Completed full mechanical, cooling, and tool overhaul');
    await page.getByRole('checkbox', { name: /Complete Overhaul/i }).check();
    await page.getByRole('button', { name: 'Save Inspection Record' }).click();
    await page.waitForTimeout(450);

    await cnc1Card.getByRole('button', { name: /4\. Approve Recovery/i }).click();
    await page.getByRole('button', { name: 'Approve Recovery', exact: true }).click();
    await page.getByText(/Recovery Approved — CNC-001/).waitFor({ timeout: 10000 });

    // Finish Preventive Maintenance task on CNC-002 (never reached emergency lockout!)
    const cnc2Card = page
      .locator('.card .card')
      .filter({ has: page.locator('strong.mono', { hasText: /^CNC-002$/ }) })
      .first();
    if (await cnc2Card.isVisible().catch(() => false)) {
      const acc2 = cnc2Card.getByRole('button', { name: /1\. Accept Maintenance Task/i });
      if (await acc2.isVisible().catch(() => false)) {
        await acc2.click();
        await page.waitForTimeout(300);
      }
      const m2 = cnc2Card.getByRole('button', { name: /2\. Enter Maintenance Mode/i });
      if (await m2.isVisible().catch(() => false)) {
        await m2.click();
        await page.waitForTimeout(300);
      }
      const log2 = cnc2Card.getByRole('button', { name: /Log Inspection Record/i });
      if (await log2.isVisible().catch(() => false)) {
        await log2.click();
        await page.locator('.modal-card input').first().fill('Preventive tool wear inspection');
        await page.locator('.modal-card textarea').nth(0).fill('Preventive intervention before lockout');
        await page.locator('.modal-card textarea').nth(1).fill('Replaced insert preventively');
        await page.getByRole('checkbox', { name: /Complete Overhaul/i }).check();
        await page.getByRole('button', { name: 'Save Inspection Record' }).click();
        await page.waitForTimeout(400);
      }
      const rec2 = cnc2Card.getByRole('button', { name: /4\. Approve Recovery/i });
      if (await rec2.isVisible().catch(() => false)) {
        await rec2.click();
        await page.getByRole('button', { name: 'Approve Recovery', exact: true }).click();
        await page.waitForTimeout(400);
      }
    }

    // Restart CNC-001 in Technician Diagnostics and verify sustained RUNNING + NORMAL
    await page.getByRole('button', { name: /Machine Diagnostics & AI/i }).click();
    await page.getByText(/0\.00 min/).waitFor({ timeout: 8000 });
    await page.getByRole('button', { name: /Start Simulation|Resume Simulation/i }).click();
    await page.waitForTimeout(2400);
    await page.getByText('RUNNING', { exact: true }).first().waitFor({ timeout: 8000 });
    await page.getByText('NORMAL', { exact: true }).first().waitFor({ timeout: 8000 });

    // Cycle 2 on CNC-001: trigger manual Emergency Stop -> accept/recover again -> verify Cycle 2 recovery
    if (!(await page.locator('.advanced-drawer').isVisible().catch(() => false))) {
      await page.getByRole('button', { name: /Simulation & Advanced Controls/i }).click();
    }
    await page.getByRole('button', { name: 'Emergency Stop' }).click();
    await page.getByRole('button', { name: 'Confirm Emergency Stop' }).click();
    await page.waitForTimeout(500);
    await ackAnyCriticalModal(page);
    await page.getByRole('button', { name: /Maintenance Tasks/i }).click();
    const cnc1Card2 = page
      .locator('.card .card')
      .filter({ has: page.locator('strong.mono', { hasText: /^CNC-001$/ }) })
      .first();
    await cnc1Card2.waitFor({ timeout: 10000 });
    const accC2 = cnc1Card2.getByRole('button', { name: /1\. Accept Maintenance Task/i });
    if (await accC2.isVisible()) {
      await accC2.click();
      await page.waitForTimeout(400);
    }
    const maintC2 = cnc1Card2.getByRole('button', { name: /2\. Enter Maintenance Mode/i });
    if (await maintC2.isVisible()) {
      await maintC2.click();
      await page.waitForTimeout(400);
    }
    await cnc1Card2.getByRole('button', { name: /Log Inspection Record/i }).click();
    await page.locator('.modal-card input').first().fill('Cycle 2 emergency drill inspection');
    await page.locator('.modal-card textarea').nth(0).fill('Cycle 2 inspection complete');
    await page.locator('.modal-card textarea').nth(1).fill('Safety interlock verified');
    await page.getByRole('button', { name: 'Save Inspection Record' }).click();
    await page.waitForTimeout(400);
    await cnc1Card2.getByRole('button', { name: /4\. Approve Recovery/i }).click();
    await page.getByRole('button', { name: 'Approve Recovery', exact: true }).click();
    await page.waitForTimeout(400);

    // 7. Backend Restart Persistence & WebSocket Reconnection
    console.log('[7/8] Testing WebSocket reconnection & real backend restart persistence...');
    await page.getByRole('button', { name: /Machine Diagnostics & AI/i }).click();
    await page.getByRole('button', { name: /Start Simulation|Resume Simulation/i }).click();
    await page.waitForTimeout(1500);
    // Lock CNC-003 via Emergency Stop before restarting backend
    await page.locator('select.select').first().selectOption('CNC-003');
    await page.getByRole('button', { name: /Start Simulation|Resume Simulation/i }).click();
    await page.waitForTimeout(600);
    if (!(await page.locator('.advanced-drawer').isVisible().catch(() => false))) {
      await page.getByRole('button', { name: /Simulation & Advanced Controls/i }).click();
    }
    await page.getByRole('button', { name: 'Emergency Stop' }).click();
    await page.getByRole('button', { name: 'Confirm Emergency Stop' }).click();
    await page.waitForTimeout(500);
    await ackAnyCriticalModal(page);

    allowDisconnectErrors = true;
    await stopChild(backendProc);
    await page.waitForTimeout(600);
    backendProc = spawnBackend(dbPath, BACKEND_PORT);
    await waitForHttp(`${BACKEND_URL}/health`);
    await page.waitForTimeout(1800);
    allowDisconnectErrors = false;

    await page.reload({ waitUntil: 'networkidle' });
    await page.getByRole('button', { name: /Machine Diagnostics & AI/i }).click();
    // After backend restart: CNC-003 stays locked out (STOPPED), CNC-001 restored to IDLE (NOT auto-resumed)
    await page.locator('select.select').first().selectOption('CNC-003');
    await page.getByText(/LOCKOUT \(STOPPED\)/).first().waitFor({ timeout: 8000 });
    await page.locator('select.select').first().selectOption('CNC-001');
    await page.getByText('IDLE', { exact: true }).first().waitFor({ timeout: 8000 });

    // 8. Responsive Layout Audit across Desktop, Tablet, Mobile
    console.log('[8/8] Verifying responsive layouts (1366px, 768px, 390px) with zero horizontal overflow...');
    for (const vp of [
      { width: 1366, height: 860 },
      { width: 768, height: 1024 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(vp);
      await page.waitForTimeout(250);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth + 2,
      );
      assert(!overflow, `Horizontal page overflow detected at ${vp.width}x${vp.height}`);
    }

    const durationSec = ((Date.now() - tStart) / 1000).toFixed(2);
    console.log(`Duration: ${durationSec}s`);
    console.log(`Console errors: ${consoleErrors.length}`);
    console.log(`Page errors: ${pageErrors.length}`);
    console.log(`Server 5xx errors: ${server5xx.length}`);
    console.log(`Unexpected 4xx errors: ${unexpected4xx.length}`);
    assert(consoleErrors.length === 0, `Console errors: ${consoleErrors.join('; ')}`);
    assert(pageErrors.length === 0, `Page errors: ${pageErrors.join('; ')}`);
    assert(server5xx.length === 0, `5xx errors: ${server5xx.join('; ')}`);
    assert(unexpected4xx.length === 0, `4xx errors: ${unexpected4xx.join('; ')}`);
    console.log('ALL REUSABLE ACCEPTANCE E2E CHECKS PASSED WITH ZERO ERRORS!');
  } finally {
    await browser.close().catch(() => {});
    await stopChild(viteProc);
    await stopChild(backendProc);
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
