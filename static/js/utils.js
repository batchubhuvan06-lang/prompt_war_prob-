/**
 * Shared API, storage, and formatting utilities.
 */

export const DEFAULT_CATEGORIES = [
  { id: "phones", emoji: "\uD83D\uDCF1", label: "Phones" },
  { id: "wallets", emoji: "\uD83D\uDC5B", label: "Wallets" },
  { id: "keys", emoji: "\uD83D\uDD11", label: "Keys" },
  { id: "bags", emoji: "\uD83C\uDF92", label: "Bags" },
  { id: "electronics", emoji: "\uD83C\uDFA7", label: "Electronics" },
  { id: "jewellery_watches", emoji: "\u231A", label: "Jewellery & Watches" },
  { id: "glasses", emoji: "\uD83D\uDC53", label: "Glasses" },
  { id: "documents_ids", emoji: "\uD83E\uDEAA", label: "Documents & IDs" },
  { id: "clothing", emoji: "\uD83E\uDDE5", label: "Clothing" },
  { id: "toys_kids", emoji: "\uD83E\uDDF8", label: "Toys & Kids" },
  { id: "umbrellas_bottles", emoji: "\u2602\uFE0F", label: "Umbrellas & Bottles" },
  { id: "other", emoji: "\uD83D\uDCE6", label: "Other" },
];

export function storageGet(key, fallback) {
  try {
    const val = window.localStorage.getItem(key);
    return val !== null ? val : fallback;
  } catch (_) {
    return fallback;
  }
}

export function storageSet(key, val) {
  try {
    window.localStorage.setItem(key, val);
  } catch (_) {
    // Ignore storage quota or private-mode restrictions.
  }
}

export function getSavedReports() {
  try {
    return JSON.parse(storageGet("lf_saved_reports", "[]")) || [];
  } catch (_) {
    return [];
  }
}

export function saveReportToDevice(entry) {
  const list = getSavedReports().filter((r) => r.id !== entry.id);
  list.unshift(entry);
  storageSet("lf_saved_reports", JSON.stringify(list));
}

export function removeReportFromDevice(reportId) {
  const list = getSavedReports().filter((r) => r.id !== reportId);
  storageSet("lf_saved_reports", JSON.stringify(list));
}

export async function apiFetch(url, options) {
  let res;
  try {
    res = await fetch(url, options);
  } catch (_) {
    throw new Error("Could not connect to the server. Please check your internet and try again.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401) throw new Error("Please add your report's secret key first.");
    if (res.status === 429) throw new Error("Too many requests right now. Please wait a moment.");
    if (typeof data.detail === "string") throw new Error(data.detail);
    throw new Error("Please check your details and try again.");
  }
  return data;
}

export function timeAgo(isoStr) {
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(isoStr).getTime()) / 1000));
  if (diffSec < 3600) return `${Math.max(1, Math.floor(diffSec / 60))} minutes ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} hours ago`;
  return `${Math.floor(diffSec / 86400)} days ago`;
}
