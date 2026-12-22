"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const projectRoot = path.resolve(__dirname, "..");
const appSource = fs.readFileSync(
  path.join(projectRoot, "src/cameraq/static/app.js"),
  "utf8",
);
const uiNames = [...new Set([
  ...[...appSource.matchAll(/\bui\.([A-Za-z_][\w$]*)/g)].map((match) => match[1]),
  ...[...appSource.matchAll(/\buiElements\.([A-Za-z_][\w$]*)/g)].map((match) => match[1]),
])];

function makeElement() {
  return {
    textContent: "",
    className: "",
    hidden: false,
    disabled: false,
    checked: false,
    value: "1",
    clientWidth: 640,
    clientHeight: 360,
    scrollHeight: 0,
    scrollTop: 0,
    style: {},
    dataset: {},
    classList: {
      add() {},
      remove() {},
      toggle() {},
    },
    addEventListener() {},
    append() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    removeAttribute() {},
    replaceChildren() {},
    setAttribute() {},
  };
}

function exerciseTimelapseStates(jobs, omittedUiNames = []) {
  const consoleErrors = [];
  const context = vm.createContext({
    performance,
    __jobs: jobs,
    __makeElement: makeElement,
    __omittedUiNames: omittedUiNames,
    __uiNames: uiNames,
    clearTimeout() {},
    console: {
      error(...values) {
        consoleErrors.push(values.map(String).join(" "));
      },
    },
    document: {
      addEventListener() {},
      getElementById() { return null; },
      querySelectorAll() { return []; },
    },
    fetch() {
      throw new Error("fetch is not used by the UI state regression test");
    },
    requestAnimationFrame() {},
    setInterval() {},
    setTimeout() { return 1; },
    window: {
      addEventListener() {},
    },
  });
  vm.runInContext(
    `${appSource}
for (const name of __uiNames) {
  if (!__omittedUiNames.includes(name)) ui[name] = __makeElement(name);
}
state.camera = { available: true, preview_active: false };
for (const job of __jobs) updateTimelapse(job);
globalThis.__toast = uiElements.notification?.textContent || "";
`,
    context,
    { filename: "app.js" },
  );
  return { consoleErrors, toast: context.__toast };
}

function job(state, overrides = {}) {
  return {
    state,
    captured_frames: 3,
    estimated_frames: 10,
    elapsed_seconds: 12,
    remaining_seconds: 48,
    progress_percent: 30,
    requested_duration_seconds: 60,
    actual_duration_seconds: null,
    local_timezone: "America/New_York",
    scheduled_start_at: new Date(Date.now() + 60_000).toISOString(),
    ...overrides,
  };
}

test("Idle does not touch capture-detail elements from a newer template", () => {
  const result = exerciseTimelapseStates(
    [job("not_started")],
    [
      "jobActualDuration",
      "jobActualStart",
      "jobCompletedAt",
      "jobCompletionReason",
      "jobEstimatedFrames",
      "jobRequestedDuration",
      "jobSkippedSlots",
      "jobStopAt",
    ],
  );

  assert.deepEqual(result.consoleErrors, []);
  assert.equal(result.toast, "");
});

test("all mission presentation states update without JavaScript exceptions", () => {
  const result = exerciseTimelapseStates([
    job("not_started"),
    job("scheduled"),
    job("running"),
    job("recovering_camera"),
    job("stopping"),
    job("generating_preview"),
    job("completed", { actual_duration_seconds: 55 }),
    job("cancelled", { actual_duration_seconds: 20 }),
    job("failed", { failure_message: "Camera fault" }),
  ]);

  assert.deepEqual(result.consoleErrors, []);
  assert.equal(result.toast, "");
});

test("missing DOM diagnostics name the function, variable, element, and stack", () => {
  const result = exerciseTimelapseStates(
    [job("scheduled")],
    ["jobEstimatedFrames"],
  );
  const diagnostics = result.consoleErrors.join("\n");

  assert.match(diagnostics, /UI update error in updateCaptureDetails\(\)/);
  assert.match(diagnostics, /Offending variable: ui\.jobEstimatedFrames/);
  assert.match(diagnostics, /expected DOM element #job-estimated-frames/);
  assert.match(diagnostics, /updateCaptureDetails/);
  assert.equal(
    result.toast,
    "UI update error in updateCaptureDetails(). See browser console for details.",
  );
  assert.doesNotMatch(result.toast, /\bat\b|Error:|app\.js:/);
});

test("draft shutter and lens cannot launch or change a saved Adaptive mission", () => {
  const context = vm.createContext({
    assert, makeElement, uiNames,
    document: { addEventListener() {}, createElement: makeElement },
  });
  vm.runInContext(`${appSource}
    for (const name of uiNames) ui[name] = makeElement();
    state.camera = {available: true};
    populateConfig({
      image: {jpeg_quality: 100, width: 4056, height: 3040, format: 'jpeg'},
      timelapse: {exposure_mode: 'adaptive', lens_mm: 6, nighttime_target_seconds: 15,
        interval_seconds: 45, duration_hours: 10, duration_minutes: 0}
    });
    assert.equal(ui.timelapseToggle.disabled, false);
    ui.focalLength.value = "25";
    editSettings();
    assert.equal(ui.exposureTimeSeconds.value, 15);
    ui.intervalSeconds.value = "30";
    editSettings();
    assert.equal(validateCaptureSettings(), false);
    ui.allowSkips.checked = true;
    assert.equal(validateCaptureSettings(), true);
    assert.equal(validateTimelapseStart(), false);
    assert.equal(ui.timelapseToggle.disabled, true);
    assert.equal(state.config.timelapse.lens_mm, 6);
    populateConfig(state.config);
    assert.equal(ui.intervalSeconds.value, 45);
    assert.equal(validateTimelapseStart(), true);
  `, context);
});

test("mission cards only offer 4K downloads for existing verified files", () => {
  function element() {
    const node = makeElement();
    node.append = (...children) => { node.lastElementChild = children.at(-1); };
    return node;
  }
  const context = vm.createContext({
    document: { getElementById: element, createElement: element, addEventListener() {} },
    setInterval() {},
  });
  vm.runInContext(fs.readFileSync(path.join(projectRoot, "src/cameraq/static/library.js"), "utf8"), context);
  const item = {
    mission_id: "test", media_type: "mission", status: "completed", captured_at: "2026-01-01",
    filename: "preview_1080p.mp4", frame_count: 30, video: { height: 1080 },
    deletion_hold: null, total_bytes: 1024,
  };
  context.render([item]);
  const card = vm.runInContext('missionCards.get("test")', context);
  assert.equal(card.storageValue.textContent, "1.0 KB");
  assert.equal(card.remove.disabled, false);
  assert.equal(card.product.lastElementChild, undefined);
  assert.equal(card.download.hidden, false);
  context.updateProducts({ ...item, uhd_state: "processing", uhd_frames: 12 }, card);
  assert.equal(card.product.lastElementChild, undefined);
  context.updateProducts({
    ...item, total_bytes: 2048,
    uhd: { width: 3840, height: 2160, frames: 30, bytes: 1024, codec: "h264", fps: 30 },
  }, card);
  assert.equal(card.product.lastElementChild.textContent, "Download 4K");
  assert.equal(card.product.lastElementChild.href, "/api/library/missions/test/4k/download");
  assert.equal(card.storageValue.textContent, "2.0 KB");
  assert.equal(card.remove.disabled, false);
});

function pollingPage(fetch) {
  const page = vm.createContext({
    fetch, AbortController, performance, setTimeout, clearTimeout,
    console: { warn() {}, error() {} }, document: { addEventListener() {} },
    names: uiNames, makeElement,
  });
  vm.runInContext(`${appSource}
    for (const name of names) ui[name] = makeElement();
    globalThis.badge = ui.connectionBadge;
    globalThis.preview = ui.previewImage;
    globalThis.view = state;
  `, page);
  return page;
}

const reply = data => ({ ok: true, json: async () => ({ ok: true, data }) });

test("Only status drives reachability, with a warning before two misses", async () => {
  let online = true;
  const page = pollingPage(async path => {
    if (!online || path !== "/api/status") throw Error("offline");
    return reply({ version: "test" });
  });
  await page.pollFast();
  await Promise.all([page.pollLogs(), page.pollSlow()]);
  assert.match(page.badge.innerHTML, /Connected/);
  page.recordStatus(true, 1900);
  assert.match(page.badge.innerHTML, /Degraded/);
  online = false;
  await page.pollFast();
  assert.match(page.badge.innerHTML, /Degraded/);
  page.view.previewUrlActive = true;
  await page.pollFast();
  assert.match(page.badge.innerHTML, /Disconnected/);
  assert.equal(page.view.previewUrlActive, false);
  online = true;
  await page.pollFast();
  assert.match(page.badge.innerHTML, /Connected/);
});

test("Single bounded status read, no polling overlap, no timeout on capture commands", async () => {
  let release;
  const calls = [];
  const page = pollingPage((path, init) => {
    calls.push([path, init.signal]);
    return new Promise(resolve => { release = () => resolve(reply({ version: "test" })); });
  });
  const first = page.pollFast();
  await page.pollFast();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "/api/status");
  assert.ok(calls[0][1] instanceof AbortSignal);
  release();
  await first;
  const command = page.api("/api/camera/capture", { method: "POST" });
  assert.equal(calls[1][1], undefined);
  release();
  await command;
});

test("Preview command result attaches stream without a second round trip", async () => {
  const page = pollingPage(async () => assert.fail("unexpected follow-up request"));
  const response = await page.action("preview", async () => ({ preview_active: true }));
  page.updatePreview(response);
  assert.match(page.preview.src, /^\/api\/camera\/preview\/stream/);
  page.detachStream();
  page.document.hidden = true;
  page.updatePreview(response);
  assert.equal(page.view.previewUrlActive, false);
});

test("Unchanged log cursor avoids retransmission and rendering", async () => {
  const calls = [];
  const page = pollingPage(async path => {
    calls.push(path);
    return reply(calls.length === 1 ? [{id: "abc"}] : {reset: false, entries: []});
  });
  vm.runInContext("globalThis.renderCount = 0; updateLogs = () => renderCount++", page);
  await page.pollLogs();
  await page.pollLogs();
  assert.deepEqual(calls, ["/api/logs?limit=200", "/api/logs?limit=200&after=abc"]);
  assert.equal(page.renderCount, 1);
});

test("Control returns to Idle after the preview and retains the completed result", () => {
  const page = pollingPage(async () => assert.fail("unexpected request"));
  page.view.timelapse = job("completed", {preview_video_state: "completed"});
  page.updateMission({mission_id: "test"});
  assert.match(vm.runInContext("ui.missionBadge.innerHTML", page), /Idle/);
  assert.equal(page.view.timelapse.state, "completed");
  assert.equal(vm.runInContext("ui.missionActive.textContent", page), "Last mission: test");
  page.view.timelapse.preview_video_state = "failed";
  page.updateMission({mission_id: "test"});
  assert.match(vm.runInContext("ui.missionBadge.className", page), /warning/);
});

test("scheduled reconnect uses Pi labels and remaining seconds independently of browser time", () => {
  const page = pollingPage(async () => { throw Error("no requests expected"); });
  page.assert = assert;
  page.job = job("scheduled", {
    scheduled_start_at: "2026-12-23T00:05:00-05:00",
    start_label: "Tomorrow · 00:05:00 EST",
    finish_label: "Tomorrow · 01:05:00 EST",
    starts_in_seconds: 90,
  });
  let ms = 100;
  page.performance = {now: () => ms};
  vm.runInContext(`
    updateTimelapse(job);
    assert.equal(ui.jobStartsIn.textContent, "00:01:30");
    assert.equal(ui.jobScheduledStart.textContent, job.start_label);
    assert.equal(ui.jobStopAt.textContent, job.finish_label);
    assert.equal(ui.timelapseStop.hidden, false);
    assert.equal(ui.timelapseStop.textContent, "Cancel Scheduled Mission");
  `, page);
  ms += 3000;
  vm.runInContext(`
    updateScheduledCountdown();
    assert.equal(ui.jobStartsIn.textContent, "00:01:27");
  `, page);
});
