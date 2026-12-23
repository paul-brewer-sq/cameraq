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
  pending: new Set(),
  camera: null,
  config: null,
  dirty: false,
  mode: null,
  timelapse: null,
  mission: null,
  storage: null,
  system: null,
  previewUrlActive: false,
  notificationTimer: null,
  countdownEndMs: 0,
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
  // Bound background reads, including response bodies. A capture command can
  // legitimately take much longer and must never be retried by the browser.
  const controller = !init.method || path === "/api/timelapse/plan" ? new AbortController() : null;
  if (controller) init.signal = controller.signal;
  const timer = controller && setTimeout(() => controller.abort(), 4000);
  let response, payload;
  try {
    response = await fetch(path, init);
    payload = await response.json();
  } catch (error) {
    throw new Error(controller?.signal.aborted ? "Request timed out" : "Unable to read cameraQ response");
  } finally {
    if (controller) clearTimeout(timer);
  }
  if (!response.ok || !payload?.ok) {
    const error = new Error(payload?.error?.message || `Request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return payload.data;
}

let missedStatus = 0;
function showConnection(label, tone) {
  const badge = ui.connectionBadge;
  if (badge.textContent === label) return;
  badge.className = `status-badge ${tone}`;
  badge.innerHTML = `<span class="status-dot"></span>${label}`;
}

function recordStatus(ok, elapsed) {
  missedStatus = ok ? 0 : missedStatus + 1;
  if (missedStatus >= 2) {
    showConnection("Disconnected", "danger");
    if (state.previewUrlActive) {
      detachStream();
      ui.previewMessage.textContent = "Preview interrupted";
      ui.previewDetail.textContent = "Waiting for the camera connection";
    }
  } else if (!ok || elapsed >= 1500) {
    showConnection("Degraded", "warning");
  } else {
    showConnection("Connected", "good");
  }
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
    if (name !== "preview") await pollFast();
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

// Release only this viewer. Preview and capture are shared appliance state.
function detachStream() {
  state.previewUrlActive = false;
  ui.previewImage.removeAttribute("src");
  ui.previewFrame.classList.remove("active");
  ui.liveIndicator.hidden = true;
}

function updatePreview(camera) {
  if (document.hidden) return;
  if (camera.preview_active) {
    ui.liveIndicator.hidden = false;
    ui.previewMessage.textContent = "Preview starting";
    ui.previewDetail.textContent = "Waiting for camera frames";
    if (!state.previewUrlActive) {
      state.previewUrlActive = true;
      ui.previewImage.src = `/api/camera/preview/stream?session=${Date.now()}`;
    }
  } else {
    if (state.previewUrlActive || !ui.liveIndicator.hidden) detachStream();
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
  const missionState = state.timelapse?.state || "not_started";
  const finished = missionState === "completed" && state.timelapse.preview_video_state === "completed";
  const idle = missionState === "not_started" || finished;
  ui.missionActive.textContent = mission?.mission_id
    ? `${idle ? "Last mission" : "Mission"}: ${mission.mission_id}`
    : "No active mission";
  const presentation = missionPresentation(idle ? "not_started" : missionState, state.timelapse);
  miniState(ui.missionState, presentation.label, presentation.tone);
  ui.missionBadge.className = `status-badge ${presentation.tone}`;
  ui.missionBadge.innerHTML = `<span class="status-dot"></span>${presentation.label}`;
  panelTone(ui.missionPanel, presentation.tone);
}

function updateTimelapse(job) {
  if (!job) return;
  const wasArmed = state.timelapse?.state === "scheduled";
  state.timelapse = job;
  if (state.config && wasArmed !== (job.state === "scheduled")) refreshWindow();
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
    failed: job.failure_code && job.failure_code !== "camera_recovery_exhausted"
      ? ["Capture Failed", job.failure_message || "Check the mission log for details."]
      : job.partial_preview && job.preview_video_state === "completed"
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
  ui.jobScheduledStart.textContent = job.start_label || formatApplianceDateTime(job.scheduled_start_at, scheduledZone);
  ui.jobActualStart.textContent = formatApplianceDateTime(job.actual_start_at || job.started_at, job.local_timezone);
  ui.jobStopAt.textContent = job.finish_label || formatApplianceDateTime(job.stop_at, job.local_timezone);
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
  ui.jobEta.textContent = job.estimated_completion_at ? ui.jobStopAt.textContent : "—";
  ui.jobLastFrame.textContent = formatTimestamp(job.last_frame_at);
  ui.jobDestination.textContent = job.destination || "—";
  const percent = Math.max(0, Math.min(100, Number(job.progress_percent || 0)));
  ui.jobProgressBar.style.width = `${percent}%`;
  if (job.state === "scheduled") {
    const remaining = job.starts_in_seconds != null ? job.starts_in_seconds * 1000
      : Date.parse(job.scheduled_start_at) - Date.parse(job.server_time || job.local_time);
    state.countdownEndMs = performance.now() + remaining;
  }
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
  if (!Number.isFinite(scheduled) || !Number.isFinite(state.countdownEndMs)) {
    ui.jobStartsIn.textContent = "—";
    return;
  }
  const remaining = (state.countdownEndMs - performance.now()) / 1000;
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

const logView = { buffer: [], displayed: [], cleared: new Set(), level: "ALL" };

function matchesLevel(entry, level) {
  return level === "ALL" || entry.level === level || (level === "ERROR" && entry.level === "CRITICAL");
}

function hasLogSelection() {
  const selection = window.getSelection();
  return selection && !selection.isCollapsed && ui.logEntries.contains(selection.anchorNode);
}

function renderLog() {
  const entries = logView.buffer;
  logView.displayed = entries.filter(entry => matchesLevel(entry, logView.level));
  for (const button of ui.logFilters.querySelectorAll("button")) {
    const level = button.dataset.level;
    button.setAttribute("aria-pressed", String(logView.level === level));
    button.querySelector("span").textContent = entries.filter(entry => matchesLevel(entry, level)).length;
  }
  const rows = document.createDocumentFragment();
  for (const entry of logView.displayed) {
    const row = document.createElement("div");
    row.className = `log-entry ${entry.level.toLowerCase()}`;
    for (const [className, value] of [
      ["log-time", entry.timestamp.slice(0, 19).replace("T", " ")],
      ["log-level", entry.level],
      ["log-source", entry.source],
      ["log-message", entry.message],
    ]) {
      const item = document.createElement("span");
      item.className = className;
      item.textContent = value;
      row.append(item);
    }
    rows.append(row);
  }
  if (!logView.displayed.length) {
    const empty = document.createElement("div");
    empty.className = "log-empty";
    empty.textContent = entries.length ? "No matching entries" : "No visible entries. Saved logs are available in Open Full Log.";
    rows.append(empty);
  }
  ui.logEntries.replaceChildren(rows);
  ui.copyLog.disabled = !logView.displayed.length;
  ui.logPending.textContent = "";
  ui.logEntries.scrollTop = ui.logAuto.checked ? ui.logEntries.scrollHeight : 0;
}

function updateLogs(entries) {
  const previous = logView.buffer.at(-1)?.id;
  logView.buffer = entries.filter(entry => !logView.cleared.has(entry.id));
  if (ui.logEntries.childElementCount && previous === logView.buffer.at(-1)?.id) return;
  // Freeze the rendered snapshot during review, even as the server's ring rolls over.
  if (hasLogSelection()) ui.logAuto.checked = false;
  if (!ui.logAuto.checked && ui.logEntries.childElementCount) {
    ui.logPending.textContent = "Updates paused";
    return;
  }
  renderLog();
}

function copyPlainText(text) {
  const field = document.createElement("textarea");
  field.value = text;
  field.readOnly = true;
  field.style.cssText = "position:fixed;left:0;top:0;opacity:0";
  const previous = document.activeElement;
  document.body.append(field);
  try {
    field.focus({ preventScroll: true });
    field.select();
    field.setSelectionRange(0, text.length);
    if (!document.execCommand("copy")) throw new Error("Clipboard unavailable");
  } finally {
    field.remove();
    previous?.focus({ preventScroll: true });
  }
}

async function copyLog() {
  const text = logView.displayed.map(entry =>
    `${entry.timestamp} ${entry.level} ${entry.source} ${entry.message}`
  ).join("\n");
  if (!text) return;
  try {
    if (navigator.clipboard?.writeText) {
      try { await navigator.clipboard.writeText(text); }
      catch { copyPlainText(text); }
    } else copyPlainText(text);
    notify("Log copied");
  } catch {
    notify("Clipboard blocked. Select the log text and copy it manually.", true);
  }
}

function bindLogControls() {
  ui.copyLog.addEventListener("click", copyLog);
  for (const button of ui.logFilters.querySelectorAll("button")) {
    button.addEventListener("click", () => {
      logView.level = button.dataset.level;
      renderLog();
    });
  }
  ui.logEntries.addEventListener("scroll", () => {
    const box = ui.logEntries;
    if (box.scrollHeight - box.clientHeight - box.scrollTop > 8) ui.logAuto.checked = false;
  });
  ui.logAuto.addEventListener("change", () => {
    if (ui.logAuto.checked) renderLog();
  });
  ui.clearLog.addEventListener("click", () => {
    // Keep clearing local to this tab. The disk and other operators are untouched.
    logView.cleared = new Set([...logView.cleared, ...logView.buffer.map(e => e.id)].slice(-200));
    logView.buffer = [];
    ui.logAuto.checked = true;
    renderLog();
    notify("View cleared. Saved logs retained.");
  });
}

const modeNames = {
  auto: "Auto · Daytime",
  manual: "Manual · Nighttime",
  adaptive: "Adaptive · Day to night",
};
const descriptions = {
  auto: "Native camera metering for daylight.",
  manual: "Fixed exposure for nighttime imaging.",
  adaptive: "Smooth daylight-to-darkness exposure control. Experimental. The target is the maximum shutter time.",
};

function commitStatus(message, tone) {
  ui.commitStatus.textContent = message;
  ui.commitStatus.dataset.state = tone;
}

function populateConfig(config) {
  state.config = config;
  state.dirty = false;
  const saved = config.timelapse;
  state.mode = saved.exposure_mode || (saved.exposure_time_seconds > 0 ? "manual" : null);
  ui.jpegQualityLabel.textContent = `JPEG Q=${config.image.jpeg_quality}`;
  ui.intervalSeconds.value = saved.interval_seconds;
  ui.durationHours.value = saved.duration_hours;
  ui.durationMinutes.value = saved.duration_minutes;
  ui.focalLength.value = saved.lens_mm || "";
  ui.exposureTimeSeconds.value = saved.nighttime_target_seconds || saved.exposure_time_seconds || "";
  // Legacy saved dates must be reviewed, never silently converted to Now.
  ui.startMode.value = saved.scheduled_start_at ? "" : saved.start_mode || "now";
  ui.delayHours.value = saved.delay_hours || 0;
  ui.delayMinutes.value = saved.delay_minutes || 0;
  ui.timeOfDay.value = saved.time_of_day || "";
  ui.allowSkips.checked = saved.allow_skipped_slots;
  commitStatus(saved.exposure_mode ? "Configuration set" : "Review legacy settings and set a mode",
    saved.exposure_mode ? "good" : "warning");
  updateMissionEstimates();
  updateControls();
}

function updateExposureInput() {
  const shutter = state.mode === "manual" || state.mode === "adaptive";
  for (const button of ui.exposureMode.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.mode === state.mode));
  }
  ui.modeDescription.textContent = descriptions[state.mode] ||
    "Legacy Auto used adaptive time-lapse and native still metering. Choose a mode to continue.";
  ui.fixedExposureLabel.hidden = ui.shutterGuide.hidden = !shutter;
  ui.shutterLabel.textContent = state.mode === "manual" ? "Fixed exposure" : "Nighttime target";
  ui.exposureTimeSeconds.disabled = !shutter || state.pending.has("settings");
  ui.delayFields.hidden = ui.startMode.value !== "delay";
  ui.clockField.hidden = ui.startMode.value !== "time_of_day";
  ui.delayHours.disabled = ui.delayMinutes.disabled = ui.delayFields.hidden || ui.startMode.disabled;
  ui.timeOfDay.disabled = ui.clockField.hidden || ui.startMode.disabled;
  const lens = Number(ui.focalLength.value);
  ui.exposureRecommendation.textContent = lens
    ? `Star-trail guideline · ${(500 / (5.6 * lens)).toFixed(1)} s`
    : "Select a lens for a star-trail guideline.";
  ui.applyRecommendation.hidden = !lens;
  const limits = state.camera?.exposure_limits_seconds;
  ui.sensorRange.textContent = limits ? `Sensor range · ${limits.join(" – ")} s` : "Sensor range unavailable";
  const { interval, exposure } = timelapseValues();
  const budget = 2 * exposure + 2;
  ui.cadenceWarning.hidden = !shutter || !exposure || interval >= budget || interval < exposure;
  const suggested = exposure >= 10 ? Math.ceil(budget / 15) * 15 : Math.ceil(budget);
  ui.cadenceCopy.textContent = `I accept possible skipped slots. Try a ${suggested} s interval or longer and verify cadence on the camera.`;
}

function timelapseValues() {
  const hours = Number(ui.durationHours.value);
  const minutes = Number(ui.durationMinutes.value);
  return {
    interval: Number(ui.intervalSeconds.value),
    exposure: state.mode === "auto" ? 0 : Number(ui.exposureTimeSeconds.value),
    hours, minutes,
    duration: (hours * 60 + minutes) * 60,
  };
}

function renderConfiguration() {
  if (!state.config) return;
  const { timelapse: saved, image } = state.config;
  const job = state.timelapse;
  const active = ["scheduled", "running", "stopping", "recovering_camera"].includes(job?.state);
  ui.activeConfiguration.hidden = !active;
  miniState(ui.configurationStatus, saved.exposure_mode ? "Configuration set" : "Review required",
    saved.exposure_mode ? "good" : "warning");
  function panel(container, plan, live) {
    const title = document.createElement("h3");
    title.className = "configuration-title";
    const mode = plan.exposure_mode || (plan.adaptive_exposure ? "adaptive" :
      plan.exposure_time_seconds > 0 ? "manual" : live ? "auto" : null);
    const prefix = live ? "Current mission · " : active ? "Next mission · " : "";
    title.textContent = prefix + (modeNames[mode] || "Legacy Auto · select a mode");
    const list = document.createElement("dl");
    list.className = "configuration-grid";
    function row(label, value, highlight = false) {
      const line = document.createElement("div");
      if (highlight) line.className = "reading";
      const term = document.createElement("dt");
      const detail = document.createElement("dd");
      term.textContent = label;
      detail.textContent = value;
      line.append(term, detail);
      list.append(line);
    }
    row("Installed lens", plan.lens_mm ? `${plan.lens_mm} mm` : "Unspecified");
    if (mode === "manual") row("Fixed exposure", `${plan.exposure_time_seconds} s`);
    if (mode === "adaptive") row("Nighttime target", plan.nighttime_target_seconds ? `${plan.nighttime_target_seconds} s` : "Legacy V1 limit");
    if (plan.allow_skipped_slots) row("Timing risk", "Skipped slots accepted");
    if (live && plan.state !== "scheduled") {
      row("Actual exposure", plan.actual_exposure_seconds ? `${plan.actual_exposure_seconds} s` :
        plan.captured_frames ? "Unavailable" : "Awaiting sensor", true);
      if (plan.analogue_gain != null) row("Analogue gain", `${plan.analogue_gain.toFixed(2)}×`);
      if (plan.exposure_changes?.length) row("Live override", "Applied");
      if (mode === "adaptive") {
        row("Controller", plan.controller_state || "Metering…", true);
        row("Target reached", plan.target_reached == null ? "Unknown" : plan.target_reached ? "Yes" : "No");
        if (plan.exposure_limit) row("Exposure limit", titleCase(plan.exposure_limit));
      }
      if (plan.skipped_capture_slots) row("Cadence", `${plan.skipped_capture_slots} skipped slots`);
    }
    row("Capture interval", `${plan.interval_seconds} s`);
    row("Duration", formatMissionDuration(plan.duration_seconds ?? plan.requested_duration_seconds));
    const start = plan.start_mode === "delay" ? "Delay · " + plan.delay_hours + "h " + plan.delay_minutes + "m"
      : plan.start_mode === "time_of_day" ? plan.time_of_day + " · Pi local time"
      : plan.scheduled_start_at?.replace("T", " ") || "Now";
    row("Start", plan.start_label || start);
    if (plan.finish_label) row("Finish", plan.finish_label);
    if (!live && !state.dirty && windowEstimate && !active) {
      row("If armed now", windowEstimate.start_label);
      row("Finish", windowEstimate.finish_label);
    }
    row("Capture", `${image.width} × ${image.height} · ${image.format.toUpperCase()}`);
    container.replaceChildren(title, list);
  }
  if (active) panel(ui.activeConfiguration, job, true);
  panel(ui.savedConfiguration, saved, false);
}

function startChoice() {
  const start_mode = ui.startMode.value;
  if (start_mode === "delay") {
    return {start_mode, delay_hours: ui.delayHours.valueAsNumber, delay_minutes: ui.delayMinutes.valueAsNumber};
  }
  if (start_mode === "time_of_day") return {start_mode, time_of_day: ui.timeOfDay.value};
  return {start_mode};
}

function startError(choice) {
  if (choice.start_mode === "delay") {
    const {delay_hours: h, delay_minutes: m} = choice;
    if (!Number.isInteger(h) || h < 0 || h > 9999 || !Number.isInteger(m) || m < 0 || m > 59 || !(h + m)) {
      return "Enter a delay of at least one minute using whole hours and minutes (0–59).";
    }
  } else if (choice.start_mode === "time_of_day") {
    if (!/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/.test(choice.time_of_day)) return "Choose a Raspberry Pi local time.";
  } else if (choice.start_mode !== "now") {
    return "Review the previous dated start. Choose a start option and press Set before arming.";
  }
  return "";
}

let windowEstimate = null;
let estimateTimer;
let estimateRevision = 0;
function refreshWindow(periodic = false) {
  const choice = startChoice();
  const revision = ++estimateRevision;
  if (estimateTimer) clearTimeout(estimateTimer);
  if (!periodic) windowEstimate = null;
  ui.startPreview.hidden = choice.start_mode === "now" ||
    (state.timelapse?.state === "scheduled" && !state.dirty);
  if (ui.startPreview.hidden) return;
  const duration = timelapseValues().duration;
  const error = startError(choice) || (!Number.isSafeInteger(duration) || duration <= 0
    ? "Enter a valid duration." : "");
  function show(message, estimate = null, failed = false) {
    if (revision !== estimateRevision) return;
    windowEstimate = estimate;
    ui.startNote.textContent = message;
    ui.startPreview.dataset.error = String(failed);
    ui.startEstimates.hidden = !estimate;
    ui.anticipatedStart.textContent = estimate?.start_label || "";
    ui.anticipatedFinish.textContent = estimate?.finish_label || "";
    updateControls();
  }
  if (error) return show(error, null, true);
  if (!windowEstimate) show("Checking Raspberry Pi local time…");
  estimateTimer = setTimeout(async () => {
    try {
      const estimate = await api("/api/timelapse/plan", {
        method: "POST", body: {...choice, duration_seconds: duration},
      });
      show("One mission · Pi local time if armed now. Begin Timelapse sets the final times.", estimate);
    } catch (error) {
      show(error.message, null, true);
    }
  }, periodic ? 0 : 200);
}

function updateMissionEstimates() {
  refreshWindow();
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
  } else if (state.mode !== "auto" && (!Number.isFinite(values.exposure) || values.exposure <= 0 || values.exposure > 86400)) {
    return "Enter a positive shutter time in seconds.";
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
  const limits = state.camera?.exposure_limits_seconds;
  let message = captureSettingsValidationMessage(values);
  if (!state.mode) message = "Choose an exposure mode.";
  else if (state.mode !== "auto" && !ui.focalLength.value) message = "Select the installed lens.";
  else if (values.exposure && limits && (values.exposure < limits[0] || values.exposure > limits[1])) {
    message = "Exposure is outside the sensor range.";
  } else if (state.mode === "adaptive" && values.interval < 1) {
    message = "Adaptive requires at least a 1 second interval.";
  } else if (values.interval < values.exposure) {
    message = "Timelapse Capture Interval must be greater than or equal to Exposure Time.";
  } else if (!ui.cadenceWarning.hidden && !ui.allowSkips.checked) {
    message = "Increase the interval or accept possible skipped slots.";
  }
  message ||= startError(startChoice());
  if (message) commitStatus("Invalid configuration · unsaved", "danger");
  return showCaptureSettingsValidation(message);
}

function validateTimelapseStart() {
  const verified = ui.startMode.value === "now" || Boolean(windowEstimate);
  return verified && !state.dirty && Boolean(state.config?.timelapse.exposure_mode) && !state.pending.has("settings");
}

function editSettings() {
  state.dirty = true;
  commitStatus("Unsaved changes", "warning");
  ui.timelapseValidation.hidden = true;
  updateMissionEstimates();
  updateControls();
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
  ui.timelapseToggle.disabled = !validateTimelapseStart() || jobActive || state.pending.has("timelapse") || !available;
  ui.timelapseStop.disabled = state.pending.has("timelapse") || job?.state === "stopping";
  ui.timelapseForm.querySelectorAll("input, select, button").forEach((control) => {
    control.disabled = state.pending.has("settings") || !state.config;
  });
  ui.discardSettings.disabled = !state.dirty || state.pending.has("settings");
  updateExposureInput();
  renderConfiguration();
}

let fastPolling = false;
let previewRevision = 0;
async function pollFast() {
  if (fastPolling || document.hidden) return;
  fastPolling = true;
  const revision = previewRevision;
  const started = performance.now();
  const slow = setTimeout(() => {
    if (missedStatus < 2) showConnection("Degraded", "warning");
  }, 1500);
  try {
    const summary = await api("/api/status");
    recordStatus(true, performance.now() - started);
    runUiUpdate("pollFast", () => { ui.versionLabel.textContent = `v${summary.version}`; });
    // An older status response must not undo a newer preview command.
    if (revision === previewRevision && !state.pending.has("preview")) {
      runUiUpdate("updateCamera", () => updateCamera(summary.camera));
    }
    runUiUpdate("updateStorage", () => updateStorage(summary.storage));
    runUiUpdate("updateTimelapse", () => updateTimelapse(summary.timelapse));
    runUiUpdate("updateMission", () => updateMission(summary.active_mission));
  } catch (error) {
    recordStatus(false);
    console.warn("Status poll failed", error.message);
  } finally {
    clearTimeout(slow);
    fastPolling = false;
  }
}

let slowPolling = false;
async function pollSlow() {
  if (slowPolling || document.hidden) return;
  slowPolling = true;
  try {
    // Keep the guard until both requests settle, even if one fails early.
    await Promise.allSettled([
      api("/api/system/status").then(system => runUiUpdate("updateSystem", () => updateSystem(system)))
        .catch(error => console.warn("System poll failed", error.message)),
      api("/api/config").then(config => {
        if (!state.dirty && !state.pending.has("settings") && JSON.stringify(config) !== JSON.stringify(state.config)) {
          runUiUpdate("populateConfig", () => populateConfig(config));
        } else if (state.config && !state.pending.has("settings")) {
          refreshWindow(true);
        }
      }).catch(error => console.warn("Config poll failed", error.message)),
    ]);
  } finally {
    slowPolling = false;
  }
}

let logPolling = false;
let logCursor = "";
async function pollLogs() {
  if (logPolling || document.hidden) return;
  logPolling = true;
  try {
    const path = "/api/logs?limit=200" + (logCursor ? `&after=${logCursor}` : "");
    const data = await api(path);
    const { entries, reset } = Array.isArray(data) ? { entries: data, reset: true } : data;
    if (!reset && !entries.length) return;
    logCursor = entries.at(-1)?.id || "";
    const recent = reset ? entries : logView.buffer.concat(entries).slice(-200);
    runUiUpdate("updateLogs", () => updateLogs(recent));
  } catch (error) {
    console.warn("Log poll failed", error.message);
  } finally {
    logPolling = false;
  }
}

function bindEvents() {
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) detachStream();
    else {
      pollFast();
      pollSlow();
      pollLogs();
    }
  });
  window.addEventListener("pagehide", detachStream);
  ui.previewImage.addEventListener("load", () => {
    if (!state.previewUrlActive) return;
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
    previewRevision++;
    const operation = previewActive ? "stop" : "start";
    const message = previewActive ? "Preview stopped" : "Preview started";
    action("preview", () => api(`/api/camera/preview/${operation}`, { method: "POST" }), message)
      .then((camera) => {
        previewRevision++;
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
    const exposure = state.mode === "manual" ? Number(ui.exposureTimeSeconds.value) : 0;
    if (state.mode === "manual" && (!Number.isFinite(exposure) || exposure <= 0 || exposure > 86400)) {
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
    if (!validateTimelapseStart()) return;
    const request = () => api("/api/timelapse/start", {
      method: "POST", body: { committed: state.config.timelapse },
    });
    const message = ui.startMode.value !== "now" ? "Time-lapse scheduled" : "Time-lapse started";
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
    const proposal = {
      exposure_mode: state.mode,
      lens_mm: Number(ui.focalLength.value) || null,
      interval_seconds: values.interval,
      duration_hours: values.hours,
      duration_minutes: values.minutes,
      exposure_time_seconds: state.mode === "manual" ? values.exposure : 0,
      nighttime_target_seconds: state.mode === "adaptive" ? values.exposure : null,
      ...startChoice(),
      allow_skipped_slots: !ui.cadenceWarning.hidden && ui.allowSkips.checked,
    };
    commitStatus("Saving…", "warning");
    action("settings", () => api("/api/config/timelapse", { method: "PUT", body: proposal }),
      "Capture configuration set").then(populateConfig).catch((error) => {
      state.dirty = true;
      commitStatus(error.status === 400 ? "Invalid configuration · unsaved" : "Save failed · unsaved", "danger");
      showCaptureSettingsValidation(error.message);
      updateControls();
    });
  });
  ui.discardSettings.addEventListener("click", () => {
    ui.timelapseValidation.hidden = true;
    populateConfig(state.config);
  });
  for (const button of ui.exposureMode.querySelectorAll("button")) {
    button.addEventListener("click", () => {
      if (state.mode === button.dataset.mode) return;
      state.mode = button.dataset.mode;
      ui.allowSkips.checked = false;
      editSettings();
    });
  }
  ui.applyRecommendation.addEventListener("click", () => {
    ui.exposureTimeSeconds.value = (500 / (5.6 * Number(ui.focalLength.value))).toFixed(1);
    ui.allowSkips.checked = false;
    editSettings();
  });
  ui.timelapseForm.addEventListener("input", (event) => {
    if ([ui.intervalSeconds, ui.exposureTimeSeconds].includes(event.target)) ui.allowSkips.checked = false;
    editSettings();
  });
  bindLogControls();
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
  // Start independently so one unanswered request cannot prevent reconnects.
  pollFast();
  pollSlow();
  pollLogs();
  setInterval(pollFast, 1500);
  setInterval(() => runUiUpdate("updateScheduledCountdown", updateScheduledCountdown), 1000);
  setInterval(pollLogs, 2000);
  setInterval(pollSlow, 5000);
}

document.addEventListener("DOMContentLoaded", initialize);
