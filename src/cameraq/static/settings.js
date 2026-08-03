"use strict";

const ui = {};
const state = {
  pending: new Set(),
  timelapse: null,
  notificationTimer: null,
};

function setConnection(connected) {
  ui.connectionBadge.className = `status-badge ${connected ? "good" : "danger"}`;
  ui.connectionBadge.innerHTML = `<span class="status-dot"></span>${connected ? "Connected" : "Disconnected"}`;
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
  } catch (_error) {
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

function notify(message, error = false) {
  clearTimeout(state.notificationTimer);
  ui.notification.textContent = message;
  ui.notification.className = `notification${error ? " error" : ""}`;
  ui.notification.hidden = false;
  state.notificationTimer = setTimeout(() => { ui.notification.hidden = true; }, 4500);
}

function titleCase(value) {
  return String(value || "unknown").replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatBytes(value) {
  if (value === null || value === undefined) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let selected = Number(value);
  let index = 0;
  while (selected >= 1024 && index < units.length - 1) {
    selected /= 1024;
    index += 1;
  }
  return `${selected >= 10 || index === 0 ? selected.toFixed(0) : selected.toFixed(1)} ${units[index]}`;
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const total = Math.max(0, Math.floor(seconds));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

function populateConfig(config) {
  ui.imageWidth.value = config.image.width;
  ui.imageHeight.value = config.image.height;
  ui.imageFormat.value = config.image.format;
  ui.jpegQuality.value = config.image.jpeg_quality;
  ui.rotation.value = config.orientation.rotation;
  ui.horizontalMirror.checked = config.orientation.horizontal_mirror;
  ui.verticalMirror.checked = config.orientation.vertical_mirror;
}

function updateCamera(camera) {
  const available = Boolean(camera.available);
  const tone = available && camera.state !== "error" ? "good" : "danger";
  ui.cameraBadge.className = `status-badge ${tone}`;
  ui.cameraBadge.innerHTML = `<span class="status-dot"></span>${available ? "Ready" : "Unavailable"}`;
  ui.cameraDetected.textContent = available ? "Detected" : "Unavailable";
  ui.cameraModel.textContent = camera.model || "Not detected";
  ui.cameraState.textContent = titleCase(camera.state);
  ui.cameraMode.textContent = camera.mode || "—";
  const resolution = camera.configured_resolution;
  ui.cameraResolution.textContent = resolution ? `${resolution.width} × ${resolution.height}` : "—";
  ui.cameraPreviewState.textContent = camera.preview_active ? "Active" : "Stopped";
  ui.captureStrategy.textContent = titleCase(camera.capture_strategy || "unavailable");
  ui.cameraBackend.textContent = titleCase(camera.backend || "unknown");
  ui.cameraError.hidden = !camera.initialization_error;
  ui.cameraError.textContent = camera.initialization_error || "";
}

function powerSummary(power) {
  if (!power?.supported) {
    return {
      summary: "Unsupported",
      detail: "Platform power telemetry is unavailable.",
    };
  }
  const current = power.undervoltage_now || power.throttled_now
    || power.frequency_capped_now || power.soft_temperature_limit_now;
  const historical = power.undervoltage_occurred || power.throttled_occurred
    || power.frequency_capped_occurred || power.soft_temperature_limit_occurred;
  if (current) {
    return {
      summary: "Active warning",
      detail: "Undervoltage, throttling, frequency capping, or a thermal limit is active now.",
    };
  }
  if (historical) {
    return {
      summary: "Historical warning",
      detail: "The Raspberry Pi reports a previous power or throttling condition.",
    };
  }
  return {
    summary: "Clean",
    detail: "No undervoltage or throttling conditions reported.",
  };
}

function updateSystem(system, storage) {
  const power = powerSummary(system.power_status);
  ui.systemHostname.textContent = system.hostname || "—";
  ui.systemVersion.textContent = system.application_version ? `v${system.application_version}` : "—";
  ui.systemUptime.textContent = formatDuration(system.uptime_seconds);
  ui.systemCamera.textContent = titleCase(system.camera_service_state);
  ui.systemTemperature.textContent = system.cpu_temperature?.supported
    ? `${system.cpu_temperature.value_c.toFixed(1)} °C`
    : "Unsupported";
  ui.systemCpu.textContent = `${system.cpu_percent.toFixed(1)}%`;
  ui.systemMemory.textContent = `${system.memory_percent.toFixed(1)}%`;
  ui.systemDisk.textContent = system.disk_percent === null ? "—" : `${system.disk_percent.toFixed(1)}%`;
  ui.storagePath.textContent = storage.path || "—";
  ui.storageFree.textContent = formatBytes(storage.free_bytes);
  ui.storageTotal.textContent = formatBytes(storage.total_bytes);
  ui.systemPower.textContent = power.summary;
  ui.powerDetail.textContent = power.detail;
}

function updateTimelapse(job) {
  state.timelapse = job;
  const labels = {
    not_started: ["Idle", "neutral"],
    scheduled: ["Scheduled", "warning"],
    running: ["Running", "info"],
    recovering_camera: ["Recovering Camera", "warning"],
    stopping: ["Stopping", "info"],
    completed: ["Completed", "good"],
    cancelled: ["Canceled", "neutral"],
    failed: ["Failed", "danger"],
  };
  const [label, tone] = labels[job.state] || [titleCase(job.state), "neutral"];
  ui.missionBadge.className = `status-badge ${tone}`;
  ui.missionBadge.innerHTML = `<span class="status-dot"></span>${label}`;
  updateControls();
}

function updateControls() {
  const locked = ["scheduled", "running", "recovering_camera", "stopping"].includes(state.timelapse?.state);
  const pending = state.pending.size > 0;
  ui.settingsLockMessage.hidden = !locked;
  for (const form of [ui.imageForm, ui.orientationForm]) {
    form.querySelectorAll("input, select, button").forEach((control) => {
      control.disabled = locked || pending;
    });
  }
}

async function action(name, callback, successMessage) {
  if (state.pending.has(name)) return;
  state.pending.add(name);
  updateControls();
  try {
    const result = await callback();
    populateConfig(result);
    notify(successMessage);
  } catch (error) {
    notify(error.message, true);
  } finally {
    state.pending.delete(name);
    updateControls();
  }
}

function bindEvents() {
  ui.imageForm.addEventListener("submit", (event) => {
    event.preventDefault();
    action("image", () => api("/api/config/image", {
      method: "PUT",
      body: {
        width: Number(ui.imageWidth.value),
        height: Number(ui.imageHeight.value),
        format: ui.imageFormat.value,
        jpeg_quality: Number(ui.jpegQuality.value),
      },
    }), "Image settings applied");
  });

  ui.orientationForm.addEventListener("submit", (event) => {
    event.preventDefault();
    action("orientation", () => api("/api/config/orientation", {
      method: "PUT",
      body: {
        rotation: Number(ui.rotation.value),
        horizontal_mirror: ui.horizontalMirror.checked,
        vertical_mirror: ui.verticalMirror.checked,
      },
    }), "Orientation applied");
  });
}

let polling = false;
async function pollStatus() {
  if (polling) return;
  polling = true;
  try {
    const [camera, timelapse, system, storage] = await Promise.all([
      api("/api/camera/status"),
      api("/api/timelapse/status"),
      api("/api/system/status"),
      api("/api/storage/status"),
    ]);
    updateCamera(camera);
    updateTimelapse(timelapse);
    updateSystem(system, storage);
  } catch (error) {
    notify(error.message, true);
  } finally {
    polling = false;
  }
}

async function initialize() {
  for (const element of document.querySelectorAll("[id]")) {
    ui[element.id.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = element;
  }
  bindEvents();
  updateControls();
  try {
    populateConfig(await api("/api/config"));
    await pollStatus();
  } catch (error) {
    notify(error.message, true);
  }
  setInterval(pollStatus, 3000);
}

document.addEventListener("DOMContentLoaded", initialize);
