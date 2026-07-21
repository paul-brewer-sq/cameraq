"use strict";

const ui = {};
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
};

const MISSION_PRESENTATION = {
  not_started: { label: "No Mission", tone: "neutral" },
  active: { label: "Ready", tone: "info" },
  scheduled: { label: "Scheduled", tone: "warning" },
  running: { label: "Running", tone: "info" },
  stopping: { label: "Stopping", tone: "info" },
  completed: { label: "Completed", tone: "good" },
  cancelled: { label: "Canceled", tone: "neutral" },
  failed: { label: "Failed", tone: "danger" },
};

const byId = (id) => document.getElementById(id);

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
  updateControls();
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

function miniState(element, text, tone = "neutral") {
  element.textContent = text;
  element.className = `mini-state ${tone}`;
}

function missionPresentation(value) {
  return MISSION_PRESENTATION[value] || { label: titleCase(value), tone: "neutral" };
}

function panelTone(element, tone) {
  element.classList.remove("state-neutral", "state-info", "state-warning", "state-good", "state-danger");
  element.classList.add(`state-${tone}`);
}

function updateCamera(camera) {
  if (!camera) return;
  state.camera = camera;
  const available = camera.available;
  const tone = available ? (camera.state === "error" ? "danger" : "good") : "danger";
  miniState(ui.cameraDetected, available ? "Detected" : "Unavailable", tone);
  ui.cameraModel.textContent = camera.model || "Not detected";
  ui.cameraState.textContent = titleCase(camera.state);
  ui.cameraMode.textContent = camera.mode || "—";
  const resolution = camera.configured_resolution;
  ui.cameraResolution.textContent = resolution ? `${resolution.width} × ${resolution.height}` : "—";
  ui.cameraPreviewState.textContent = camera.preview_active ? "Active" : "Stopped";
  ui.captureStrategy.textContent = titleCase(camera.capture_strategy || "unavailable");
  ui.cameraError.hidden = !camera.initialization_error;
  ui.cameraError.textContent = camera.initialization_error || "";
  const cameraBadgeText = !available
    ? "Camera Unavailable"
    : camera.state === "error"
      ? "Camera Fault"
      : camera.state === "idle"
        ? "Camera Idle"
        : "Camera Active";
  ui.cameraBadge.className = `status-badge ${tone}`;
  ui.cameraBadge.innerHTML = `<span class="status-dot"></span>${cameraBadgeText}`;
  const preview = camera.preview_resolution;
  if (preview) ui.previewResolution.textContent = `${preview.width} × ${preview.height}`;
  updatePreview(camera);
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
  if (!mission) {
    ui.missionActive.textContent = "No active mission";
    miniState(ui.missionState, "None", "neutral");
    ui.missionBadge.className = "status-badge neutral";
    ui.missionBadge.innerHTML = '<span class="status-dot"></span>No Mission';
    panelTone(ui.missionPanel, "neutral");
    return;
  }
  ui.missionActive.textContent = mission.mission_id;
  const presentation = missionPresentation(mission.status);
  miniState(ui.missionState, presentation.label, presentation.tone);
  ui.missionBadge.className = `status-badge ${presentation.tone}`;
  ui.missionBadge.innerHTML = `<span class="status-dot"></span>${presentation.label}`;
  panelTone(ui.missionPanel, presentation.tone);
}

function updateTimelapse(job) {
  if (!job) return;
  state.timelapse = job;
  const presentation = missionPresentation(job.state);
  miniState(ui.jobState, job.state === "not_started" ? "Idle" : presentation.label, presentation.tone);
  panelTone(ui.capturePanel, presentation.tone);
  ui.jobProgress.textContent = `${job.frames_captured || 0} / ${job.total_frames || 0}`;
  ui.jobElapsed.textContent = formatDuration(job.elapsed_seconds);
  const scheduledZone = job.scheduled_timezone || job.local_timezone;
  ui.jobScheduledStart.textContent = formatApplianceDateTime(job.scheduled_start_at, scheduledZone);
  const offset = job.local_utc_offset ? `, UTC${job.local_utc_offset}` : "";
  ui.jobLocalClock.textContent = `${job.local_timezone || "Local time"}${offset} (Raspberry Pi)`;
  ui.jobRemaining.textContent = formatRemaining(job.remaining_seconds);
  ui.jobEta.textContent = formatTimestamp(job.estimated_completion_at);
  ui.jobLastFrame.textContent = formatTimestamp(job.last_frame_at);
  ui.jobDestination.textContent = job.destination || "—";
  const percent = job.total_frames ? Math.min(100, job.frames_captured / job.total_frames * 100) : 0;
  ui.jobProgressBar.style.width = `${percent}%`;
  const serverTime = Date.parse(job.server_time || job.local_time);
  if (Number.isFinite(serverTime)) state.serverClockOffsetMs = serverTime - Date.now();
  if (job.state !== "scheduled") state.countdownRefreshRequested = false;
  updateScheduledCountdown();
  updateControls();
}

function updateScheduledCountdown() {
  const job = state.timelapse;
  if (job?.state !== "scheduled" || !job.scheduled_start_at) {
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
  miniState(ui.storageState, !storage.supported ? "Unavailable" : storage.warning ? "Low space" : "Healthy", tone);
  ui.storagePath.textContent = storage.path || "—";
  ui.storageTotal.textContent = formatBytes(storage.total_bytes);
  ui.storageUsed.textContent = formatBytes(storage.used_bytes);
  ui.storageFree.textContent = formatBytes(storage.free_bytes);
  ui.storagePercent.textContent = storage.percent_used === null ? "—" : `${storage.percent_used}%`;
  ui.storageProgress.style.width = `${storage.percent_used || 0}%`;
  ui.storageProgress.parentElement.className = `progress-track storage-track${storage.warning ? " warning" : ""}`;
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
  ui.powerBadge.className = `status-badge ${power.tone}`;
  ui.powerBadge.innerHTML = `<span class="status-dot"></span>${power.text}`;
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
  ui.imageWidth.value = config.image.width;
  ui.imageHeight.value = config.image.height;
  ui.imageFormat.value = config.image.format;
  ui.jpegQuality.value = config.image.jpeg_quality;
  ui.rotation.value = config.orientation.rotation;
  ui.horizontalMirror.checked = config.orientation.horizontal_mirror;
  ui.verticalMirror.checked = config.orientation.vertical_mirror;
  ui.intervalSeconds.value = config.timelapse.interval_seconds;
  const durationSeconds = Number(config.timelapse.duration_seconds || 0);
  ui.durationHours.value = config.timelapse.duration_hours ?? Math.floor(durationSeconds / 3600);
  ui.durationMinutes.value = config.timelapse.duration_minutes ?? Math.floor((durationSeconds % 3600) / 60);
  ui.exposureTimeSeconds.value = config.timelapse.exposure_time_seconds;
  updateExposureRecommendation();
  updateMissionEstimates();
}

function updateExposureRecommendation() {
  const focalLength = Number(ui.focalLength?.value || 6);
  // TODO: Replace this crop-factor approximation with an IMX477-specific star-trail model.
  const recommendation = 500 / (5.6 * focalLength);
  ui.exposureRecommendation.textContent = `Informational star-trail guideline: about ${recommendation.toFixed(1)} seconds maximum.`;
}

function timelapseValues() {
  const hours = Number(ui.durationHours.value);
  const minutes = Number(ui.durationMinutes.value);
  return {
    interval: Number(ui.intervalSeconds.value),
    exposure: Number(ui.exposureTimeSeconds.value),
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
  const frames = validDuration && validInterval
    ? Math.max(1, Math.floor((values.duration / values.interval) + 1e-9))
    : null;
  const outputRate = Number(state.config?.timelapse?.output_frame_rate || 10);
  ui.estimatedFrames.textContent = frames === null ? "—" : frames.toLocaleString();
  ui.estimatedCaptureDuration.textContent = validDuration ? formatMissionDuration(values.duration) : "—";
  ui.estimatedVideoDuration.textContent = frames === null
    ? "—"
    : `${formatVideoDuration(frames / outputRate)} at ${outputRate} fps`;
}

function validateTimelapseForm({ requireSchedule = false } = {}) {
  const values = timelapseValues();
  let message = "";
  if (ui.durationHours.value === "" || !Number.isInteger(values.hours) || values.hours < 0) {
    message = "Mission Duration Hours must be a whole number zero or greater.";
  } else if (ui.durationMinutes.value === "" || !Number.isInteger(values.minutes) || values.minutes < 0 || values.minutes > 59) {
    message = "Mission Duration Minutes must be a whole number between 0 and 59.";
  } else if (values.duration <= 0) {
    message = "Mission Duration must be greater than zero.";
  } else if (!Number.isFinite(values.interval) || values.interval <= 0) {
    message = "Capture Interval must be greater than zero.";
  } else if (ui.exposureTimeSeconds.value === "" || !Number.isFinite(values.exposure) || values.exposure < 0) {
    message = "Exposure Time must be zero or greater.";
  } else if (values.interval < values.exposure) {
    message = "Capture Interval must be greater than or equal to Exposure Time.";
  } else if (Math.floor((values.duration / values.interval) + 1e-9) > 1000000) {
    message = "Mission settings would capture more than 1,000,000 frames. Increase Capture Interval or shorten Mission Duration.";
  } else if (requireSchedule && ui.startMode.value === "scheduled" && !ui.scheduledStartAt.value) {
    message = "Choose a future local date and time for the scheduled start.";
  }
  ui.timelapseValidation.textContent = message;
  ui.timelapseValidation.hidden = !message;
  updateMissionEstimates();
  return !message;
}

function updateControls() {
  const camera = state.camera;
  const job = state.timelapse;
  const available = Boolean(camera?.available);
  const preview = Boolean(camera?.preview_active);
  const jobScheduled = job?.state === "scheduled";
  const jobRunning = ["running", "stopping"].includes(job?.state);
  const jobActive = jobScheduled || jobRunning;
  const jobTerminal = ["completed", "cancelled", "failed"].includes(job?.state);
  ui.previewToggle.textContent = preview ? "Stop Preview" : "Start Preview";
  ui.previewToggle.classList.toggle("state-active", preview);
  ui.previewToggle.classList.toggle("state-inactive", !preview);
  ui.previewToggle.setAttribute("aria-pressed", String(preview));
  ui.timelapseToggle.textContent = jobScheduled
    ? "Time Lapse Scheduled"
    : jobRunning
      ? "Time Lapse in Progress"
      : jobTerminal
        ? "New Mission"
        : "Begin Time Lapse";
  ui.timelapseToggle.className = "button";
  ui.timelapseToggle.classList.add(
    jobScheduled ? "state-scheduled" : jobRunning ? "state-running" : "primary"
  );
  ui.timelapseToggle.classList.toggle("status-only", jobActive);
  ui.timelapseStop.hidden = !jobActive;
  ui.timelapseStop.textContent = jobScheduled
    ? "Cancel Scheduled Mission"
    : job?.state === "stopping"
      ? "Stopping Time Lapse…"
      : "Stop Time Lapse";

  ui.previewToggle.disabled = state.pending.has("preview") || !available;
  ui.captureStill.disabled = state.pending.has("capture") || !available || jobActive;
  ui.timelapseToggle.disabled = jobActive
    || state.pending.has(jobTerminal ? "mission" : "timelapse")
    || (!jobTerminal && !available);
  ui.timelapseStop.disabled = state.pending.has("timelapse") || job?.state === "stopping";
  ui.imageForm.querySelectorAll("input, select, button").forEach((control) => {
    control.disabled = state.pending.has("image") || jobActive;
  });
  ui.orientationForm.querySelectorAll("input, select, button").forEach((control) => {
    control.disabled = state.pending.has("orientation") || jobActive;
  });
  ui.timelapseForm.querySelectorAll("input, select, button").forEach((control) => {
    control.disabled = state.pending.has("settings") || jobActive;
  });
  ui.missionForm.querySelectorAll("input, button").forEach((control) => {
    control.disabled = state.pending.has("mission") || jobActive;
  });
  ui.missionForm.hidden = jobActive;
}

let fastPolling = false;
async function pollFast() {
  if (fastPolling) return;
  fastPolling = true;
  try {
    const [summary, camera, timelapse] = await Promise.all([
      api("/api/status"), api("/api/camera/status"), api("/api/timelapse/status"),
    ]);
    ui.versionLabel.textContent = `v${summary.version}`;
    updateCamera(camera);
    updateTimelapse(timelapse);
    updateMission(summary.active_mission);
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
    updateStorage(storage);
    updateSystem(system);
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
  try { updateLogs(await api("/api/logs?limit=200")); }
  catch (error) { if (state.connected) notify(error.message, true); }
  finally { logPolling = false; }
}

function bindEvents() {
  document.querySelectorAll("[data-panel]").forEach((button) => {
    button.addEventListener("click", () => byId(button.dataset.panel).scrollIntoView({ behavior: "smooth", block: "start" }));
  });
  ui.previewImage.addEventListener("load", () => ui.previewFrame.classList.add("active"));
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
      .then((camera) => { if (camera) updateCamera(camera); })
      .catch(() => {
        if (!previewActive) {
          ui.previewMessage.textContent = "Preview failed";
          ui.previewDetail.textContent = "See the application log for details";
        }
      });
  });
  ui.captureStill.addEventListener("click", () => action("capture", () => api("/api/camera/capture", { method: "POST" }), "Still image captured").catch(() => {}));
  ui.timelapseToggle.addEventListener("click", () => {
    const jobTerminal = ["completed", "cancelled", "failed"].includes(state.timelapse?.state);
    if (jobTerminal) {
      const name = ui.missionName.value.trim() || "mission";
      action("mission", () => api("/api/missions", { method: "POST", body: { name } }), "New mission ready")
        .then((mission) => { if (mission) { ui.missionName.value = ""; updateMission(mission); } })
        .catch(() => {});
      return;
    }
    if (!validateTimelapseForm({ requireSchedule: true })) return;
    const values = timelapseValues();
    const request = () => api("/api/timelapse/start", {
      method: "POST",
      body: {
        interval_seconds: values.interval,
        duration_hours: values.hours,
        duration_minutes: values.minutes,
        exposure_time_seconds: values.exposure,
        scheduled_start_at: ui.startMode.value === "scheduled" ? ui.scheduledStartAt.value : null,
      },
    });
    const message = ui.startMode.value === "scheduled" ? "Time-lapse scheduled" : "Time-lapse started";
    action("timelapse", request, message)
      .then((job) => { if (job) updateTimelapse(job); })
      .catch(() => {});
  });
  ui.timelapseStop.addEventListener("click", () => {
    const scheduled = state.timelapse?.state === "scheduled";
    if (!scheduled && !["running", "stopping"].includes(state.timelapse?.state)) return;
    action(
      "timelapse",
      () => api("/api/timelapse/stop", { method: "POST" }),
      scheduled ? "Scheduled time-lapse canceled" : "Time-lapse stop requested",
    ).then((job) => { if (job) updateTimelapse(job); }).catch(() => {});
  });

  ui.missionForm.addEventListener("submit", (event) => {
    event.preventDefault();
    action("mission", () => api("/api/missions", { method: "POST", body: { name: ui.missionName.value } }), "Mission created")
      .then((mission) => { if (mission) { ui.missionName.value = ""; updateMission(mission); } })
      .catch(() => {});
  });
  ui.imageForm.addEventListener("submit", (event) => {
    event.preventDefault();
    action("image", () => api("/api/config/image", { method: "PUT", body: {
      width: Number(ui.imageWidth.value), height: Number(ui.imageHeight.value), format: ui.imageFormat.value,
      jpeg_quality: Number(ui.jpegQuality.value),
    } }), "Image settings applied").then(populateConfig).catch(() => {});
  });
  ui.orientationForm.addEventListener("submit", (event) => {
    event.preventDefault();
    action("orientation", () => api("/api/config/orientation", { method: "PUT", body: {
      rotation: Number(ui.rotation.value), horizontal_mirror: ui.horizontalMirror.checked,
      vertical_mirror: ui.verticalMirror.checked,
    } }), "Orientation applied").then(populateConfig).catch(() => {});
  });
  ui.timelapseForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!validateTimelapseForm()) return;
    const values = timelapseValues();
    action("settings", () => api("/api/config/timelapse", { method: "PUT", body: {
      interval_seconds: values.interval,
      duration_hours: values.hours,
      duration_minutes: values.minutes,
      exposure_time_seconds: values.exposure,
    } }), "Capture settings saved").then(populateConfig).catch(() => {});
  });
  ui.startMode.addEventListener("change", () => {
    ui.scheduledStartLabel.hidden = ui.startMode.value !== "scheduled";
    validateTimelapseForm();
  });
  ui.focalLength.addEventListener("change", updateExposureRecommendation);
  ui.intervalSeconds.addEventListener("input", () => validateTimelapseForm());
  ui.exposureTimeSeconds.addEventListener("input", () => validateTimelapseForm());
  ui.durationHours.addEventListener("input", () => validateTimelapseForm());
  ui.durationMinutes.addEventListener("input", () => validateTimelapseForm());
  ui.clearLog.addEventListener("click", () => action("logs", () => api("/api/logs/clear-view", { method: "POST" }), "Visible log cleared").then(pollLogs).catch(() => {}));
}

async function initialize() {
  for (const element of document.querySelectorAll("[id]")) {
    ui[element.id.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = element;
  }
  bindEvents();
  updateControls();
  try {
    const config = await api("/api/config");
    populateConfig(config);
    await Promise.all([pollFast(), pollSlow(), pollLogs()]);
  } catch (error) {
    notify(error.message, true);
  }
  setInterval(pollFast, 1500);
  setInterval(updateScheduledCountdown, 1000);
  setInterval(pollLogs, 2000);
  setInterval(pollSlow, 5000);
}

document.addEventListener("DOMContentLoaded", initialize);
