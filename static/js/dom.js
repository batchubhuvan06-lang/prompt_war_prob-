/**
 * Reusable DOM, accessibility, and card rendering helpers.
 */

import { timeAgo } from "./utils.js";

export function createEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}

export function setStatus(statusBanner, message, type) {
  if (!message) {
    statusBanner.hidden = true;
    statusBanner.textContent = "";
    return;
  }
  statusBanner.textContent = message;
  statusBanner.className = `status-banner ${type || "info"}`;
  statusBanner.hidden = false;
}

export function createCategoryChip(category, isActive, onClick) {
  const btn = createEl("button", `chip-btn${isActive ? " active" : ""}`);
  btn.type = "button";
  btn.setAttribute("aria-pressed", isActive ? "true" : "false");
  const em = createEl("span", "", category.emoji);
  em.setAttribute("aria-hidden", "true");
  btn.appendChild(em);
  btn.appendChild(createEl("span", "", category.label));
  btn.addEventListener("click", onClick);
  return btn;
}

export function setFieldError(inputId, errorId, message) {
  const input = document.getElementById(inputId);
  const errEl = document.getElementById(errorId);
  if (errEl) errEl.textContent = message || "";
  if (input) {
    if (message) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  }
  return Boolean(message);
}

export function copyWithFeedback(buttonEl, text, label, onStatus) {
  if (!text || !navigator.clipboard) return;
  navigator.clipboard.writeText(text).then(() => {
    const orig = buttonEl.textContent;
    buttonEl.textContent = "Copied!";
    onStatus(`${label} copied to clipboard.`, "info");
    setTimeout(() => { buttonEl.textContent = orig; }, 2000);
  }).catch(() => {
    onStatus("Could not copy automatically. Please select and copy manually.", "warning");
  });
}

export function showSkeletons(container, count) {
  container.textContent = "";
  for (let i = 0; i < count; i++) {
    const sk = createEl("div", "skeleton");
    sk.setAttribute("aria-hidden", "true");
    container.appendChild(sk);
  }
}

export function buildItemCard(item, categoryMetaFn) {
  const a = createEl("a", "card item-card");
  a.href = `#/item/${item.id}`;
  if (item.has_image && item.thumbnail_url) {
    const img = document.createElement("img");
    img.src = item.thumbnail_url;
    img.alt = `${item.category} ${item.kind} item in ${item.city || item.place}`;
    img.className = "item-thumb";
    img.loading = "lazy";
    a.appendChild(img);
  } else {
    const ph = createEl("div", "item-placeholder", categoryMetaFn(item.category).emoji);
    ph.setAttribute("aria-hidden", "true");
    a.appendChild(ph);
  }

  const badges = createEl("div", "badge-row");
  badges.appendChild(
    createEl("span", `badge badge-${item.kind}`, item.kind === "found" ? "Found" : "Lost")
  );
  const meta = categoryMetaFn(item.category);
  badges.appendChild(createEl("span", "badge", `${meta.emoji} ${meta.label}`));
  if (item.is_sample) badges.appendChild(createEl("span", "badge badge-sample", "Sample"));
  a.appendChild(badges);

  a.appendChild(createEl("strong", "", item.short_summary));
  a.appendChild(createEl("span", "muted small-text", `${item.city || item.place} · ${timeAgo(item.occurred_at)}`));
  return a;
}
