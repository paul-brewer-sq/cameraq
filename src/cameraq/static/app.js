"use strict";

const uiElements = {};
const ui = new Proxy(uiElements, {
  get(target, property, receiver) {
    if (typeof property === "string" && !Reflect.has(target, property)) {
      const elementId = property.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`);
      const error = new Error(`Missing DOM reference ui.${property} (expected #${elementId}).`);
      error.uiVariable = `ui.${property}`;
      error.uiElementId = elementId;
      throw error;
    }
    return Reflect.get(target, property, receiver);
  },
});
const state = {
  connected: false,
  pending: new Set(),
  camera: null,
  config: null,
  timelapse: null,
  mission: null,
  storage: null,
  system: null,
  previewUrlActive: false,
  notificationTimer: null,
  serverClockOffsetMs: 0,
  countdownRefreshRequested: false,
  previewOverlayObserver: null,
};

const MISSION_PRESENTATION = {
  not_started: { label: "Idle", tone: "neutral" },
  active: { label: "Ready", tone: "info" },
  scheduled: { label: "Scheduled", tone: "warning" },
  running: { label: "Capturing", tone: "info" },
  recovering_camera: { label: "Recovering Camera", tone: "warning" },
  stopping: { label: "Stopping", tone: "info" },
  generating_preview: { label: "Generating Preview", tone: "info" },
  completed: { label: "Completed", tone: "good" },
  cancelled: { label: "Canceled", tone: "neutral" },
  failed: { label: "Failed", tone: "danger" },
};

const byId = (id) => document.getElementById(id);

function functionNameFromStack(error, fallback = "browserEvent") {
  const stack = error?.stack;
  if (!stack) return fallback;
  for (const line of String(stack).split("\n").slice(1)) {
    const match = line.match(/\bat (?:async )?([^\s(]+)/);
    if (!match) continue;
    const name = match[1].replace(/^Object\./, "");
    if (!["get", "reportUiError", "runUiUpdate", "functionNameFromStack"].includes(name)) return name;
  }
  return fallback;
}

function reportUiError(functionName, error) {
  const normalized = error instanceof Error ? error : new Error(String(error));
  const selectedFunction = functionName || functionNameFromStack(normalized);
  console.error(`[cameraQ] UI update error in ${selectedFunction}().`);
  if (normalized.uiVariable) {
    console.error(
      `[cameraQ] Offending variable: ${normalized.uiVariable}; expected DOM element #${normalized.uiElementId}.`
    );
  }
  console.error(normalized.stack || normalized);
  if (uiElements.notification) {
    notify(`UI update error in ${selectedFunction}(). See browser console for details.`, true);
  }
}

function runUiUpdate(functionName, callback) {
  try {
    return callback();
  } catch (error) {
    reportUiError(functionName, error);
    return undefined;
  }
}

function bindGlobalErrorReporting() {
  window.addEventListener("error", (event) => {
    if (!event.error) return;
    reportUiError(functionNameFromStack(event.error), event.error);
  });
  window.addEventListener("unhandledrejection", (event) => {
    const error = event.reason instanceof Error ? event.reason : new Error(String(event.reason));
    reportUiError(functionNameFromStack(error, "unhandledPromise"), error);
  });
}

async function api(path, options = {}) {
  const init = { cache: "no-store", ...options };
  if (init.body && typeof init.body !== "string") {
    init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
    init.body = JSON.stringify(init.body);
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    setConnection(false);
    throw new Error("cameraQ is unreachable");
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload?.ok) {
    setConnection(true);
    throw new Error(payload?.error?.message || `Request failed (${response.status})`);
  }
  setConnection(true);
  return payload.data;
}

function setConnection(connected) {
  state.connected = connected;
  const badge = ui.connectionBadge;
  badge.className = `status-badge ${connected ? "good" : "danger"}`;
  badge.innerHTML = `<span class="status-dot"></span>${connected ? "Connected" : "Disconnected"}`;
}

function notify(message, error = false) {
  clearTimeout(state.notificationTimer);
  ui.notification.textContent = message;
  ui.notification.className = `notification${error ? " error" : ""}`;
  ui.notification.hidden = false;
  state.notificationTimer = setTimeout(() => { ui.notification.hidden = true; }, 4500);
}

function setPending(name, pending) {
  if (pending) state.pending.add(name); else state.pending.delete(name);
  runUiUpdate("updateControls", updateControls);
}

function syncPreviewOverlayBounds() {
  const frameWidth = ui.previewFrame.clientWidth;
  const frameHeight = ui.previewFrame.clientHeight;
  const preview = state.camera?.preview_resolution;
  const contentWidth = Number(preview?.width || 16);
  const contentHeight = Number(preview?.height || 9);
  if (!frameWidth || !frameHeight || !contentWidth || !contentHeight) return;

  const frameAspect = frameWidth / frameHeight;
  const contentAspect = contentWidth / contentHeight;
  let renderedWidth;
  let renderedHeight;
  if (frameAspect > contentAspect) {
    renderedHeight = frameHeight;
    renderedWidth = renderedHeight * contentAspect;
  } else {
    renderedWidth = frameWidth;
    renderedHeight = renderedWidth / contentAspect;
  }
  ui.previewOverlays.style.left = `${(frameWidth - renderedWidth) / 2}px`;
  ui.previewOverlays.style.top = `${(frameHeight - renderedHeight) / 2}px`;
  ui.previewOverlays.style.width = `${renderedWidth}px`;
  ui.previewOverlays.style.height = `${renderedHeight}px`;
}

function setPreviewOverlay(name, enabled) {
  document.querySelectorAll("[data-preview-overlay]").forEach((overlay) => {
    if (overlay.dataset.previewOverlay === name) overlay.hidden = !enabled;
  });
  document.querySelectorAll("[data-preview-overlay-toggle]").forEach((toggle) => {
    if (toggle.dataset.previewOverlayToggle !== name) return;
    if ("checked" in toggle) toggle.checked = enabled;
    toggle.setAttribute("aria-pressed", String(enabled));
    toggle.classList.toggle("active", enabled);
  });
}

function bindPreviewOverlayControls() {
  document.querySelectorAll("[data-preview-overlay-toggle]").forEach((toggle) => {
    const name = toggle.dataset.previewOverlayToggle;
    setPreviewOverlay(name, false);
    const eventName = toggle.matches("input") ? "change" : "click";
    toggle.addEventListener(eventName, () => {
      const enabled = toggle.matches("input")
        ? toggle.checked
        : toggle.getAttribute("aria-pressed") !== "true";
      setPreviewOverlay(name, enabled);
    });
  });
  if (typeof ResizeObserver === "function") {
    state.previewOverlayObserver = new ResizeObserver(syncPreviewOverlayBounds);
    state.previewOverlayObserver.observe(ui.previewFrame);
  } else {
    window.addEventListener("resize", syncPreviewOverlayBounds);
  }
  syncPreviewOverlayBounds();
}

async function action(name, callback, successMessage) {
  if (state.pending.has(name)) return;
  setPending(name, true);
  try {
    const result = await callback();
    if (successMessage) notify(successMessage);
    await pollFast();
    return result;
  } catch (error) {
    notify(error.message, true);
    throw error;
  } finally {
    setPending(name, false);
  }
}

function titleCase(value) {
  return String(value || "unknown").replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatBytes(value) {
  if (value === null || value === undefined) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let selected = Number(value);
  let index = 0;
  while (selected >= 1024 && index < units.length - 1) { selected /= 1024; index += 1; }
  return `${selected >= 10 || index === 0 ? selected.toFixed(0) : selected.toFixed(1)} ${units[index]}`;
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const total = Math.max(0, Math.floor(seconds));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m ${remainder}s`;
  return `${remainder}s`;
}

function formatRemaining(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const total = Math.max(0, Math.ceil(seconds));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m ${String(remainder).padStart(2, "0")}s`;
  return `${remainder}s`;
}

function formatMissionDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "—";
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours) return `${hours} ${hours === 1 ? "hour" : "hours"}${minutes ? ` ${minutes} ${minutes === 1 ? "minute" : "minutes"}` : ""}`;
  if (minutes) return `${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
  return `${total} ${total === 1 ? "second" : "seconds"}`;
}

function formatVideoDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const rounded = Math.round(seconds * 10) / 10;
  return `${Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1)} seconds`;
}

function formatCountdown(seconds) {
  const total = Math.max(0, Math.ceil(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}

function formatTimestamp(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatApplianceDateTime(value, timezone) {
  if (!value) return "—";
  const fields = String(value).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})/);
  if (!fields) return value;
  const [, year, rawMonth, rawDay, rawHour, minute, second] = fields;
  const months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const hour24 = Number(rawHour);
  const hour12 = hour24 % 12 || 12;
  const period = hour24 >= 12 ? "PM" : "AM";
  return `${months[Number(rawMonth) - 1]} ${Number(rawDay)}, ${year} at ${hour12}:${minute}:${second} ${period} ${timezone || "local time"}`;
}

function completionReasonLabel(reason) {
  return {
    scheduled_duration_reached: "Scheduled duration reached",
    scheduled_window_expired: "Scheduled window expired",
    user_cancelled: "Canceled by user",
    user_stopped: "Stopped early by user",
    capture_error: "Capture error",
    service_shutdown: "Service shutdown",
  }[reason] || (reason ? titleCase(reason) : "—");
}

function miniState(element, text, tone = "neutral") {
  element.textContent = text;
  element.className = `mini-state ${tone}`;
}

function missionPresentation(value, job = state.timelapse) {
  if (value === "completed" && job?.completed_early) {
    return { label: "Completed Early", tone: job?.preview_video_state === "failed" ? "warning" : "good" };
  }
  if (value === "completed" && job?.preview_video_state === "failed") {
    return { label: "Completed", tone: "warning" };
  }
  return MISSION_PRESENTATION[value] || { label: titleCase(value), tone: "neutral" };
}

function panelTone(element, tone) {
  element.classList.remove("state-neutral", "state-info", "state-warning", "state-good", "state-danger");
  element.classList.add(`state-${tone}`);
}

function buttonLabel(button, text) {
  const label = button.querySelector("span");
  if (label) label.textContent = text; else button.textContent = text;
}

function updateHeaderHealth() {
  const power = powerSummary(state.system?.power_status);
  let text = "Healthy";
  let tone = "good";
  if (state.camera?.state === "recovering_camera") {
    text = "Recovering Camera";
    tone = "warning";
  } else if (state.camera && !state.camera.available) {
    text = "Camera Fault";
    tone = "danger";
  } else if (power.tone === "danger") {
    text = "Power Warning";
    tone = "danger";
  } else if (state.storage?.warning) {
    text = "Low Storage";
    tone = "warning";
  } else if (power.tone === "warning") {
    text = "Power History";
    tone = "warning";
  } else if (!state.storage || !state.system) {
    text = "Checking";
    tone = "neutral";
  }
  ui.powerBadge.className = `status-badge ${tone}`;
  ui.powerBadge.innerHTML = `<span class="status-dot"></span>${text}`;
}

function updateCamera(camera) {
  if (!camera) return;
  state.camera = camera;
  const available = camera.available;
  const recovering = camera.state === "recovering_camera";
  const tone = recovering ? "warning" : available ? (camera.state === "error" ? "danger" : "good") : "danger";
  const resolution = camera.configured_resolution;
  ui.previewResolution.textContent = resolution ? `${resolution.width} × ${resolution.height}` : "—";
  const cameraBadgeText = recovering
    ? "Recovering"
    : !available
    ? "Unavailable"
    : camera.state === "error"
      ? "Camera Fault"
      : "Ready";
  ui.cameraBadge.className = `status-badge ${tone}`;
  ui.cameraBadge.innerHTML = `<span class="status-dot"></span>${cameraBadgeText}`;
  const preview = camera.preview_resolution;
  if (preview) {
    ui.previewFrame.style.aspectRatio = `${preview.width} / ${preview.height}`;
    requestAnimationFrame(syncPreviewOverlayBounds);
  }
  updatePreview(camera);
  updateHeaderHealth();
  updateControls();
}

function updatePreview(camera) {
  if (camera.preview_active) {
    ui.liveIndicator.hidden = false;
    ui.previewMessage.textContent = "Preview starting";
    ui.previewDetail.textContent = "Waiting for camera frames";
    if (!state.previewUrlActive) {
      state.previewUrlActive = true;
      ui.previewImage.src = `/api/camera/preview/stream?session=${Date.now()}`;
    }
  } else {
    state.previewUrlActive = false;
    ui.previewImage.removeAttribute("src");
    ui.previewFrame.classList.remove("active");
    ui.liveIndicator.hidden = true;
    ui.previewMessage.textContent = !camera.available
      ? "Camera unavailable"
      : camera.state === "error"
        ? "Preview failed"
        : "Preview stopped";
    ui.previewDetail.textContent = camera.initialization_error || (camera.state === "idle" ? "Camera is idle" : titleCase(camera.state));
  }
}

function updateMission(mission) {
  state.mission = mission;
  ui.missionActive.textContent = mission?.mission_id
    ? `${state.timelapse?.state === "not_started" ? "Last mission" : "Mission"}: ${mission.mission_id}`
    : "No active mission";
  const missionState = state.timelapse?.state || "not_started";
  const presentation = missionPresentation(missionState, state.timelapse);
  miniState(ui.missionState, presentation.label, presentation.tone);
  ui.missionBadge.className = `status-badge ${presentation.tone}`;
  ui.missionBadge.innerHTML = `<span class="status-dot"></span>${presentation.label}`;
  panelTone(ui.missionPanel, presentation.tone);
}

function updateTimelapse(job) {
  if (!job) return;
  state.timelapse = job;
  const presentation = missionPresentation(job.state, job);
  miniState(ui.jobState, job.state === "not_started" ? "Idle" : presentation.label, presentation.tone);
  panelTone(ui.capturePanel, presentation.tone);
  panelTone(ui.missionPanel, presentation.tone);
  miniState(ui.missionState, job.state === "not_started" ? "Idle" : presentation.label, presentation.tone);
  const statusCopy = {
    not_started: ["Idle", "Nothing is running. Use the controls to start a capture."],
    scheduled: ["Timelapse Scheduled", "The appliance will begin at the selected Raspberry Pi local time."],
    running: ["Timelapse in Progress", "Capture is running normally. Progress updates automatically."],
    recovering_camera: [
      "Camera Timeout Detected",
      job.recovery_message || `Recovering camera — attempt ${job.recovery_attempt_count || 1} of 3`,
    ],
    stopping: ["Stopping Timelapse", "No additional frames will start. Any capture already in progress is finishing safely."],
    generating_preview: job.completed_early
      ? ["Finalizing Early Stop", "Saved frames are complete. cameraQ is creating the 1080p review video."]
      : ["Generating Preview", "Frame capture is complete. cameraQ is creating the 1080p review video."],
    completed: job.completed_early
      ? job.preview_video_state === "failed"
        ? ["Capture Completed Early · Preview Failed", `${job.preview_video_error || "The preview video could not be generated."} Original JPEG frames remain available.`]
        : ["Capture Completed Early", "The user-stopped capture and its 1080p preview completed successfully."]
      : job.preview_video_state === "failed"
        ? ["Capture Complete · Preview Failed", `${job.preview_video_error || "The preview video could not be generated."} Original JPEG frames remain available.`]
        : ["Capture Complete", "Frame capture and 1080p preview generation completed successfully."],
    cancelled: job.user_stopped
      ? ["Capture Stopped · No Frames", job.preview_video_error || "The mission stopped before any usable frames were captured."]
      : ["Capture Canceled", "The scheduled capture was canceled before it began."],
    failed: job.partial_preview && job.preview_video_state === "completed"
      ? ["Mission Ended After Camera Recovery Failed", "Partial preview available. Every successfully captured frame has been preserved."]
      : job.partial_preview
        ? ["Mission Ended After Camera Recovery Failed", "Valid frames were preserved. A partial 1080p preview is being prepared for the Library."]
        : ["Capture Failed", job.failure_message || job.error || "The capture stopped because of an error."],
  }[job.state] || [titleCase(job.state), "Capture status is updating."];
  ui.captureStatusTitle.textContent = statusCopy[0];
  ui.captureStatusCopy.textContent = statusCopy[1];
  const hasCaptureDetails = job.state !== "not_started";
  if (uiElements.captureStatusDetails) uiElements.captureStatusDetails.hidden = !hasCaptureDetails;
  if (hasCaptureDetails && uiElements.captureStatusDetails) {
    runUiUpdate("updateCaptureDetails", () => updateCaptureDetails(job));
  } else {
    state.countdownRefreshRequested = false;
  }
  updateControls();
}

function updateCaptureDetails(job) {
  const capturedFrames = job.captured_frames ?? job.frames_captured ?? 0;
  const estimatedFrames = job.estimated_frames ?? job.total_frames ?? 0;
  if (ui.jobAdaptiveExposure) {
    ui.jobAdaptiveExposure.hidden = !job.adaptive_exposure
      || !["running", "recovering_camera", "stopping"].includes(job.state);
    const actual = job.actual_exposure_seconds;
    ui.jobExposureValue.textContent = actual > 0
      ? `${Number(actual.toPrecision(4))} s`
      : capturedFrames > 0 ? "Unavailable" : "Metering…";
  }
  ui.jobProgress.textContent = String(capturedFrames);
  ui.jobEstimatedFrames.textContent = String(estimatedFrames);
  ui.jobElapsed.textContent = ["running", "recovering_camera", "stopping", "generating_preview", "completed", "cancelled", "failed"].includes(job.state)
    ? formatDuration(job.elapsed_seconds)
    : "—";
  const scheduledZone = job.scheduled_timezone || job.local_timezone;
  ui.jobScheduledStart.textContent = formatApplianceDateTime(job.scheduled_start_at, scheduledZone);
  ui.jobActualStart.textContent = formatApplianceDateTime(job.actual_start_at || job.started_at, job.local_timezone);
  ui.jobStopAt.textContent = formatApplianceDateTime(job.stop_at, job.local_timezone);
  ui.jobCompletedAt.textContent = formatApplianceDateTime(job.actual_completed_at, job.local_timezone);
  ui.jobRequestedDuration.textContent = formatMissionDuration(Number(job.requested_duration_seconds));
  ui.jobActualDuration.textContent = job.actual_duration_seconds === null || job.actual_duration_seconds === undefined
    ? "—"
    : formatDuration(job.actual_duration_seconds);
  ui.jobSkippedSlots.textContent = String(job.skipped_capture_slots || 0);
  ui.jobCompletionReason.textContent = completionReasonLabel(job.completion_reason);
  const offset = job.local_utc_offset ? `, UTC${job.local_utc_offset}` : "";
  ui.jobLocalClock.textContent = `${job.local_timezone || "Local time"}${offset} (Raspberry Pi)`;
  ui.jobRemaining.textContent = formatRemaining(job.remaining_seconds);
  ui.jobEta.textContent = formatTimestamp(job.estimated_completion_at);
  ui.jobLastFrame.textContent = formatTimestamp(job.last_frame_at);
  ui.jobDestination.textContent = job.destination || "—";
  const percent = Math.max(0, Math.min(100, Number(job.progress_percent || 0)));
  ui.jobProgressBar.style.width = `${percent}%`;
  const serverTime = Date.parse(job.server_time || job.local_time);
  if (Number.isFinite(serverTime)) state.serverClockOffsetMs = serverTime - Date.now();
  if (job.state !== "scheduled") state.countdownRefreshRequested = false;
  if (job.state === "scheduled") updateScheduledCountdown();
  else ui.jobStartsIn.textContent = "—";
}

function updateScheduledCountdown() {
  const job = state.timelapse;
  if (job?.state !== "scheduled") return;
  if (!job.scheduled_start_at) {
    ui.jobStartsIn.textContent = "—";
    return;
  }
  const scheduled = Date.parse(job.scheduled_start_at);
  if (!Number.isFinite(scheduled)) {
    ui.jobStartsIn.textContent = "—";
    return;
  }
  const remaining = (scheduled - (Date.now() + state.serverClockOffsetMs)) / 1000;
  if (remaining <= 0) {
    ui.jobStartsIn.textContent = "Starting…";
    if (!state.countdownRefreshRequested) {
      state.countdownRefreshRequested = true;
      pollFast();
    }
    return;
  }
  state.countdownRefreshRequested = false;
  ui.jobStartsIn.textContent = formatCountdown(remaining);
}

function updateStorage(storage) {
  if (!storage) return;
  state.storage = storage;
  const tone = !storage.supported ? "danger" : storage.warning ? "warning" : "good";
  ui.storageState.textContent = !storage.supported ? "Unavailable" : storage.warning ? "Low space" : "Healthy";
  ui.storagePath.textContent = storage.path || "—";
  ui.storageTotal.textContent = formatBytes(storage.total_bytes);
  ui.storageUsed.textContent = formatBytes(storage.used_bytes);
  ui.storageFree.textContent = formatBytes(storage.free_bytes);
  ui.storagePercent.textContent = storage.percent_used === null ? "—" : `${storage.percent_used}%`;
  ui.storageProgress.style.width = `${storage.percent_used || 0}%`;
  ui.storageProgressTrack.className = `progress-track storage-track${storage.warning ? " warning" : ""}`;
  ui.storageSummary.textContent = storage.supported
    ? `${formatBytes(storage.free_bytes)} free of ${formatBytes(storage.total_bytes)}`
    : "Unavailable";
  updateHeaderHealth();
}

function powerSummary(power) {
  if (!power?.supported) return { text: "Unavailable", tone: "neutral" };
  const current = power.undervoltage_now || power.throttled_now || power.frequency_capped_now || power.soft_temperature_limit_now;
  const historical = power.undervoltage_occurred || power.throttled_occurred || power.frequency_capped_occurred || power.soft_temperature_limit_occurred;
  if (current) return { text: "Active warning", tone: "danger" };
  if (historical) return { text: "Historical warning", tone: "warning" };
  return { text: "Clean", tone: "good" };
}

function updateSystem(system) {
  if (!system) return;
  state.system = system;
  const power = powerSummary(system.power_status);
  miniState(ui.systemState, power.text, power.tone);
  ui.systemHostname.textContent = system.hostname || "—";
  ui.systemUptime.textContent = formatDuration(system.uptime_seconds);
  ui.systemTemperature.textContent = system.cpu_temperature?.supported ? `${system.cpu_temperature.value_c.toFixed(1)} °C` : "Unavailable";
  ui.systemCpu.textContent = `${system.cpu_percent.toFixed(1)}%`;
  ui.systemMemory.textContent = `${system.memory_percent.toFixed(1)}%`;
  ui.systemDisk.textContent = system.disk_percent === null ? "—" : `${system.disk_percent.toFixed(1)}%`;
  ui.systemCamera.textContent = titleCase(system.camera_service_state);
  ui.systemPower.textContent = power.text;
  ui.footerHostname.textContent = `Hostname: ${system.hostname || "—"}`;
  ui.footerLoad.textContent = `CPU: ${system.cpu_percent.toFixed(1)}%   RAM: ${system.memory_percent.toFixed(1)}%`;
  ui.temperatureProgress.style.width = system.cpu_temperature?.supported
    ? `${Math.min(100, Math.max(0, system.cpu_temperature.value_c))}%`
    : "0%";
  ui.cpuProgress.style.width = `${Math.min(100, Math.max(0, system.cpu_percent))}%`;
  ui.powerDetail.textContent = !system.power_status?.supported
    ? "Platform power telemetry is unsupported."
    : power.tone === "danger"
      ? "Undervoltage or throttling is active now."
      : power.tone === "warning"
        ? "A previous undervoltage or throttling event was recorded."
        : "No undervoltage or throttling conditions reported.";
  updateHeaderHealth();
}

function updateLogs(entries) {
  const nearBottom = ui.logEntries.scrollHeight - ui.logEntries.scrollTop - ui.logEntries.clientHeight < 45;
  ui.logEntries.replaceChildren();
  if (!entries.length) {
    const empty = document.createElement("div");
    empty.className = "log-empty";
    empty.textContent = "No visible log entries";
    ui.logEntries.append(empty);
    return;
  }
  for (const entry of entries) {
    const row = document.createElement("div");
    row.className = `log-entry ${entry.level.toLowerCase()}`;
    for (const [className, value] of [
      ["log-time", formatTimestamp(entry.timestamp)],
      ["log-level", entry.level],
      ["log-source", entry.source],
      ["log-message", entry.message],
    ]) {
      const item = document.createElement("span");
      item.className = className;
      item.textContent = value;
      row.append(item);
    }
    ui.logEntries.append(row);
  }
  if (nearBottom) ui.logEntries.scrollTop = ui.logEntries.scrollHeight;
}

function populateConfig(config) {
  state.config = config;
  ui.jpegQualityLabel.textContent = `JPEG Q=${config.image.jpeg_quality}`;
  ui.intervalSeconds.value = config.timelapse.interval_seconds;
  const durationSeconds = Number(config.timelapse.duration_seconds || 0);
  ui.durationHours.value = config.timelapse.duration_hours ?? Math.floor(durationSeconds / 3600);
  ui.durationMinutes.value = config.timelapse.duration_minutes ?? Math.floor((durationSeconds % 3600) / 60);
  const exposure = config.timelapse.exposure_time_seconds;
  ui.exposureMode.value = exposure > 0 ? "fixed" : "auto";
  if (exposure > 0) ui.exposureTimeSeconds.value = exposure;
  updateExposureInput();
  updateExposureRecommendation();
  updateMissionEstimates();
}

function updateExposureRecommendation() {
  const focalLength = Number(ui.focalLength?.value || 6);
  // TODO: Replace this crop-factor approximation with an IMX477-specific star-trail model.
  const recommendation = 500 / (5.6 * focalLength);
  ui.exposureRecommendation.textContent = `Informational star-trail guideline: about ${recommendation.toFixed(1)} seconds maximum.`;
}

function updateExposureInput() {
  if (!ui.exposureMode) return;
  const adaptive = ui.exposureMode.value === "auto";
  ui.fixedExposureLabel.hidden = adaptive;
  ui.exposureTimeSeconds.disabled = adaptive || ui.exposureMode.disabled;
}

function timelapseValues() {
  const hours = Number(ui.durationHours.value);
  const minutes = Number(ui.durationMinutes.value);
  return {
    interval: Number(ui.intervalSeconds.value),
    adaptive: ui.exposureMode.value === "auto",
    exposure: ui.exposureMode.value === "auto" ? 0 : Number(ui.exposureTimeSeconds.value),
    hours,
    minutes,
    duration: (hours * 60 + minutes) * 60,
  };
}

function updateMissionEstimates() {
  const values = timelapseValues();
  const validDuration = Number.isInteger(values.hours) && values.hours >= 0
    && Number.isInteger(values.minutes) && values.minutes >= 0 && values.minutes <= 59
    && values.duration > 0;
  const validInterval = Number.isFinite(values.interval) && values.interval > 0;
  const validExposure = Number.isFinite(values.exposure) && values.exposure >= 0;
  const planningCycle = validInterval && validExposure
    ? Math.max(values.interval, values.exposure)
    : null;
  const frames = validDuration && planningCycle
    ? Math.max(1, Math.ceil((values.duration / planningCycle) - 1e-9))
    : null;
  const outputRate = Number(state.config?.timelapse?.output_frame_rate || 10);
  ui.estimatedFrames.textContent = frames === null ? "—" : frames.toLocaleString();
  ui.estimatedCaptureDuration.textContent = validDuration ? formatMissionDuration(values.duration) : "—";
  ui.estimatedVideoDuration.textContent = frames === null
    ? "—"
    : `${formatVideoDuration(frames / outputRate)} planning at ${outputRate} fps · ${formatVideoDuration(frames / 30)} preview at 30 fps`;
}

function captureSettingsValidationMessage(values) {
  if (ui.durationHours.value === "" || !Number.isInteger(values.hours) || values.hours < 0) {
    return "Mission Duration Hours must be a whole number zero or greater.";
  } else if (ui.durationMinutes.value === "" || !Number.isInteger(values.minutes) || values.minutes < 0 || values.minutes > 59) {
    return "Mission Duration Minutes must be a whole number between 0 and 59.";
  } else if (values.duration <= 0) {
    return "Mission Duration must be greater than zero.";
  } else if (!Number.isFinite(values.interval) || values.interval <= 0) {
    return "Capture Interval must be greater than zero.";
  } else if (!values.adaptive && (!Number.isFinite(values.exposure) || values.exposure <= 0 || values.exposure > 86400)) {
    return "Fixed exposure must be greater than zero and at most 86400 seconds.";
  } else if (Math.ceil((values.duration / Math.max(values.interval, values.exposure)) - 1e-9) > 1000000) {
    return "Mission settings would capture more than 1,000,000 frames. Increase Capture Interval or shorten Mission Duration.";
  }
  return "";
}

function showCaptureSettingsValidation(message) {
  ui.timelapseValidation.textContent = message;
  ui.timelapseValidation.hidden = !message;
  updateMissionEstimates();
  return !message;
}

function validateCaptureSettings() {
  const values = timelapseValues();
  return showCaptureSettingsValidation(captureSettingsValidationMessage(values));
}

function validateTimelapseStart({ requireSchedule = false } = {}) {
  const values = timelapseValues();
  let message = captureSettingsValidationMessage(values);
  if (!message && values.adaptive && values.interval < 1) {
    message = "Auto time-lapse requires a capture interval of at least 1 second.";
  } else if (!message && values.interval < values.exposure) {
    message = "Timelapse Capture Interval must be greater than or equal to Exposure Time.";
  } else if (!message && requireSchedule && ui.startMode.value === "scheduled" && !ui.scheduledStartAt.value) {
    message = "Choose a future local date and time for the scheduled start.";
  }
  return showCaptureSettingsValidation(message);
}

function updateControls() {
  const camera = state.camera;
  const job = state.timelapse;
  const available = Boolean(camera?.available);
  const preview = Boolean(camera?.preview_active);
  const jobScheduled = job?.state === "scheduled";
  const jobRunning = ["running", "recovering_camera", "stopping"].includes(job?.state);
  const jobActive = jobScheduled || jobRunning;
  buttonLabel(ui.previewToggle, preview ? "Stop Preview" : "Start Preview");
  ui.previewToggle.classList.toggle("stop-action", preview);
  ui.previewToggle.classList.toggle("start-action", !preview);
  ui.previewToggle.setAttribute("aria-pressed", String(preview));
  buttonLabel(ui.timelapseToggle, jobScheduled
    ? "Timelapse Scheduled"
    : jobRunning
      ? job?.state === "recovering_camera"
        ? "Recovering Camera"
        : "Timelapse in Progress"
      : "Begin Timelapse");
  ui.timelapseToggle.className = "button action-button";
  ui.timelapseToggle.classList.add(
    jobScheduled ? "state-scheduled" : jobRunning ? "state-running" : "primary"
  );
  ui.timelapseToggle.classList.toggle("status-only", jobActive);
  ui.timelapseStop.hidden = !jobActive;
  ui.timelapseStop.textContent = jobScheduled
    ? "Cancel Scheduled Mission"
    : job?.state === "stopping"
      ? "Stopping Timelapse…"
      : "Stop Timelapse";

  ui.previewToggle.disabled = state.pending.has("preview") || !available;
  ui.previewRefresh.disabled = !preview;
  ui.captureStill.disabled = state.pending.has("capture") || !available || jobActive;
  ui.timelapseToggle.disabled = jobActive || state.pending.has("timelapse") || !available;
  ui.timelapseStop.disabled = state.pending.has("timelapse") || job?.state === "stopping";
  ui.timelapseForm.querySelectorAll("input, select, button").forEach((control) => {
    control.disabled = state.pending.has("settings") || jobActive;
  });
  updateExposureInput();
}

let fastPolling = false;
async function pollFast() {
  if (fastPolling) return;
  fastPolling = true;
  try {
    const [summary, camera, timelapse] = await Promise.all([
      api("/api/status"), api("/api/camera/status"), api("/api/timelapse/status"),
    ]);
    runUiUpdate("pollFast", () => { ui.versionLabel.textContent = `v${summary.version}`; });
    runUiUpdate("updateCamera", () => updateCamera(camera));
    runUiUpdate("updateTimelapse", () => updateTimelapse(timelapse));
    runUiUpdate("updateMission", () => updateMission(summary.active_mission));
  } catch (error) {
    if (state.connected) notify(error.message, true);
  } finally {
    fastPolling = false;
  }
}

let slowPolling = false;
async function pollSlow() {
  if (slowPolling) return;
  slowPolling = true;
  try {
    const [storage, system] = await Promise.all([api("/api/storage/status"), api("/api/system/status")]);
    runUiUpdate("updateStorage", () => updateStorage(storage));
    runUiUpdate("updateSystem", () => updateSystem(system));
  } catch (error) {
    if (state.connected) notify(error.message, true);
  } finally {
    slowPolling = false;
  }
}

let logPolling = false;
async function pollLogs() {
  if (logPolling) return;
  logPolling = true;
  try {
    const entries = await api("/api/logs?limit=50");
    runUiUpdate("updateLogs", () => updateLogs(entries));
  }
  catch (error) { if (state.connected) notify(error.message, true); }
  finally { logPolling = false; }
}

function bindEvents() {
  ui.previewImage.addEventListener("load", () => {
    ui.previewFrame.classList.add("active");
    syncPreviewOverlayBounds();
  });
  ui.previewImage.addEventListener("error", () => {
    ui.previewFrame.classList.remove("active");
    if (state.camera?.preview_active) {
      ui.previewMessage.textContent = "Preview interrupted";
      ui.previewDetail.textContent = "Waiting for the camera stream";
      state.previewUrlActive = false;
    }
  });
  ui.previewToggle.addEventListener("click", () => {
    const previewActive = Boolean(state.camera?.preview_active);
    if (!previewActive) {
      ui.previewMessage.textContent = "Preview starting";
      ui.previewDetail.textContent = "Waiting for camera frames";
    }
    const operation = previewActive ? "stop" : "start";
    const message = previewActive ? "Preview stopped" : "Preview started";
    action("preview", () => api(`/api/camera/preview/${operation}`, { method: "POST" }), message)
      .then((camera) => {
        if (camera) runUiUpdate("updateCamera", () => updateCamera(camera));
      })
      .catch(() => {
        if (!previewActive) {
          ui.previewMessage.textContent = "Preview failed";
          ui.previewDetail.textContent = "See the application log for details";
        }
      });
  });
  ui.previewRefresh.addEventListener("click", () => {
    if (!state.camera?.preview_active) return;
    state.previewUrlActive = true;
    ui.previewFrame.classList.remove("active");
    ui.previewMessage.textContent = "Refreshing preview";
    ui.previewDetail.textContent = "Waiting for camera frames";
    ui.previewImage.src = `/api/camera/preview/stream?session=${Date.now()}`;
    notify("Preview stream refreshed");
  });
  ui.captureStill.addEventListener("click", () => {
    const { adaptive, exposure } = timelapseValues();
    if (!adaptive && (!Number.isFinite(exposure) || exposure <= 0 || exposure > 86400)) {
      notify("Fixed exposure must be greater than zero and at most 86400 seconds.", true);
      return;
    }
    const message = exposure > 0
      ? `Still image captured at ${exposure} second${exposure === 1 ? "" : "s"}`
      : "Still image captured with auto exposure";
    action(
      "capture",
      () => api("/api/camera/capture", {
        method: "POST",
        body: { exposure_time_seconds: exposure },
      }),
      message,
    ).catch(() => {});
  });
  ui.timelapseToggle.addEventListener("click", () => {
    if (!validateTimelapseStart({ requireSchedule: true })) return;
    const values = timelapseValues();
    const request = () => api("/api/timelapse/start", {
      method: "POST",
      body: {
        interval_seconds: values.interval,
        duration_hours: values.hours,
        duration_minutes: values.minutes,
        exposure_time_seconds: values.exposure,
        adaptive_exposure: values.adaptive,
        scheduled_start_at: ui.startMode.value === "scheduled" ? ui.scheduledStartAt.value : null,
      },
    });
    const message = ui.startMode.value === "scheduled" ? "Time-lapse scheduled" : "Time-lapse started";
    action("timelapse", request, message)
      .then((job) => {
        if (job) runUiUpdate("updateTimelapse", () => updateTimelapse(job));
      })
      .catch(() => {});
  });
  ui.timelapseStop.addEventListener("click", () => {
    const scheduled = state.timelapse?.state === "scheduled";
    if (!scheduled && !["running", "recovering_camera", "stopping"].includes(state.timelapse?.state)) return;
    action(
      "timelapse",
      () => api("/api/timelapse/stop", { method: "POST" }),
      scheduled ? "Scheduled time-lapse canceled" : "Time-lapse stop requested",
    ).then((job) => {
      if (job) runUiUpdate("updateTimelapse", () => updateTimelapse(job));
    }).catch(() => {});
  });

  ui.timelapseForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!validateCaptureSettings()) return;
    const values = timelapseValues();
    action("settings", () => api("/api/config/timelapse", { method: "PUT", body: {
      interval_seconds: values.interval,
      duration_hours: values.hours,
      duration_minutes: values.minutes,
      exposure_time_seconds: values.exposure,
    } }), "Capture settings saved").then((config) => {
      runUiUpdate("populateConfig", () => populateConfig(config));
    }).catch(() => {});
  });
  ui.startMode.addEventListener("change", () => {
    ui.scheduledStartLabel.hidden = ui.startMode.value !== "scheduled";
    validateCaptureSettings();
  });
  ui.focalLength.addEventListener("change", updateExposureRecommendation);
  ui.intervalSeconds.addEventListener("input", validateCaptureSettings);
  ui.exposureMode.addEventListener("change", () => {
    updateExposureInput();
    validateCaptureSettings();
  });
  ui.exposureTimeSeconds.addEventListener("input", validateCaptureSettings);
  ui.durationHours.addEventListener("input", validateCaptureSettings);
  ui.durationMinutes.addEventListener("input", validateCaptureSettings);
  ui.clearLog.addEventListener("click", () => action("logs", () => api("/api/logs/clear-view", { method: "POST" }), "Visible log cleared").then(pollLogs).catch(() => {}));
}

async function initialize() {
  bindGlobalErrorReporting();
  for (const element of document.querySelectorAll("[id]")) {
    ui[element.id.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = element;
  }
  try {
    bindEvents();
    bindPreviewOverlayControls();
  } catch (error) {
    reportUiError("initialize", error);
    return;
  }
  runUiUpdate("updateControls", updateControls);
  try {
    const config = await api("/api/config");
    runUiUpdate("populateConfig", () => populateConfig(config));
    await Promise.all([pollFast(), pollSlow(), pollLogs()]);
  } catch (error) {
    notify(error.message, true);
  }
  setInterval(pollFast, 1500);
  setInterval(() => runUiUpdate("updateScheduledCountdown", updateScheduledCountdown), 1000);
  setInterval(pollLogs, 2000);
  setInterval(pollSlow, 5000);
}

document.addEventListener("DOMContentLoaded", initialize);
