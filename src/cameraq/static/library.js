"use strict";

const library = document.getElementById("capture-library");
const message = document.getElementById("library-message");
const count = document.getElementById("library-count");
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
  const units = ["B", "KB", "MB", "GB"];
  let selected = Number(value);
  let index = 0;
  while (selected >= 1024 && index < units.length - 1) {
    selected /= 1024;
    index += 1;
  }
  return `${selected >= 10 || index === 0 ? selected.toFixed(0) : selected.toFixed(1)} ${units[index]}`;
}

function formatCaptureTimestamp(value) {
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) {
    return { date: value || "Unknown capture time", time: "", spoken: value || "Unknown capture time" };
  }
  const dateText = date.toLocaleDateString([], {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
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
  if (item.media_type === "video") {
    return `/api/videos/${mission}/${filename}${suffix}`;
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

function render(items) {
  library.replaceChildren();
  const stillCount = items.filter((item) => item.media_type === "still").length;
  const videoCount = items.filter((item) => item.media_type === "video").length;
  count.textContent = `${stillCount.toLocaleString()} still${stillCount === 1 ? "" : "s"} · ${videoCount.toLocaleString()} video${videoCount === 1 ? "" : "s"}`;
  message.hidden = items.length > 0;
  message.textContent = items.length ? "" : "No captured media is available.";
  for (const item of items) {
    const isVideo = item.media_type === "video";
    const card = document.createElement("article");
    card.className = `capture-card ${isVideo ? "video-card" : "still-card"}`;
    const timestamp = formatCaptureTimestamp(item.captured_at);

    const header = document.createElement("header");
    header.className = "capture-card-header";
    const heading = document.createElement("h2");
    if (isVideo) {
      const title = document.createElement("span");
      title.className = "capture-card-title";
      title.textContent = item.title || "Timelapse Preview";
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
      ? item.partial_preview ? "Partial Video" : "Video"
      : "Still";
    header.append(heading, mediaType);

    const thumbnailFrame = document.createElement("div");
    thumbnailFrame.className = isVideo
      ? "capture-thumbnail-frame video-player-frame"
      : "capture-thumbnail-frame";

    if (isVideo) {
      const video = document.createElement("video");
      video.className = "library-video";
      video.controls = true;
      video.preload = "none";
      video.src = mediaUrl(item);
      video.setAttribute("playsinline", "");
      video.setAttribute("aria-label", `${item.title || "Timelapse preview"} created ${timestamp.spoken}`);
      thumbnailFrame.append(video);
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
    if (isVideo) {
      details.append(
        detail("Media type", item.partial_preview ? "Partial timelapse video" : "Timelapse video"),
        ...(item.partial_preview ? [detail("Mission outcome", "Failed · valid frames preserved")] : []),
        ...(item.completed_early ? [detail("Mission outcome", "Completed early · stopped by user")] : []),
        detail("Created", timestamp.spoken),
        detail("Resolution", `${item.resolution.width} × ${item.resolution.height}`),
        detail("File size", formatBytes(item.size_bytes)),
        detail("Format", "H.264 MP4"),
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
    download.href = mediaUrl(item, "/download");
    actions.append(download);
    if (!isVideo) {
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
    content.append(details, actions);
    card.append(header, thumbnailFrame, content);
    library.append(card);
  }
}

async function loadLibrary() {
  message.hidden = false;
  message.textContent = "Loading media…";
  try {
    render(await api("/api/media", {}, "Unable to load the Media Library."));
  } catch (error) {
    message.textContent = error.message;
    notify(error.message, true);
  }
}

document.getElementById("refresh-library").addEventListener("click", loadLibrary);
document.addEventListener("DOMContentLoaded", loadLibrary);
