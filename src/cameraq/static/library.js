"use strict";

const library = document.getElementById("capture-library");
const message = document.getElementById("library-message");
const summary = document.getElementById("library-summary");
const deleteDialog = document.getElementById("delete-mission-dialog");
const confirmDelete = document.getElementById("confirm-delete-mission");
let pendingMission = null;
let inventory = null;
let loadGeneration = 0;
const notification = document.getElementById("notification");
let notificationTimer = null;

function notify(text, error = false) {
  clearTimeout(notificationTimer);
  notification.textContent = text;
  notification.className = `notification${error ? " error" : ""}`;
  notification.hidden = false;
  notificationTimer = setTimeout(() => { notification.hidden = true; }, 4500);
}

async function api(path, options = {}, failureContext = "Request failed.") {
  let response;
  try {
    response = await fetch(path, { cache: "no-store", ...options });
  } catch (error) {
    console.error("Media Library request could not reach cameraQ", { path, error });
    throw new Error(`${failureContext} cameraQ is unreachable.`);
  }

  if (!response.ok) {
    const contentType = response.headers.get("content-type") || "";
    let payload = null;
    let responseText = "";
    if (contentType.includes("application/json")) {
      payload = await response.json().catch(() => null);
    } else {
      responseText = await response.text().catch(() => "");
    }
    console.error("Media Library request failed", {
      path,
      status: response.status,
      contentType,
      payload,
      responseText: responseText.slice(0, 1000),
    });
    const structuredMessage = payload?.error?.message;
    const genericNotFound = payload?.error?.code === "not_found";
    throw new Error(
      structuredMessage && !genericNotFound
        ? structuredMessage
        : `${failureContext} Server returned HTTP ${response.status}.`,
    );
  }

  const payload = await response.json().catch((error) => {
    console.error("Media Library received an invalid JSON response", {
      path,
      status: response.status,
      contentType: response.headers.get("content-type") || "",
      error,
    });
    return null;
  });
  if (!payload?.ok) {
    console.error("Media Library received an unsuccessful API envelope", {
      path,
      status: response.status,
      payload,
    });
    throw new Error(payload?.error?.message || `${failureContext} Server returned an invalid response.`);
  }
  return payload.data;
}

function formatBytes(value) {
  if (value == null) return "Unavailable";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let selected = Number(value);
  let index = 0;
  while (selected >= 1024 && index < units.length - 1) {
    selected /= 1024;
    index += 1;
  }
  return `${selected >= 10 || index === 0 ? selected.toFixed(0) : selected.toFixed(1)} ${units[index]}`;
}

function formatCaptureTimestamp(value) {
  if (!value) return { date: "Unknown capture date", time: "", spoken: "Unknown capture date" };
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
  if (dateOnly) value += "T12:00:00";
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) {
    return { date: value || "Unknown capture time", time: "", spoken: value || "Unknown capture time" };
  }
  const dateText = date.toLocaleDateString([], {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
  if (dateOnly) return { date: dateText, time: "", spoken: dateText };
  const timeText = date.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  });
  return { date: dateText, time: timeText, spoken: `${dateText} at ${timeText}` };
}

function formatExposureSeconds(value) {
  if (value === null || value === undefined || value === "") return "—";
  const seconds = Number(value);
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const formatted = new Intl.NumberFormat([], {
    maximumSignificantDigits: 6,
    useGrouping: false,
  }).format(seconds);
  return `${formatted} s`;
}

function formatExposureBadge(value) {
  if (value === null || value === undefined || value === "") return null;
  const seconds = Number(value);
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  if (seconds < 1) {
    const milliseconds = seconds * 1000;
    const formatted = new Intl.NumberFormat([], {
      maximumSignificantDigits: 4,
      useGrouping: false,
    }).format(milliseconds);
    return `${formatted} ms`;
  }
  return formatExposureSeconds(seconds);
}

function mediaUrl(item, suffix = "") {
  const mission = encodeURIComponent(item.mission_id);
  const filename = encodeURIComponent(item.filename);
  if (item.media_type === "mission") {
    return `${missionUrl(item)}/preview${suffix}`;
  }
  return `/api/captures/${mission}/${filename}${suffix}`;
}

function detail(label, value) {
  const row = document.createElement("div");
  const term = document.createElement("dt");
  const description = document.createElement("dd");
  term.textContent = label;
  description.textContent = value;
  row.append(term, description);
  return row;
}

function formatDuration(value) {
  if (value == null) return "Unavailable";
  if (value < 60) return formatExposureSeconds(Math.round(value * 10) / 10);
  const minutes = Math.floor(value / 60);
  const seconds = Math.floor(value % 60).toString().padStart(2, "0");
  if (minutes >= 60) return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
  return `${minutes}m ${seconds}s`;
}

function resolution(value) {
  return value?.width && value?.height ? `${value.width} × ${value.height}` : "Unavailable";
}

function missionUrl(item) {
  return `/api/library/missions/${encodeURIComponent(item.mission_id)}`;
}

function renderSummary(data) {
  summary.replaceChildren(
    detail("Stills", data.still_count.toLocaleString()),
    detail("Time-lapse missions", data.mission_count.toLocaleString()),
    detail("Original time-lapse images", data.frame_count.toLocaleString()),
    detail("Original image storage", formatBytes(data.image_bytes)),
    detail("Generated video storage", formatBytes(data.video_bytes)),
    detail("Total mission storage", formatBytes(data.mission_bytes)),
    detail("Available storage", formatBytes(data.free_bytes)),
  );
}

function missionStatus(item) {
  if (item.partial_preview && item.status === "failed") return "Failed · partial";
  if (item.completed_early) return "Completed early";
  const status = (item.status || "Unknown").replaceAll("_", " ");
  return status[0].toUpperCase() + status.slice(1);
}

function missionPreview(item, frame, timestamp) {
  if (!item.thumbnail && !item.filename) {
    frame.textContent = "Preview unavailable";
    return;
  }
  const image = document.createElement("img");
  if (item.thumbnail) {
    image.loading = "lazy";
    image.className = "capture-thumbnail";
    image.alt = `Representative frame from ${timestamp.spoken}`;
    image.src = `${missionUrl(item)}/thumbnail`;
    image.addEventListener("error", () => {
      image.remove();
      if (!item.filename) frame.textContent = "Thumbnail unavailable";
    });
  }
  if (!item.filename) {
    frame.append(image);
    return;
  }
  const play = document.createElement("button");
  play.className = "mission-play";
  play.type = "button";
  play.setAttribute("aria-label", `Play preview for ${timestamp.spoken}`);
  if (item.thumbnail) play.append(image);
  const icon = document.createElement("span");
  icon.className = "mission-play-icon";
  icon.textContent = "▶";
  play.append(icon);
  play.addEventListener("click", () => {
    const video = document.createElement("video");
    video.className = "library-video";
    video.controls = true;
    video.preload = "none";
    video.src = mediaUrl(item);
    video.setAttribute("playsinline", "");
    video.setAttribute("aria-label", `Time-lapse preview from ${timestamp.spoken}`);
    if (item.thumbnail) video.poster = `${missionUrl(item)}/thumbnail`;
    frame.replaceChildren(video);
    video.focus();
    video.play().catch(() => {});
  }, { once: true });
  frame.append(play);
}

function openMissionDelete(item, timestamp) {
  pendingMission = item;
  document.getElementById("delete-mission-info").replaceChildren(
    detail("Capture date", timestamp.spoken),
    detail("Mission", item.mission_id),
    detail("Capture duration", formatDuration(item.capture_duration)),
    detail("Original images", item.frame_count.toLocaleString()),
    detail("Storage to reclaim", formatBytes(item.total_bytes)),
  );
  document.getElementById("delete-mission-error").textContent = "";
  deleteDialog.showModal();
}

const missionCards = new Map();
let encoding = false;

function updateProducts(item, card) {
  const { actions, remove, hold, product, status, specs, download } = card;
  card.storageValue.textContent = formatBytes(item.total_bytes);
  remove.disabled = Boolean(item.deletion_hold);
  hold.hidden = !item.deletion_hold;
  hold.textContent = item.deletion_hold || "";
  download.hidden = !item.filename;
  download.href = mediaUrl(item, "/download");
  status.hidden = true;
  product.replaceChildren();
  specs.replaceChildren();
  if (item.uhd) {
    const link = document.createElement("a");
    link.className = "button primary";
    link.textContent = "Download 4K";
    link.href = `${missionUrl(item)}/4k/download`;
    product.append(link);
    specs.append(
      detail("4K resolution", resolution(item.uhd)),
      detail("4K codec", `${item.uhd.codec.toUpperCase()} · ${item.uhd.fps} fps`),
      detail("4K file size", formatBytes(item.uhd.bytes)),
      detail("4K frames", item.uhd.frames.toLocaleString()),
    );
  } else if (["pending", "queued", "processing"].includes(item.uhd_state)) {
    const meter = document.createElement("progress");
    meter.max = item.frame_count || 1;
    meter.setAttribute("aria-label", "4K encoding");
    const frames = item.uhd_frames || 0;
    if (frames) meter.value = frames;
    const label = item.uhd_paused ? "4K waiting for camera" :
      item.uhd_state === "pending" ? "4K follows preview" :
      item.uhd_state === "queued" ? "4K queued" :
      frames >= item.frame_count ? "Verifying 4K" : "Encoding 4K";
    status.hidden = false;
    status.className = "uhd-status";
    status.textContent = frames ? `${label} · ${frames.toLocaleString()} / ${item.frame_count.toLocaleString()} frames` : label;
    product.append(meter);
  } else if (item.status === "completed" && item.frame_count) {
    const generate = document.createElement("button");
    generate.className = "button";
    generate.type = "button";
    generate.textContent = item.uhd_state === "failed" ? "Retry 4K" : "Generate 4K";
    if (item.uhd_error) {
      status.hidden = false;
      status.className = "uhd-status mission-delete-error";
      status.textContent = item.uhd_error;
    }
    generate.addEventListener("click", async () => {
      generate.disabled = remove.disabled = true;
      try {
        await api(`${missionUrl(item)}/4k`, {
          method: "POST", headers: { "X-CameraQ-Action": "generate-4k" },
        }, "Unable to start 4K generation.");
        encoding = true;
        await loadLibrary({ quiet: true });
      } catch (error) {
        generate.disabled = false;
        remove.disabled = Boolean(item.deletion_hold);
        notify(error.message, true);
      }
    });
    product.append(generate);
  }
  product.hidden = !product.childElementCount;
  actions.classList.toggle("two-products", !product.hidden && !download.hidden);
}

function render(items) {
  missionCards.clear();
  library.replaceChildren();
  message.hidden = items.length > 0;
  message.textContent = items.length ? "" : "No captured media is available.";
  for (const item of items) {
    const isVideo = item.media_type === "mission";
    const card = document.createElement("article");
    card.className = `capture-card ${isVideo ? "video-card" : "still-card"}`;
    const timestamp = formatCaptureTimestamp(item.captured_at);

    const header = document.createElement("header");
    header.className = "capture-card-header";
    const heading = document.createElement("h2");
    if (isVideo) {
      const title = document.createElement("span");
      title.className = "capture-card-title";
      title.textContent = item.title?.toLowerCase() === "timelapse" ? "Time-lapse" : item.title || "Time-lapse";
      heading.append(title);
    }
    const captured = document.createElement("time");
    captured.className = "capture-card-time";
    captured.dateTime = item.captured_at || "";
    captured.setAttribute("aria-label", `Captured ${timestamp.spoken}`);
    const captureDate = document.createElement("span");
    captureDate.className = "capture-card-date";
    captureDate.textContent = timestamp.date;
    const captureTime = document.createElement("span");
    captureTime.className = "capture-card-clock";
    captureTime.textContent = timestamp.time;
    captured.append(captureDate, captureTime);
    heading.append(captured);
    const mediaType = document.createElement("span");
    mediaType.className = "media-type-badge";
    mediaType.textContent = isVideo
      ? missionStatus(item)
      : "Still";
    header.append(heading, mediaType);

    const thumbnailFrame = document.createElement("div");
    thumbnailFrame.className = isVideo
      ? "capture-thumbnail-frame video-player-frame"
      : "capture-thumbnail-frame";

    if (isVideo) {
      missionPreview(item, thumbnailFrame, timestamp);
    } else {
      const image = document.createElement("img");
      image.className = "capture-thumbnail";
      image.loading = "lazy";
      image.alt = `Still captured ${timestamp.spoken}`;
      image.src = mediaUrl(item, "/thumbnail");
      thumbnailFrame.append(image);

      const badgeText = formatExposureBadge(item.exposure_time_seconds);
      if (badgeText) {
        const badge = document.createElement("span");
        badge.className = "capture-exposure-badge";
        badge.textContent = badgeText;
        badge.setAttribute("aria-label", `Exposure ${formatExposureSeconds(item.exposure_time_seconds)}`);
        thumbnailFrame.append(badge);
      }
    }

    const content = document.createElement("div");
    content.className = "capture-details";
    const details = document.createElement("dl");
    details.className = "capture-metadata";
    const storage = isVideo ? detail("Mission storage", "") : null;
    if (isVideo) {
      details.classList.add("mission-metrics");
      details.append(
        detail("Capture duration", formatDuration(item.capture_duration)),
        detail("Original images", item.frame_count.toLocaleString()),
        detail("Video playback", formatDuration(item.video.duration)),
        storage,
      );
    } else {
      details.append(
        detail("Media type", "Still image"),
        detail("Exposure", formatExposureSeconds(item.exposure_time_seconds)),
        detail("Resolution", `${item.resolution.width} × ${item.resolution.height}`),
        detail("File size", formatBytes(item.size_bytes)),
        detail("Format", "JPEG"),
      );
    }

    const actions = document.createElement("div");
    actions.className = `capture-actions${isVideo ? " video-actions" : ""}`;
    const download = document.createElement("a");
    download.className = "button";
    download.textContent = isVideo ? "Download Preview" : "Download Original";
    if (isVideo && item.video.height === 1080) download.textContent += " (1080p)";
    download.href = mediaUrl(item, "/download");
    actions.append(download);
    if (isVideo) {
      const remove = document.createElement("button");
      remove.className = "button mission-delete";
      remove.type = "button";
      const icon = document.createElement("span");
      icon.textContent = "🗑";
      icon.setAttribute("aria-hidden", "true");
      remove.append(icon, " Delete Mission");
      remove.disabled = Boolean(item.deletion_hold);
      const product = document.createElement("div");
      product.className = "uhd-action";
      const status = document.createElement("p");
      status.setAttribute("role", "status");
      const hold = document.createElement("p");
      hold.className = "mission-hold";
      const specs = document.createElement("dl");
      specs.className = "capture-metadata";
      const view = { actions, remove, product, status, hold, specs, download, item,
        storageValue: storage.lastElementChild };
      missionCards.set(item.mission_id, view);
      updateProducts(item, view);
      actions.append(product);
      remove.addEventListener("click", () => openMissionDelete(view.item, timestamp));
      actions.append(remove);
    } else {
      const remove = document.createElement("button");
      remove.className = "button danger";
      remove.type = "button";
      remove.textContent = "Delete";
      remove.addEventListener("click", async () => {
        if (!window.confirm(`Delete the capture from ${timestamp.spoken}? This cannot be undone.`)) return;
        remove.disabled = true;
        try {
          await api(
            mediaUrl(item),
            { method: "DELETE" },
            "Unable to delete the still capture.",
          );
          notify("Capture deleted");
          await loadLibrary();
        } catch (error) {
          remove.disabled = false;
          notify(error.message, true);
        }
      });
      actions.append(remove);
    }
    content.append(details);
    if (isVideo) {
      const disclosure = document.createElement("details");
      disclosure.className = "mission-details";
      const label = document.createElement("summary");
      label.textContent = "Details";
      const metadata = document.createElement("dl");
      metadata.className = "capture-metadata";
      const range = item.adaptive_range?.map(formatExposureSeconds).join(" – ");
      const stamp = (time) => time ? formatCaptureTimestamp(time).spoken : "Unavailable";
      metadata.append(
        detail("Mission", item.mission_id),
        detail("Started", stamp(item.start)),
        detail("Stopped", stamp(item.stop)),
        detail("Exposure mode", item.exposure_mode || "Unavailable"),
        detail("Exposure time", item.exposure_seconds == null ? "Unavailable" : formatExposureSeconds(item.exposure_seconds)),
        ...(range ? [detail("Recorded adaptive range", range)] : []),
        detail("Requested interval", formatExposureSeconds(item.requested_interval)),
        detail("Effective interval (estimated)", formatExposureSeconds(item.effective_interval == null ? null : Number(item.effective_interval.toFixed(2)))),
        detail("Skipped slots", item.skipped_slots?.toLocaleString() ?? "Unavailable"),
        detail("Original resolution", resolution(item.original_resolution)),
        detail("Preview resolution", resolution(item.video)),
        detail("Preview file size", formatBytes(item.preview_bytes)),
        detail("Preview codec", item.video.codec?.toUpperCase() || "Unavailable"),
        detail("Frame rate", item.video.fps ? `${Number(item.video.fps.toFixed(2))} fps` : "Unavailable"),
      );
      disclosure.append(label, metadata, missionCards.get(item.mission_id).specs);
      content.append(disclosure);
    }
    content.append(actions);
    if (isVideo) {
      const view = missionCards.get(item.mission_id);
      content.append(view.status, view.hold);
    }
    card.append(header, thumbnailFrame, content);
    library.append(card);
  }
}

async function loadLibrary({ quiet = false, force = false } = {}) {
  const generation = ++loadGeneration;
  if (!quiet) {
    message.hidden = false;
    message.textContent = "Loading media…";
  }
  try {
    const data = await api("/api/library", {}, "Unable to load the Media Library.");
    if (generation !== loadGeneration) return;
    renderSummary(data.summary);
    encoding = data.items.some(item => ["pending", "queued", "processing"].includes(item.uhd_state));
    const nextInventory = JSON.stringify(data.items);
    if (nextInventory !== inventory && (force || !quiet || (!deleteDialog.open &&
        !library.querySelector("video, details[open]") && !library.contains(document.activeElement)))) {
      render(data.items);
      inventory = nextInventory;
    } else {
      // Refresh job controls without replacing an open player or details pane.
      for (const item of data.items) {
        const view = missionCards.get(item.mission_id);
        if (view && JSON.stringify(view.item) !== JSON.stringify(item)) {
          view.item = item;
          updateProducts(item, view);
        }
      }
      message.hidden = true;
    }
  } catch (error) {
    if (generation !== loadGeneration || quiet) return;
    message.textContent = error.message;
    notify(error.message, true);
  }
}

deleteDialog.addEventListener("cancel", (event) => {
  if (confirmDelete.disabled) event.preventDefault();
});
confirmDelete.addEventListener("click", async () => {
  if (!pendingMission || confirmDelete.disabled) return;
  const item = pendingMission;
  const cancel = document.getElementById("cancel-delete-mission");
  const errorMessage = document.getElementById("delete-mission-error");
  confirmDelete.disabled = cancel.disabled = true;
  errorMessage.textContent = "";
  try {
    await api(missionUrl(item), {
      method: "DELETE",
      headers: { "X-CameraQ-Action": "delete-mission" },
    }, "Unable to delete mission.");
    deleteDialog.close();
    notify("Mission deleted permanently.");
    await loadLibrary();
    document.getElementById("refresh-library").focus();
  } catch (error) {
    errorMessage.textContent = error.message;
    await loadLibrary({ quiet: true, force: true });
  } finally {
    confirmDelete.disabled = cancel.disabled = false;
  }
});

document.getElementById("refresh-library").addEventListener("click", () => loadLibrary());
document.addEventListener("DOMContentLoaded", () => loadLibrary());
setInterval(() => {
  if (!document.hidden && !encoding) loadLibrary({ quiet: true });
}, 30000);
setInterval(() => {
  if (!document.hidden && encoding) loadLibrary({ quiet: true });
}, 4000);
