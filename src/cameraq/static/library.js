"use strict";

const library = document.getElementById("capture-library");
const message = document.getElementById("library-message");
const notification = document.getElementById("notification");
let notificationTimer = null;

function notify(text, error = false) {
  clearTimeout(notificationTimer);
  notification.textContent = text;
  notification.className = `notification${error ? " error" : ""}`;
  notification.hidden = false;
  notificationTimer = setTimeout(() => { notification.hidden = true; }, 4500);
}

async function api(path, options = {}) {
  const response = await fetch(path, { cache: "no-store", ...options });
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload?.ok) {
    throw new Error(payload?.error?.message || `Request failed (${response.status})`);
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

function formatDateTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return value || "—";
  return date.toLocaleString([], { dateStyle: "medium", timeStyle: "medium" });
}

function captureUrl(item, suffix = "") {
  const mission = encodeURIComponent(item.mission_id);
  const filename = encodeURIComponent(item.filename);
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

function render(captures) {
  library.replaceChildren();
  message.hidden = captures.length > 0;
  message.textContent = captures.length ? "" : "No still captures are available.";
  for (const item of captures) {
    const card = document.createElement("article");
    card.className = "capture-card";

    const image = document.createElement("img");
    image.className = "capture-thumbnail";
    image.loading = "lazy";
    image.alt = `Thumbnail of ${item.filename}`;
    image.src = captureUrl(item, "/thumbnail");

    const content = document.createElement("div");
    content.className = "capture-details";
    const title = document.createElement("h2");
    title.textContent = item.filename;
    const details = document.createElement("dl");
    details.className = "capture-metadata";
    details.append(
      detail("Captured", formatDateTime(item.captured_at)),
      detail("Resolution", `${item.resolution.width} × ${item.resolution.height}`),
      detail("File size", formatBytes(item.size_bytes)),
    );

    const actions = document.createElement("div");
    actions.className = "capture-actions";
    const download = document.createElement("a");
    download.className = "button";
    download.textContent = "Download Original";
    download.href = captureUrl(item, "/download");
    const remove = document.createElement("button");
    remove.className = "button danger";
    remove.type = "button";
    remove.textContent = "Delete";
    remove.addEventListener("click", async () => {
      if (!window.confirm(`Delete ${item.filename}? This cannot be undone.`)) return;
      remove.disabled = true;
      try {
        await api(captureUrl(item), { method: "DELETE" });
        notify(`${item.filename} deleted`);
        await loadLibrary();
      } catch (error) {
        remove.disabled = false;
        notify(error.message, true);
      }
    });
    actions.append(download, remove);
    content.append(title, details, actions);
    card.append(image, content);
    library.append(card);
  }
}

async function loadLibrary() {
  message.hidden = false;
  message.textContent = "Loading captures…";
  try {
    render(await api("/api/captures"));
  } catch (error) {
    message.textContent = error.message;
    notify(error.message, true);
  }
}

document.getElementById("refresh-library").addEventListener("click", loadLibrary);
document.addEventListener("DOMContentLoaded", loadLibrary);
