"use strict";

const MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024;
const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;

const state = {
  csrfToken: "",
  appVersion: "2.6.0",
  email: "",
  provider: "gmail",
  loginProvider: "gmail",
  addAccountProvider: "gmail",
  loginCidMode: "default",
  addCidMode: "default",
  oauthFlow: null,
  downloadDir: "",
  signature: "",
  accounts: [],
  accountColors: [
    "#4f8cff",
    "#8b5cf6",
    "#ec4899",
    "#f59e0b",
    "#10b981",
    "#06b6d4",
    "#ef4444",
    "#6366f1",
    "#14b8a6",
    "#f97316",
    "#84cc16",
    "#a855f7",
  ],
  settings: {
    theme: "dark",
    density: "default",
    reader_font_size: "normal",
    page_size: 30,
    group_by_thread: true,
    auto_mark_read: "immediately",
    after_delete_action: "empty",
    confirm_before_trash: true,
    block_external_images: true,
    notifications_enabled: true,
    notification_sound: true,
    notification_preview: true,
    poll_interval_seconds: 15,
    close_to_tray: true,
    start_minimized: false,
    launch_at_startup: false,
    background_check_all_accounts: true,
    outlook_client_mode: "default",
    has_standard_outlook_client_id: false,
    has_custom_outlook_client_id: false,
    default_download_dir: "",
  },
  settingsEditor: {
    activeTab: "general",
    selectedEmail: "",
    draftsByEmail: new Map(),
  },
  folders: [],
  folderCounts: {},
  currentFolder: "INBOX",
  currentFolderLabel: "Posta in arrivo",
  page: 1,
  pageSize: 30,
  total: 0,
  search: "",
  messages: [],
  checkedUids: new Set(),
  selectedKey: null, // "${folder}::${uid}"
  currentMessage: null,
  threadMessages: [],
  allowImagesForKey: new Set(),
  autoReadTimer: null,
  shownNotificationIds: new Set(),
  composeContext: {
    mode: "new",
    inReplyTo: "",
    references: "",
    draftUid: "",
    forwardFolder: "",
    forwardUid: "",
    forwardAttachments: [],
    dirty: false,
  },
  composeFiles: [],
  eventSource: null,
  groupByThread: true,
  expandedThreads: new Set(),
  notificationsEnabled: false,
  listAbort: null,
  listReqSeq: 0,
  openAbort: null,
  openReqSeq: 0,
  sendersView: {
    active: false,
    folder: "INBOX",
    imapQuery: "",
    filterText: "",
    sortBy: "count_desc",
    data: null,
    cachedFiltered: [],
    renderedCount: 0,
    selectedUids: new Set(),
    expandedSenders: new Set(),
    abort: null,
    reqSeq: 0,
  },
};

const AVATAR_PALETTE = [
  "#4f8cff",
  "#8b5cf6",
  "#ec4899",
  "#f59e0b",
  "#10b981",
  "#06b6d4",
  "#ef4444",
  "#6366f1",
];

function msgKey(folder, uid) {
  return `${folder || state.currentFolder}::${uid}`;
}

function safeColor(candidate, fallbackSeed) {
  if (candidate && HEX_COLOR_RE.test(String(candidate).trim())) {
    return String(candidate).trim();
  }
  return avatarColor(fallbackSeed);
}

function avatarColor(seed) {
  const str = String(seed || "?");
  let hash = 0;
  for (let i = 0; i < str.length; i++) {
    hash = (hash * 31 + str.charCodeAt(i)) >>> 0;
  }
  return AVATAR_PALETTE[hash % AVATAR_PALETTE.length];
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}

function svgIcon(paths, size = 16, fill = "none") {
  return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="${fill}" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
}

const ICONS = {
  // Icone multi-colore fedeli al set di riferimento (bianco --icon-base, azzurro --icon-blue, corallo --icon-coral)
  inbox: svgIcon(
    `<path d="M5.5 7h3.2M15.3 7h3.2M5.5 7 3 13.5V19a1.5 1.5 0 0 0 1.5 1.5h15A1.5 1.5 0 0 0 21 19v-5.5L18.5 7" stroke="var(--icon-base)"></path><path d="M3 13.5h5.5a3.5 3.5 0 0 0 7 0H21" stroke="var(--icon-base)"></path><path d="M12 3.2v8.8m-3.2-3 3.2 3.2 3.2-3.2" stroke="var(--icon-blue)"></path>`,
    17
  ),
  star: svgIcon(
    `<polygon points="12 2.4 15.05 8.55 21.8 9.55 16.9 14.3 18.05 21.05 12 17.85 5.95 21.05 7.1 14.3 2.2 9.55 8.95 8.55 12 2.4" stroke="var(--icon-base)"></polygon>`,
    16
  ),
  starFilled: svgIcon(
    `<polygon points="12 2.4 15.05 8.55 21.8 9.55 16.9 14.3 18.05 21.05 12 17.85 5.95 21.05 7.1 14.3 2.2 9.55 8.95 8.55 12 2.4"></polygon>`,
    15,
    "currentColor"
  ),
  sent: svgIcon(
    `<path d="M21.4 3.4 2.6 10.9l7.1 2.9L21.4 3.4Z" stroke="var(--icon-blue)"></path><path d="M9.7 13.8v5.6l3.5-3.6" stroke="var(--icon-blue)"></path><path d="m9.7 13.8 7.1 5.7L21.4 3.4" stroke="var(--icon-blue)"></path>`,
    17
  ),
  drafts: svgIcon(
    `<path d="M14 3H6a1.5 1.5 0 0 0-1.5 1.5v15A1.5 1.5 0 0 0 6 21h10.5a1.5 1.5 0 0 0 1.5-1.5V14" stroke="var(--icon-base)"></path><path d="M14 3v4h4M14 3l4 4" stroke="var(--icon-base)"></path><path d="M18.8 7.8a1.6 1.6 0 0 1 2.3 2.3L13.5 17.7l-3.2.8.8-3.2 7.7-7.5Z" stroke="var(--icon-blue)"></path>`,
    17
  ),
  all: svgIcon(
    `<path d="M4 9h16v11a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V9Z" stroke="var(--icon-base)"></path><path d="M4 9l2.5-4.5h11L20 9M9.5 12h5" stroke="var(--icon-base)"></path><path d="M12 14.2v4.3m-2.2-2 2.2 2.2 2.2-2.2" stroke="var(--icon-blue)"></path>`,
    17
  ),
  spam: svgIcon(
    `<rect x="2.5" y="5" width="19" height="14" rx="1.8" stroke="var(--icon-base)"></rect><path d="M3 5.8 12 13l9-7.2M3 18.3l5.8-4.8M21 18.3l-5.8-4.8" stroke="var(--icon-base)"></path><path d="M12 6.8v2.6M12 11.2h.01" stroke="var(--icon-coral)" stroke-width="2.2"></path>`,
    17
  ),
  trash: svgIcon(
    `<path d="M4 6.5h16" stroke="var(--icon-blue)"></path><path d="M9.5 6.5V4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2" stroke="var(--icon-blue)"></path><path d="M6 6.5 7.2 20a1.5 1.5 0 0 0 1.5 1.4h6.6a1.5 1.5 0 0 0 1.5-1.4L18 6.5" stroke="var(--icon-blue)"></path><path d="M10 10.5l.4 7M12 10.5v7M14 10.5l-.4 7" stroke="var(--icon-blue)"></path>`,
    17
  ),
  trashSm: svgIcon(
    `<path d="M4 6.5h16"></path><path d="M9.5 6.5V4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2"></path><path d="M6 6.5 7.2 20a1.5 1.5 0 0 0 1.5 1.4h6.6a1.5 1.5 0 0 0 1.5-1.4L18 6.5"></path><path d="M10 10.5l.4 7M12 10.5v7M14 10.5l-.4 7"></path>`,
    14
  ),
  folder: svgIcon(`<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" stroke="var(--icon-base)"></path>`, 16),
  paperclip: svgIcon(`<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"></path>`, 14),
  file: svgIcon(`<path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"></path><polyline points="14 2 14 8 20 8"></polyline>`, 17),
  download: svgIcon(`<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" x2="12" y1="15" y2="3"></line>`, 13),
  eye: svgIcon(`<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"></path><circle cx="12" cy="12" r="3"></circle>`, 13),
  sun: svgIcon(`<circle cx="12" cy="12" r="4"></circle><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"></path>`, 15),
  moon: svgIcon(`<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"></path>`, 15),
  check: svgIcon(`<polyline points="20 6 9 17 4 12"></polyline>`, 14),
  chevronRight: svgIcon(`<path d="m9 18 6-6-6-6"></path>`, 12),
};

const FOLDER_ICON_MAP = {
  "\\Inbox": ICONS.inbox,
  "\\Flagged": ICONS.star,
  "\\Sent": ICONS.sent,
  "\\Drafts": ICONS.drafts,
  "\\All": ICONS.all,
  "\\Junk": ICONS.spam,
  "\\Trash": ICONS.trash,
};

const $ = (id) => document.getElementById(id);

async function api(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && state.csrfToken) {
    headers.set("X-CSRF-Token", state.csrfToken);
  }
  const res = await fetch(url, { ...options, headers });
  let data = null;
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await res.json();
  }
  if (!res.ok) {
    const detail = data?.detail || `Errore HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data;
}

function formatBytes(bytes) {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatAddrList(list) {
  if (!list || !list.length) return "";
  return list
    .map((a) => (a.name && a.name !== a.email ? `${a.name} <${a.email}>` : a.email || a.name))
    .join(", ");
}

function showToast(message, type = "info", action = null) {
  const container = $("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  const span = document.createElement("span");
  span.textContent = message;
  el.appendChild(span);

  if (action) {
    const btn = document.createElement("button");
    btn.className = "btn btn-secondary btn-xs";
    btn.textContent = action.label;
    btn.onclick = () => {
      action.onClick();
      el.remove();
    };
    el.appendChild(btn);
  }

  container.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

/* ==================== CUSTOM MODERN DIALOGS ==================== */

const DIALOG_ICONS = {
  trash: svgIcon(
    `<path d="M4 6.5h16"></path><path d="M9.5 6.5V4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2"></path><path d="M6 6.5 7.2 20a1.5 1.5 0 0 0 1.5 1.4h6.6a1.5 1.5 0 0 0 1.5-1.4L18 6.5"></path><path d="M10 10.5l.4 7M12 10.5v7M14 10.5l-.4 7"></path>`,
    23
  ),
  warning: svgIcon(
    `<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"></path><line x1="12" x2="12" y1="9" y2="13"></line><line x1="12" x2="12.01" y1="17" y2="17"></line>`,
    22
  ),
  logout: svgIcon(
    `<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path><polyline points="16 17 21 12 16 7"></polyline><line x1="21" x2="9" y1="12" y2="12"></line>`,
    22
  ),
  power: svgIcon(
    `<path d="M18.36 6.64a9 9 0 1 1-12.73 0"></path><line x1="12" x2="12" y1="2" y2="12"></line>`,
    22
  ),
  link: svgIcon(
    `<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path>`,
    22
  ),
};

let _activeDialogResolve = null;

function closeAppDialog(confirmed = false) {
  const modal = $("dialog-modal");
  if (!modal || modal.classList.contains("hidden")) return;
  const val = $("dialog-input")?.value || "";
  const chk = Boolean($("dialog-checkbox")?.checked);
  modal.classList.add("hidden");
  const resolver = _activeDialogResolve;
  _activeDialogResolve = null;
  if (resolver) {
    resolver({ confirmed, value: val, checked: chk });
  }
}

function openAppDialog({
  title = "Conferma operazione",
  message = "",
  variant = "primary", // "primary" | "danger" | "warning"
  icon = "warning",
  confirmLabel = "Conferma",
  cancelLabel = "Annulla",
  inputDefault = null,
  inputPlaceholder = "",
  checkboxLabel = null,
  checkboxDefault = false,
} = {}) {
  if (_activeDialogResolve) {
    closeAppDialog(false);
  }

  const modal = $("dialog-modal");
  const iconBox = $("dialog-icon");
  const titleEl = $("dialog-title");
  const msgEl = $("dialog-message");
  const inputWrap = $("dialog-input-wrap");
  const inputEl = $("dialog-input");
  const cbWrap = $("dialog-checkbox-wrap");
  const cbEl = $("dialog-checkbox");
  const cbLabelEl = $("dialog-checkbox-label");
  const cancelBtn = $("dialog-cancel-btn");
  const confirmBtn = $("dialog-confirm-btn");

  iconBox.className = `dialog-icon-badge ${variant === "danger" ? "danger" : variant === "warning" ? "warning" : ""}`;
  iconBox.innerHTML = DIALOG_ICONS[icon] || DIALOG_ICONS.warning;

  titleEl.textContent = title;
  msgEl.textContent = message;

  if (inputDefault !== null) {
    inputWrap.classList.remove("hidden");
    inputEl.value = inputDefault;
    inputEl.placeholder = inputPlaceholder || "";
  } else {
    inputWrap.classList.add("hidden");
    inputEl.value = "";
  }

  if (checkboxLabel) {
    cbWrap.classList.remove("hidden");
    cbEl.checked = Boolean(checkboxDefault);
    cbLabelEl.textContent = checkboxLabel;
  } else {
    cbWrap.classList.add("hidden");
    cbEl.checked = false;
  }

  cancelBtn.textContent = cancelLabel;
  confirmBtn.textContent = confirmLabel;
  confirmBtn.className = `btn ${variant === "danger" ? "btn-danger-solid" : "btn-primary"}`;

  cancelBtn.onclick = () => closeAppDialog(false);
  confirmBtn.onclick = () => closeAppDialog(true);
  modal.onclick = (ev) => {
    if (ev.target === modal) closeAppDialog(false);
  };
  inputEl.onkeydown = (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      closeAppDialog(true);
    }
  };

  modal.classList.remove("hidden");
  setTimeout(() => {
    if (inputDefault !== null) {
      inputEl.focus();
      inputEl.select();
    } else {
      confirmBtn.focus();
    }
  }, 15);

  return new Promise((resolve) => {
    _activeDialogResolve = resolve;
  });
}

async function showConfirmDialog(opts) {
  const res = await openAppDialog(opts);
  return res.confirmed;
}

async function showPromptDialog(opts) {
  const res = await openAppDialog(opts);
  return res.confirmed ? res.value : null;
}

function resolveEffectiveTheme(pref) {
  if (pref === "system") {
    const prefersLight = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches;
    return prefersLight ? "light" : "dark";
  }
  return pref === "light" ? "light" : "dark";
}

function setTheme(themePref) {
  const pref = ["dark", "light", "system"].includes(themePref) ? themePref : "dark";
  state.settings.theme = pref;
  const effective = resolveEffectiveTheme(pref);
  document.documentElement.setAttribute("data-theme", effective);
  localStorage.setItem("triagemail_theme", pref);
  const wrap = $("theme-icon-wrap");
  if (wrap) {
    wrap.innerHTML = effective === "dark" ? ICONS.sun : ICONS.moon;
  }
}

async function toggleTheme() {
  const currentEffective = document.documentElement.getAttribute("data-theme") || "dark";
  const next = currentEffective === "dark" ? "light" : "dark";
  setTheme(next);
  try {
    await api("/api/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ theme: next }),
    });
  } catch (_err) {}
}

function syncNativeHostCloseToTray(flag) {
  if (isNativeDesktopHost()) {
    try {
      window.chrome.webview.postMessage(`SET_CLOSE_TO_TRAY|${Boolean(flag)}`);
    } catch (_err) {}
  }
}

function applyAppSettingsToState(newSettings, { reloadIfNeeded = false } = {}) {
  if (!newSettings || typeof newSettings !== "object") return;
  const prevPageSize = state.pageSize;
  const prevThread = state.groupByThread;
  const prevBlockImg = state.settings.block_external_images;
  const prevPoll = state.settings.poll_interval_seconds;

  state.settings = { ...state.settings, ...newSettings };

  setTheme(state.settings.theme || "dark");
  document.documentElement.setAttribute("data-density", state.settings.density || "default");
  document.documentElement.setAttribute("data-reader-font", state.settings.reader_font_size || "normal");

  state.pageSize = Number(state.settings.page_size) || 30;
  state.groupByThread = Boolean(state.settings.group_by_thread);
  localStorage.setItem("triagemail_group_threads", String(state.groupByThread));
  updateThreadToggleButton();

  state.notificationsEnabled = Boolean(state.settings.notifications_enabled);
  localStorage.setItem("triagemail_notif", String(state.notificationsEnabled));
  updateNotificationsButton();
  syncNativeHostCloseToTray(state.settings.close_to_tray);
  syncOutlookClientIdInputs();

  if (reloadIfNeeded && state.email) {
    if (prevPageSize !== state.pageSize || prevThread !== state.groupByThread) {
      state.page = 1;
      loadMessages();
    }
    if (prevBlockImg !== state.settings.block_external_images && state.currentMessage) {
      openMessage(state.currentMessage.uid, state.currentMessage.folder, state.currentMessage.thread_id);
    } else if (state.currentMessage) {
      renderMessageReader(state.currentMessage);
    }
    if (prevPoll !== state.settings.poll_interval_seconds) {
      startRealtimeUpdates(state.currentFolder);
    }
  }
}

function playNotificationChime() {
  if (!state.settings.notification_sound) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const now = ctx.currentTime;
    const notes = [587.33, 880]; // D5 -> A5
    notes.forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + i * 0.11);
      gain.gain.setValueAtTime(0.0001, now + i * 0.11);
      gain.gain.exponentialRampToValueAtTime(0.075, now + i * 0.11 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.11 + 0.24);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + i * 0.11);
      osc.stop(now + i * 0.11 + 0.25);
    });
    setTimeout(() => ctx.close().catch(() => {}), 700);
  } catch (_err) {}
}

/* ==================== DESKTOP NOTIFICATIONS (WINDOWS NATIVE) ==================== */

function isNativeDesktopHost() {
  return Boolean(window.chrome && window.chrome.webview && typeof window.chrome.webview.postMessage === "function");
}

function initNativeHostBridge() {
  if (!isNativeDesktopHost()) return;
  window.chrome.webview.addEventListener("message", (ev) => {
    const msg = typeof ev.data === "string" ? ev.data : "";
    if (!msg) return;
    if (msg === "OPEN_SETTINGS") {
      openSettingsModal("general");
    } else if (msg === "REFRESH_MAIL") {
      if (state.email) {
        loadMessages();
        refreshFolderCounts();
      }
    } else if (msg.startsWith("SWITCH_ACCOUNT|")) {
      const targetEmail = msg.slice("SWITCH_ACCOUNT|".length).trim();
      if (targetEmail && targetEmail.toLowerCase() !== (state.email || "").toLowerCase()) {
        switchAccount(targetEmail);
      }
    }
  });
}

function updateNotificationsButton() {
  const btn = $("btn-notifications");
  if (!btn) return;
  const active = isNativeDesktopHost()
    ? Boolean(state.notificationsEnabled)
    : "Notification" in window && Notification.permission === "granted" && state.notificationsEnabled;
  btn.classList.toggle("active", active);
  btn.title = active
    ? "Notifiche desktop di Windows attive (clicca per disattivare)"
    : "Attiva notifiche desktop di Windows per nuove email";
}

async function toggleDesktopNotifications() {
  let nextVal = !state.notificationsEnabled;
  if (!isNativeDesktopHost()) {
    if (!("Notification" in window)) {
      showToast("Notifiche di sistema non disponibili in questo ambiente.", "error");
      return;
    }
    if (Notification.permission === "default") {
      const perm = await Notification.requestPermission();
      if (perm !== "granted") {
        showToast("Permesso notifiche non concesso.", "error");
        return;
      }
      nextVal = true;
    } else if (Notification.permission === "denied") {
      showToast("Le notifiche risultano disabilitate nelle impostazioni di sistema.", "error");
      return;
    }
  }

  state.notificationsEnabled = nextVal;
  state.settings.notifications_enabled = nextVal;
  localStorage.setItem("triagemail_notif", String(nextVal));
  updateNotificationsButton();
  try {
    await api("/api/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ notifications_enabled: nextVal }),
    });
  } catch (_err) {}

  showToast(
    nextVal ? "Notifiche desktop attivate" : "Notifiche desktop disattivate",
    nextVal ? "success" : "info"
  );
  if (nextVal) {
    fireDesktopNotification("TriageMail", "Notifiche attive! Riceverai avvisi anche con l'app chiusa in background.");
  }
}

function fireDesktopNotification(title, body, notifId = "", accountEmail = "") {
  if (!state.notificationsEnabled) return;
  const safeTitle = String(title || "TriageMail").replace(/\|/g, "·");
  const safeBody = String(body || "").replace(/\|/g, "·");
  if (isNativeDesktopHost()) {
    try {
      if (notifId) {
        window.chrome.webview.postMessage(`NOTIFYID|${notifId}|${accountEmail || ""}|${safeTitle}|${safeBody}`);
      } else {
        window.chrome.webview.postMessage(`NOTIFY|${safeTitle}|${safeBody}`);
      }
      return;
    } catch (_err) {}
  }
  if ("Notification" in window && Notification.permission === "granted") {
    try {
      const n = new Notification(safeTitle, { body: safeBody });
      n.onclick = () => {
        window.focus();
        if (accountEmail && accountEmail.toLowerCase() !== (state.email || "").toLowerCase()) {
          switchAccount(accountEmail);
        }
      };
    } catch (_err) {}
  }
}

function handleIncomingMailNotification(notif) {
  if (!notif || !notif.id) return;
  if (state.shownNotificationIds.has(notif.id)) return;
  state.shownNotificationIds.add(notif.id);
  if (state.shownNotificationIds.size > 200) {
    const first = state.shownNotificationIds.values().next().value;
    state.shownNotificationIds.delete(first);
  }

  if (!state.notificationsEnabled && !notif.is_test) return;

  playNotificationChime();
  const isOtherAccount =
    notif.email && state.email && notif.email.toLowerCase() !== state.email.toLowerCase();
  const toastAction = isOtherAccount
    ? {
        label: `Apri ${notif.account_label || notif.email}`,
        onClick: () => switchAccount(notif.email),
      }
    : null;

  showToast(`${notif.title}: ${notif.body}`, "success", toastAction);
  fireDesktopNotification(notif.title, notif.body, notif.id, notif.email || "");
}

/* ==================== RESIZABLE PANES ==================== */

function initResizablePanes() {
  const root = document.documentElement;
  const savedSidebar = Number(localStorage.getItem("triagemail_sidebar_w") || localStorage.getItem("gmail_sidebar_w"));
  const savedList = Number(localStorage.getItem("triagemail_list_w") || localStorage.getItem("gmail_list_w"));
  if (savedSidebar >= 185 && savedSidebar <= 420) {
    root.style.setProperty("--sidebar-width", `${savedSidebar}px`);
  }
  if (savedList >= 260 && savedList <= 680) {
    root.style.setProperty("--list-width", `${savedList}px`);
  }

  function attachResizer(resizerEl, cssVar, minW, maxW, storageKey, getOriginX) {
    if (!resizerEl) return;
    resizerEl.addEventListener("mousedown", (e) => {
      e.preventDefault();
      document.body.classList.add("resizing");
      resizerEl.classList.add("active");

      const onMove = (ev) => {
        const origin = getOriginX();
        const nextW = Math.min(maxW, Math.max(minW, ev.clientX - origin));
        root.style.setProperty(cssVar, `${nextW}px`);
        localStorage.setItem(storageKey, String(Math.round(nextW)));
      };

      const onUp = () => {
        document.body.classList.remove("resizing");
        resizerEl.classList.remove("active");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };

      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }

  attachResizer($("resizer-sidebar"), "--sidebar-width", 185, 420, "triagemail_sidebar_w", () => 0);
  attachResizer(
    $("resizer-list"),
    "--list-width",
    260,
    680,
    "triagemail_list_w",
    () => $("list-pane").getBoundingClientRect().left
  );
}

/* ==================== AUTH & MULTI-ACCOUNT ==================== */

function pickNextUnusedColor() {
  const used = new Set((state.accounts || []).map((a) => String(a.color || "").toLowerCase()));
  for (const c of state.accountColors) {
    if (!used.has(c.toLowerCase())) return c;
  }
  return state.accountColors[0] || "#4f8cff";
}

function syncOutlookClientIdInputs() {
  const hasCustom = Boolean(state.settings.has_custom_outlook_client_id);
  const placeholderText = hasCustom
    ? "•••••••••••••••••••••••• (già salvato e cifrato)"
    : "Inserisci Client ID personalizzato...";

  for (const id of ["login-outlook-client-id", "add-acc-outlook-client-id", "cfg-custom-cid-input"]) {
    const inp = $(id);
    if (inp) {
      inp.value = "";
      inp.placeholder = placeholderText;
    }
  }

  const mode = state.settings.outlook_client_mode === "custom" ? "custom" : "default";
  setCidModeUI("login", mode);
  setCidModeUI("add", mode);
}

function setCidModeUI(context, mode) {
  const cleanMode = mode === "custom" ? "custom" : "default";
  const hasSavedCustom = Boolean(state.settings.has_custom_outlook_client_id);
  if (context === "login") {
    state.loginCidMode = cleanMode;
    document.querySelectorAll("[data-login-cid-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.loginCidMode === cleanMode);
    });
    $("login-cid-default-hint")?.classList.toggle("hidden", cleanMode === "custom");
    const inp = $("login-outlook-client-id");
    if (inp) {
      inp.classList.toggle("hidden", cleanMode !== "custom");
      inp.required = state.loginProvider === "outlook" && cleanMode === "custom" && !hasSavedCustom;
    }
  } else {
    state.addCidMode = cleanMode;
    document.querySelectorAll("[data-add-cid-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.addCidMode === cleanMode);
    });
    $("add-acc-cid-default-hint")?.classList.toggle("hidden", cleanMode === "custom");
    const inp = $("add-acc-outlook-client-id");
    if (inp) {
      inp.classList.toggle("hidden", cleanMode !== "custom");
      inp.required = state.addAccountProvider === "outlook" && cleanMode === "custom" && !hasSavedCustom;
    }
  }
}

async function initApp() {
  setTheme(localStorage.getItem("triagemail_theme") || localStorage.getItem("gmail_desktop_theme") || "dark");
  initResizablePanes();
  initNativeHostBridge();

  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
      if (state.settings.theme === "system") {
        setTheme("system");
      }
    });
  }

  try {
    const status = await api("/api/status");
    state.csrfToken = status.csrf_token || "";
    state.appVersion = status.version || state.appVersion;
    state.provider = status.provider || "gmail";
    state.downloadDir = status.download_dir || "";
    state.signature = status.signature || "";
    state.accounts = status.accounts || [];
    if (Array.isArray(status.account_colors) && status.account_colors.length) {
      state.accountColors = status.account_colors;
    }
    if (status.settings) {
      applyAppSettingsToState(status.settings, { reloadIfNeeded: false });
    }

    $("login-download-dir").value = state.downloadDir;
    $("add-acc-download-dir").value = state.downloadDir;
    if ($("login-color-picker")) $("login-color-picker").value = pickNextUnusedColor();
    syncOutlookClientIdInputs();

    renderQuickLoginAccounts();

    if (status.saved_email) {
      $("login-email").value = status.saved_email;
      const detected = detectProviderFromEmail(status.saved_email);
      if (detected) setLoginProvider(detected);
    }

    if (status.connected) {
      enterMainApp(status.email, status.folders, status.accounts, status.signature);
      return;
    }

    if (status.has_saved_credentials) {
      $("login-submit").disabled = true;
      $("login-submit").textContent = "Connessione automatica...";
      try {
        const res = await api("/api/auto-login", { method: "POST" });
        state.downloadDir = res.download_dir || state.downloadDir;
        enterMainApp(res.email, res.folders, res.accounts, res.signature);
        return;
      } catch (_err) {
        $("login-submit").disabled = false;
        $("login-submit").textContent = "Accedi";
      }
    }
  } catch (err) {
    showToast(`Errore di inizializzazione: ${err.message}`, "error");
  }
}

function renderQuickLoginAccounts() {
  const box = $("saved-accounts-quick");
  const list = $("saved-accounts-quick-list");
  list.innerHTML = "";
  if (!state.accounts.length) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");

  for (const acc of state.accounts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "quick-acc-btn";

    const av = document.createElement("div");
    av.className = "acc-avatar sm";
    av.style.background = safeColor(acc.color, acc.email);
    av.textContent = (acc.label || acc.email || "?")[0].toUpperCase();

    const info = document.createElement("div");
    info.className = "acc-info";
    const lbl = document.createElement("span");
    lbl.className = "acc-label";
    lbl.textContent = acc.label || acc.email;
    const em = document.createElement("span");
    em.className = "acc-email";
    em.textContent = acc.email;

    info.appendChild(lbl);
    info.appendChild(em);
    btn.appendChild(av);
    btn.appendChild(info);

    btn.onclick = () => switchAccount(acc.email);
    list.appendChild(btn);
  }
}

function enterMainApp(email, folders, accounts, signature = "") {
  state.email = email;
  state.folders = folders || [];
  state.signature = signature || "";
  if (accounts) state.accounts = accounts;

  renderAccountSwitcher();
  populateMoveDropdowns();
  populateSendersFolderSelect();
  $("login-view").classList.add("hidden");
  $("app-view").classList.remove("hidden");

  renderFolders();
  refreshFolderCounts();
  selectFolder("INBOX", "Posta in arrivo");
}

function renderAccountSwitcher() {
  const active =
    state.accounts.find((a) => a.email.toLowerCase() === state.email.toLowerCase()) || {
      email: state.email,
      label: state.email.split("@")[0] || "Account",
      color: avatarColor(state.email),
    };

  const activeColor = safeColor(active.color, active.email);
  document.documentElement.style.setProperty("--active-acc-color", activeColor);

  const av = $("active-account-avatar");
  av.textContent = (active.label || active.email || "?")[0].toUpperCase();
  av.style.background = activeColor;
  $("active-account-label").textContent = active.label || active.email;
  $("active-account-email").textContent = active.email;

  const menuList = $("account-menu-list");
  menuList.innerHTML = "";

  const listToRender = state.accounts.length ? state.accounts : [active];
  for (const acc of listToRender) {
    const isCurrent = acc.email.toLowerCase() === state.email.toLowerCase();
    const row = document.createElement("div");
    row.className = "account-menu-row";

    const item = document.createElement("button");
    item.type = "button";
    item.className = `account-menu-item ${isCurrent ? "active" : ""}`;

    const itemAv = document.createElement("div");
    itemAv.className = "acc-avatar sm";
    itemAv.style.background = safeColor(acc.color, acc.email);
    itemAv.textContent = (acc.label || acc.email || "?")[0].toUpperCase();

    const info = document.createElement("div");
    info.className = "acc-info";
    const lbl = document.createElement("span");
    lbl.className = "acc-label";
    lbl.textContent = acc.label || acc.email;
    const em = document.createElement("span");
    em.className = "acc-email";
    em.textContent = acc.email;
    info.appendChild(lbl);
    info.appendChild(em);

    item.appendChild(itemAv);
    item.appendChild(info);
    if (isCurrent) {
      const ck = document.createElement("span");
      ck.style.color = "var(--primary)";
      ck.style.display = "inline-flex";
      ck.innerHTML = ICONS.check;
      item.appendChild(ck);
    }

    item.onclick = () => {
      closeAccountMenu();
      if (!isCurrent) switchAccount(acc.email);
    };
    row.appendChild(item);

    if (state.accounts.some((a) => a.email.toLowerCase() === acc.email.toLowerCase())) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "account-remove-btn";
      delBtn.title = "Rimuovi account salvato";
      delBtn.innerHTML = ICONS.trashSm;
      delBtn.onclick = (ev) => {
        ev.stopPropagation();
        deleteSavedAccount(acc.email);
      };
      row.appendChild(delBtn);
    }

    menuList.appendChild(row);
  }
}

function toggleAccountMenu() {
  $("account-menu").classList.toggle("hidden");
}

function closeAccountMenu() {
  $("account-menu").classList.add("hidden");
}

async function switchAccount(email) {
  stopRealtimeUpdates();
  showToast(`Cambio account verso ${email}...`, "info");
  try {
    const res = await api("/api/accounts/switch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    state.downloadDir = res.download_dir || state.downloadDir;
    enterMainApp(res.email, res.folders, res.accounts, res.signature);
    showToast(`Connesso come ${res.email}`, "success");
  } catch (err) {
    showToast(`Errore cambio account: ${err.message}`, "error");
    if (state.email) startRealtimeUpdates(state.currentFolder);
  }
}

async function deleteSavedAccount(email) {
  const ok = await showConfirmDialog({
    title: "Rimuovi account salvato",
    message: `Vuoi rimuovere l'account ${email} dalle credenziali salvate su questo PC?`,
    variant: "danger",
    icon: "trash",
    confirmLabel: "Rimuovi account",
    cancelLabel: "Annulla",
  });
  if (!ok) return;
  try {
    const res = await api(`/api/accounts/${encodeURIComponent(email)}`, { method: "DELETE" });
    state.accounts = res.accounts || [];
    if (res.disconnected) {
      stopRealtimeUpdates();
      if (state.accounts.length) {
        await switchAccount(state.accounts[0].email);
      } else {
        state.email = "";
        $("app-view").classList.add("hidden");
        $("login-view").classList.remove("hidden");
        renderQuickLoginAccounts();
      }
    } else {
      renderAccountSwitcher();
    }
    showToast(`Account ${email} rimosso`, "success");
  } catch (err) {
    showToast(`Errore rimozione account: ${err.message}`, "error");
  }
}

/* ==================== GENERAL & ACCOUNT SETTINGS PANEL ==================== */

function switchSettingsTab(tabName) {
  const nextTab = ["general", "mail", "notifications", "accounts", "microsoft"].includes(tabName)
    ? tabName
    : "general";
  state.settingsEditor.activeTab = nextTab;

  document.querySelectorAll("[data-settings-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.settingsTab === nextTab);
  });
  document.querySelectorAll("[data-settings-pane]").forEach((pane) => {
    const match = pane.dataset.settingsPane === nextTab;
    pane.classList.toggle("hidden", !match);
    pane.classList.toggle("active", match);
  });
}

function syncMicrosoftSettingsRadioCards() {
  const isCustom = $("cfg-cid-mode-custom")?.checked;
  $("card-cid-default")?.classList.toggle("selected", !isCustom);
  $("card-cid-custom")?.classList.toggle("selected", Boolean(isCustom));
  $("cfg-custom-cid-wrap")?.classList.toggle("hidden", !isCustom);
}

function flushCurrentAccountEditorDraft() {
  const selEmail = state.settingsEditor.selectedEmail;
  if (!selEmail) return;
  const draft = state.settingsEditor.draftsByEmail.get(selEmail.toLowerCase());
  if (!draft) return;
  draft.label = $("settings-label").value.trim() || draft.email.split("@")[0];
  draft.download_dir = $("settings-download-dir").value.trim() || state.downloadDir;
  draft.signature = $("settings-signature").value;
}

function renderSettingsAccountSwatches(currentColor) {
  const box = $("settings-color-swatches");
  if (!box) return;
  box.innerHTML = "";
  const normCurrent = String(currentColor || "").toLowerCase();

  for (const hex of state.accountColors) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `color-swatch-btn ${hex.toLowerCase() === normCurrent ? "active" : ""}`;
    btn.style.background = hex;
    btn.title = hex;
    btn.onclick = () => selectAccountEditorColor(hex);
    box.appendChild(btn);
  }
  if ($("settings-custom-color") && HEX_COLOR_RE.test(normCurrent)) {
    $("settings-custom-color").value = normCurrent;
  }
}

function selectAccountEditorColor(hexColor) {
  const clean = safeColor(hexColor, state.settingsEditor.selectedEmail);
  const selEmail = state.settingsEditor.selectedEmail;
  if (!selEmail) return;
  const draft = state.settingsEditor.draftsByEmail.get(selEmail.toLowerCase());
  if (!draft) return;
  draft.color = clean;
  $("settings-acc-avatar-preview").style.background = clean;
  renderSettingsAccountSwatches(clean);
  renderSettingsAccountPills();
}

function selectSettingsAccountForEdit(email) {
  flushCurrentAccountEditorDraft();
  const draft = state.settingsEditor.draftsByEmail.get(String(email || "").toLowerCase());
  if (!draft) return;
  state.settingsEditor.selectedEmail = draft.email;

  $("settings-acc-avatar-preview").textContent = (draft.label || draft.email || "?")[0].toUpperCase();
  $("settings-acc-avatar-preview").style.background = draft.color;
  $("settings-acc-email-display").textContent = draft.email;
  $("settings-acc-provider-badge").textContent =
    draft.provider === "outlook" ? "Microsoft Outlook / Live (OAuth2)" : "Google Gmail (App Password)";

  $("settings-label").value = draft.label || "";
  $("settings-download-dir").value = draft.download_dir || state.downloadDir || "";
  $("settings-signature").value = draft.signature || "";
  renderSettingsAccountSwatches(draft.color);
  renderSettingsAccountPills();
}

function renderSettingsAccountPills() {
  const pillsBox = $("settings-accounts-pills");
  const emptyBox = $("settings-accounts-empty");
  const editorBox = $("settings-account-editor");
  if (!pillsBox) return;

  pillsBox.innerHTML = "";
  const drafts = Array.from(state.settingsEditor.draftsByEmail.values());
  if (!drafts.length) {
    emptyBox.classList.remove("hidden");
    editorBox.classList.add("hidden");
    return;
  }

  emptyBox.classList.add("hidden");
  editorBox.classList.remove("hidden");

  for (const d of drafts) {
    const btn = document.createElement("button");
    btn.type = "button";
    const isSel = d.email.toLowerCase() === (state.settingsEditor.selectedEmail || "").toLowerCase();
    btn.className = `settings-acc-pill ${isSel ? "active" : ""}`;

    const dot = document.createElement("span");
    dot.className = "settings-acc-pill-dot";
    dot.style.background = d.color;

    const txt = document.createElement("span");
    txt.textContent = d.label ? `${d.label} (${d.email})` : d.email;

    btn.appendChild(dot);
    btn.appendChild(txt);
    btn.onclick = () => selectSettingsAccountForEdit(d.email);
    pillsBox.appendChild(btn);
  }
}

function updateCacheStatsDisplay(cache) {
  if (!cache) return;
  $("cfg-cache-stats-title").textContent = `Cache SQLite locale (${formatBytes(cache.db_size_bytes || 0)})`;
  $("cfg-cache-stats-sub").textContent = `${cache.cached_messages || 0} email salvate in cache veloce · ${cache.contacts_count || 0} contatti appresi in rubrica`;
}

async function openSettingsModal(initialTab = "general") {
  const tab = typeof initialTab === "string" ? initialTab : "general";
  closeAccountMenu();
  $("settings-error").classList.add("hidden");
  switchSettingsTab(tab);

  try {
    const data = await api("/api/settings");
    if (data.version) state.appVersion = data.version;
    if (Array.isArray(data.account_colors) && data.account_colors.length) {
      state.accountColors = data.account_colors;
    }
    if (data.settings) {
      applyAppSettingsToState(data.settings, { reloadIfNeeded: false });
    }
    if (Array.isArray(data.accounts)) {
      state.accounts = data.accounts;
    }
    if (data.cache) {
      updateCacheStatsDisplay(data.cache);
    }
  } catch (_err) {}

  const s = state.settings;
  $("cfg-theme").value = s.theme || "dark";
  $("cfg-density").value = s.density || "default";
  $("cfg-reader-font-size").value = s.reader_font_size || "normal";
  $("cfg-page-size").value = String(s.page_size || 30);
  $("cfg-launch-at-startup").checked = Boolean(s.launch_at_startup);
  $("cfg-start-minimized").checked = Boolean(s.start_minimized);

  $("cfg-group-by-thread").checked = Boolean(s.group_by_thread);
  $("cfg-auto-mark-read").value = s.auto_mark_read || "immediately";
  $("cfg-after-delete-action").value = s.after_delete_action || "empty";
  $("cfg-confirm-before-trash").checked = Boolean(s.confirm_before_trash);
  $("cfg-block-external-images").checked = Boolean(s.block_external_images);
  $("cfg-default-download-dir").value = s.default_download_dir || state.downloadDir || "";

  $("cfg-close-to-tray").checked = Boolean(s.close_to_tray);
  $("cfg-notifications-enabled").checked = Boolean(s.notifications_enabled);
  $("cfg-bg-all-accounts").checked = Boolean(s.background_check_all_accounts);
  $("cfg-notification-preview").checked = Boolean(s.notification_preview);
  $("cfg-notification-sound").checked = Boolean(s.notification_sound);
  $("cfg-poll-interval").value = String(s.poll_interval_seconds || 15);

  const isCustomCid = s.outlook_client_mode === "custom";
  $("cfg-cid-mode-default").checked = !isCustomCid;
  $("cfg-cid-mode-custom").checked = isCustomCid;
  $("cfg-custom-cid-input").value = "";
  $("cfg-custom-cid-input").placeholder = s.has_custom_outlook_client_id
    ? "•••••••••••••••••••••••• (già salvato e cifrato — scrivi per sostituire)"
    : "Inserisci Client ID Microsoft personalizzato...";
  if ($("cfg-std-cid-status")) {
    $("cfg-std-cid-status").textContent = s.has_standard_outlook_client_id
      ? "Nascosto · Cifrato DPAPI"
      : "Non ancora registrato su questo PC";
  }
  syncMicrosoftSettingsRadioCards();

  $("settings-version-label").textContent = `TriageMail v${state.appVersion} · Cifratura locale DPAPI`;

  const draftsMap = new Map();
  const sourceList = state.accounts.length
    ? state.accounts
    : state.email
      ? [
          {
            email: state.email,
            provider: state.provider,
            label: state.email.split("@")[0],
            color: avatarColor(state.email),
            download_dir: state.downloadDir,
            signature: state.signature,
          },
        ]
      : [];

  for (const acc of sourceList) {
    draftsMap.set(acc.email.toLowerCase(), {
      email: acc.email,
      provider: acc.provider || "gmail",
      label: acc.label || acc.email.split("@")[0],
      color: safeColor(acc.color, acc.email),
      download_dir: acc.download_dir || state.downloadDir || "",
      signature: acc.signature || "",
    });
  }
  state.settingsEditor.draftsByEmail = draftsMap;
  state.settingsEditor.selectedEmail = "";

  const preferredEmail =
    (state.email && draftsMap.has(state.email.toLowerCase()) ? state.email : null) ||
    (sourceList[0]?.email ?? "");
  if (preferredEmail) {
    selectSettingsAccountForEdit(preferredEmail);
  } else {
    renderSettingsAccountPills();
  }

  $("settings-modal").classList.remove("hidden");
}

function closeSettingsModal() {
  $("settings-modal").classList.add("hidden");
}

async function handleSettingsSubmit(e) {
  e.preventDefault();
  flushCurrentAccountEditorDraft();

  const errBox = $("settings-error");
  errBox.classList.add("hidden");
  const btn = $("settings-submit");
  btn.disabled = true;

  const cidMode = $("cfg-cid-mode-custom").checked ? "custom" : "default";
  const customCid = $("cfg-custom-cid-input").value.trim();
  if (cidMode === "custom" && !customCid && !state.settings.has_custom_outlook_client_id) {
    switchSettingsTab("microsoft");
    errBox.textContent = "Inserisci il tuo Client ID Microsoft personalizzato oppure seleziona il Client ID standard integrato.";
    errBox.classList.remove("hidden");
    btn.disabled = false;
    return;
  }

  try {
    const settingsPayload = {
      theme: $("cfg-theme").value,
      density: $("cfg-density").value,
      reader_font_size: $("cfg-reader-font-size").value,
      page_size: Number($("cfg-page-size").value) || 30,
      launch_at_startup: $("cfg-launch-at-startup").checked,
      start_minimized: $("cfg-start-minimized").checked,
      group_by_thread: $("cfg-group-by-thread").checked,
      auto_mark_read: $("cfg-auto-mark-read").value,
      after_delete_action: $("cfg-after-delete-action").value,
      confirm_before_trash: $("cfg-confirm-before-trash").checked,
      block_external_images: $("cfg-block-external-images").checked,
      default_download_dir: $("cfg-default-download-dir").value.trim(),
      close_to_tray: $("cfg-close-to-tray").checked,
      notifications_enabled: $("cfg-notifications-enabled").checked,
      background_check_all_accounts: $("cfg-bg-all-accounts").checked,
      notification_preview: $("cfg-notification-preview").checked,
      notification_sound: $("cfg-notification-sound").checked,
      poll_interval_seconds: Number($("cfg-poll-interval").value) || 15,
      outlook_client_mode: cidMode,
      outlook_custom_client_id: customCid,
    };

    const savedApp = await api("/api/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settingsPayload),
    });

    let latestAccounts = savedApp.accounts || state.accounts;
    for (const draft of state.settingsEditor.draftsByEmail.values()) {
      const canSaveAcc =
        state.accounts.some((a) => a.email.toLowerCase() === draft.email.toLowerCase()) ||
        (state.email && state.email.toLowerCase() === draft.email.toLowerCase());
      if (!canSaveAcc) continue;

      const accRes = await api("/api/accounts/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: draft.email,
          label: draft.label,
          color: draft.color,
          download_dir: draft.download_dir,
          signature: draft.signature,
        }),
      });
      if (accRes.accounts) latestAccounts = accRes.accounts;
      if (state.email && draft.email.toLowerCase() === state.email.toLowerCase()) {
        state.downloadDir = accRes.download_dir || draft.download_dir;
        state.signature = accRes.signature ?? draft.signature;
      }
    }

    state.accounts = latestAccounts;
    applyAppSettingsToState(savedApp.settings, { reloadIfNeeded: true });
    if (state.email) {
      renderAccountSwitcher();
    } else {
      renderQuickLoginAccounts();
    }

    closeSettingsModal();
    showToast("Impostazioni salvate con successo!", "success");
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
}

async function handleClearLocalCache(target) {
  const isContacts = target === "contacts";
  const ok = await showConfirmDialog({
    title: isContacts ? "Azzera suggerimenti contatti" : "Svuota cache email locale",
    message: isContacts
      ? "Vuoi cancellare i suggerimenti di autocompletamento appresi localmente? Le tue email sui server IMAP non verranno toccate."
      : "Vuoi svuotare la cache locale di apertura rapida? Le email sul tuo account rimarranno intatte e verranno ricaricate al bisogno.",
    variant: isContacts ? "warning" : "primary",
    icon: "warning",
    confirmLabel: isContacts ? "Azzera contatti" : "Svuota cache",
    cancelLabel: "Annulla",
  });
  if (!ok) return;
  try {
    const res = await api("/api/cache/clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target }),
    });
    if (res.cache) updateCacheStatsDisplay(res.cache);
    showToast(
      isContacts ? "Rubrica suggerimenti contatti azzerata" : "Cache locale messaggi svuotata",
      "success"
    );
  } catch (err) {
    showToast(`Errore pulizia cache: ${err.message}`, "error");
  }
}

async function handleSendTestNotification() {
  try {
    const res = await api("/api/notifications/test", { method: "POST" });
    if (res.notification) {
      const prevEnabled = state.notificationsEnabled;
      state.notificationsEnabled = true;
      handleIncomingMailNotification(res.notification);
      state.notificationsEnabled = prevEnabled;
    }
  } catch (err) {
    showToast(`Impossibile inviare notifica di prova: ${err.message}`, "error");
  }
}

/* ==================== ADD ACCOUNT & LOGIN / LOGOUT / SHUTDOWN ==================== */

function detectProviderFromEmail(email) {
  const clean = String(email || "").trim().toLowerCase();
  const atIdx = clean.lastIndexOf("@");
  if (atIdx < 0) return null;
  const domain = clean.slice(atIdx + 1);
  if (
    domain === "msn.com" ||
    domain.startsWith("outlook.") ||
    domain.startsWith("live.") ||
    domain.startsWith("hotmail.")
  ) {
    return "outlook";
  }
  if (domain === "gmail.com" || domain === "googlemail.com") {
    return "gmail";
  }
  return null;
}

function setLoginProvider(provider) {
  const next = provider === "outlook" ? "outlook" : "gmail";
  state.loginProvider = next;
  document.querySelectorAll("[data-login-provider]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.loginProvider === next);
  });
  const isOutlook = next === "outlook";
  $("login-password-group").classList.toggle("hidden", isOutlook);
  $("login-password").required = !isOutlook;
  $("login-outlook-group").classList.toggle("hidden", !isOutlook);
  $("login-outlook-client-id").required =
    isOutlook && state.loginCidMode === "custom" && !state.settings.has_custom_outlook_client_id;
  $("login-help-gmail").classList.toggle("hidden", isOutlook);
  $("login-help-outlook").classList.toggle("hidden", !isOutlook);
  $("login-email").placeholder = isOutlook ? "nome@outlook.com / @live.it" : "nome@gmail.com";
  if (!state.oauthFlow || state.oauthFlow.context !== "login") {
    $("login-submit").textContent = isOutlook ? "Accedi con Microsoft (OAuth2)" : "Accedi";
  }
}

function setAddAccountProvider(provider) {
  const next = provider === "outlook" ? "outlook" : "gmail";
  state.addAccountProvider = next;
  document.querySelectorAll("[data-add-provider]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.addProvider === next);
  });
  const isOutlook = next === "outlook";
  $("add-acc-password-group").classList.toggle("hidden", isOutlook);
  $("add-acc-password").required = !isOutlook;
  $("add-acc-outlook-group").classList.toggle("hidden", !isOutlook);
  $("add-acc-outlook-client-id").required =
    isOutlook && state.addCidMode === "custom" && !state.settings.has_custom_outlook_client_id;
  $("add-acc-email").placeholder = isOutlook ? "nome@outlook.com / @live.it" : "altro.account@gmail.com";
  if (!state.oauthFlow || state.oauthFlow.context !== "add") {
    $("add-acc-submit").textContent = isOutlook ? "Autorizza con Microsoft" : "Salva e accedi";
  }
}

function cancelOutlookOAuthFlow() {
  if (state.oauthFlow && state.oauthFlow.timer) {
    clearTimeout(state.oauthFlow.timer);
  }
  state.oauthFlow = null;
  if ($("login-oauth-box")) $("login-oauth-box").classList.add("hidden");
  if ($("add-acc-oauth-box")) $("add-acc-oauth-box").classList.add("hidden");
  if ($("login-submit")) {
    $("login-submit").disabled = false;
    $("login-submit").textContent = state.loginProvider === "outlook" ? "Accedi con Microsoft (OAuth2)" : "Accedi";
  }
  if ($("add-acc-submit")) {
    $("add-acc-submit").disabled = false;
    $("add-acc-submit").textContent = state.addAccountProvider === "outlook" ? "Autorizza con Microsoft" : "Salva e accedi";
  }
}

async function openOutlookVerificationPage(context) {
  if (!state.oauthFlow || state.oauthFlow.context !== context) return;
  const { userCode, verificationUri } = state.oauthFlow;
  try {
    if (navigator.clipboard && userCode) {
      await navigator.clipboard.writeText(userCode);
      showToast(`Codice ${userCode} copiato negli appunti!`, "success");
    }
  } catch (_e) {
    // Ignora se clipboard non disponibile
  }
  window.open(verificationUri || "https://microsoft.com/devicelogin", "_blank", "noopener,noreferrer");
}

async function startOutlookOAuthFlow(context) {
  const isAdd = context === "add";
  const prefix = isAdd ? "add-acc" : "login";
  const errBox = $(isAdd ? "add-acc-error" : "login-error");
  const submitBtn = $(isAdd ? "add-acc-submit" : "login-submit");
  const oauthBox = $(`${prefix}-oauth-box`);
  const codeEl = $(`${prefix}-oauth-code`);
  const statusEl = $(`${prefix}-oauth-status`);

  errBox.classList.add("hidden");
  cancelOutlookOAuthFlow();

  const email = $(`${prefix}-email`).value.trim();
  const label = $(`${prefix}-label`).value.trim() || null;
  const color = $(`${prefix}-color-picker`)?.value || null;
  const cidMode = isAdd ? state.addCidMode : state.loginCidMode;
  const typedCustomCid = cidMode === "custom" ? $(`${prefix}-outlook-client-id`).value.trim() : "";
  const downloadDir = $(`${prefix}-download-dir`).value.trim() || null;
  const remember = isAdd ? true : $("login-remember").checked;

  submitBtn.disabled = true;
  submitBtn.textContent = "Richiesta codice Microsoft...";

  try {
    const started = await api("/api/oauth/outlook/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email,
        client_mode: cidMode,
        client_id: typedCustomCid || null,
        label,
        color,
        remember,
        download_dir: downloadDir,
      }),
    });

    if (cidMode === "custom" && typedCustomCid) {
      state.settings.outlook_client_mode = "custom";
      state.settings.has_custom_outlook_client_id = true;
    } else {
      state.settings.outlook_client_mode = cidMode;
    }
    syncOutlookClientIdInputs();

    codeEl.textContent = started.user_code;
    statusEl.textContent = "Apri Microsoft, incolla il codice e conferma l'accesso...";
    oauthBox.classList.remove("hidden");
    submitBtn.textContent = "In attesa di Microsoft...";

    let intervalMs = Math.max(2500, (started.interval || 5) * 1000);
    state.oauthFlow = {
      context,
      sessionId: started.session_id,
      userCode: started.user_code,
      verificationUri: started.verification_uri,
      timer: null,
    };

    const pollOnce = async () => {
      if (!state.oauthFlow || state.oauthFlow.sessionId !== started.session_id) return;
      try {
        const res = await api("/api/oauth/outlook/poll", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: started.session_id }),
        });

        if (!state.oauthFlow || state.oauthFlow.sessionId !== started.session_id) return;

        if (res.status === "pending") {
          if (res.slow_down) intervalMs = Math.min(intervalMs + 2000, 15000);
          state.oauthFlow.timer = setTimeout(pollOnce, intervalMs);
          return;
        }

        if (res.status === "connected") {
          cancelOutlookOAuthFlow();
          state.downloadDir = res.download_dir || state.downloadDir;
          state.provider = "outlook";
          if (isAdd) closeAddAccountModal();
          enterMainApp(res.email, res.folders, res.accounts, res.signature);
          showToast(`Account Outlook ${res.email} connesso!`, "success");
          return;
        }

        cancelOutlookOAuthFlow();
        errBox.textContent = res.detail || "Autorizzazione Microsoft non completata.";
        errBox.classList.remove("hidden");
      } catch (pollErr) {
        cancelOutlookOAuthFlow();
        errBox.textContent = pollErr.message;
        errBox.classList.remove("hidden");
      }
    };

    state.oauthFlow.timer = setTimeout(pollOnce, intervalMs);
  } catch (err) {
    cancelOutlookOAuthFlow();
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  }
}

function openAddAccountModal() {
  closeAccountMenu();
  cancelOutlookOAuthFlow();
  $("add-acc-email").value = "";
  $("add-acc-label").value = "";
  $("add-acc-password").value = "";
  if ($("add-acc-color-picker")) $("add-acc-color-picker").value = pickNextUnusedColor();
  syncOutlookClientIdInputs();
  $("add-acc-download-dir").value = state.downloadDir || "";
  $("add-acc-error").classList.add("hidden");
  setAddAccountProvider("gmail");
  $("account-modal").classList.remove("hidden");
  $("add-acc-email").focus();
}

function closeAddAccountModal() {
  if (state.oauthFlow && state.oauthFlow.context === "add") {
    cancelOutlookOAuthFlow();
  }
  $("account-modal").classList.add("hidden");
}

async function handleAddAccountSubmit(e) {
  e.preventDefault();
  if (state.addAccountProvider === "outlook") {
    await startOutlookOAuthFlow("add");
    return;
  }

  const errBox = $("add-acc-error");
  errBox.classList.add("hidden");
  const btn = $("add-acc-submit");
  btn.disabled = true;
  btn.textContent = "Connessione...";

  try {
    const res = await api("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: $("add-acc-email").value.trim(),
        provider: "gmail",
        label: $("add-acc-label").value.trim() || null,
        color: $("add-acc-color-picker")?.value || null,
        app_password: $("add-acc-password").value.trim(),
        remember: true,
        download_dir: $("add-acc-download-dir").value.trim() || null,
      }),
    });
    state.downloadDir = res.download_dir || state.downloadDir;
    state.provider = res.provider || "gmail";
    closeAddAccountModal();
    enterMainApp(res.email, res.folders, res.accounts, res.signature);
    showToast(`Account ${res.email} aggiunto!`, "success");
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Salva e accedi";
  }
}

async function handleLoginSubmit(e) {
  e.preventDefault();
  if (state.loginProvider === "outlook") {
    await startOutlookOAuthFlow("login");
    return;
  }

  const errorBox = $("login-error");
  errorBox.classList.add("hidden");

  const email = $("login-email").value.trim();
  const label = $("login-label").value.trim() || null;
  const color = $("login-color-picker")?.value || null;
  const app_password = $("login-password").value.trim();
  const remember = $("login-remember").checked;
  const download_dir = $("login-download-dir").value.trim();

  const submitBtn = $("login-submit");
  submitBtn.disabled = true;
  submitBtn.textContent = "Accesso in corso...";

  try {
    const res = await api("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, provider: "gmail", label, color, app_password, remember, download_dir }),
    });
    state.downloadDir = res.download_dir || download_dir;
    state.provider = res.provider || "gmail";
    enterMainApp(res.email, res.folders, res.accounts, res.signature);
    showToast("Connesso!", "success");
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.classList.remove("hidden");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Accedi";
  }
}

async function handleLogout() {
  const dlg = await openAppDialog({
    title: "Disconnetti sessione",
    message: `Stai uscendo dall'account ${state.email || "corrente"}. Potrai riaccedere in qualsiasi momento.`,
    variant: "primary",
    icon: "logout",
    confirmLabel: "Disconnetti",
    cancelLabel: "Annulla",
    checkboxLabel: "Rimuovi anche tutti gli account salvati da questo PC",
    checkboxDefault: false,
  });
  if (!dlg.confirmed) return;
  const clearSaved = dlg.checked;
  stopRealtimeUpdates();
  try {
    await api("/api/logout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clear_saved: clearSaved }),
    });
  } catch (_err) {}
  state.email = "";
  state.messages = [];
  state.currentMessage = null;
  state.selectedKey = null;
  state.checkedUids.clear();
  if (clearSaved) {
    state.accounts = [];
    $("login-password").value = "";
  }
  document.title = "TriageMail";
  $("app-view").classList.add("hidden");
  $("login-view").classList.remove("hidden");
  renderQuickLoginAccounts();
}

async function handleShutdownServer() {
  closeAccountMenu();
  const ok = await showConfirmDialog({
    title: "Chiudi completamente TriageMail",
    message: "Vuoi chiudere del tutto l'applicazione (incluso il servizio in background e le notifiche nella System Tray)?",
    variant: "danger",
    icon: "power",
    confirmLabel: "Chiudi applicazione",
    cancelLabel: "Annulla",
  });
  if (!ok) return;
  stopRealtimeUpdates();
  try {
    await api("/api/shutdown", { method: "POST" });
    if (isNativeDesktopHost()) {
      try {
        window.chrome.webview.postMessage("FORCE_EXIT");
      } catch (_err) {}
    }
    document.body.innerHTML = `
      <div style="height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;color:var(--text-muted);text-align:center;padding:24px;">
        <h2 style="color:var(--text)">Server TriageMail arrestato</h2>
        <p>La sessione IMAP e il processo Python in background sono stati chiusi in sicurezza. Puoi chiudere questa finestra.</p>
      </div>`;
    window.close();
  } catch (err) {
    showToast(`Errore arresto server: ${err.message}`, "error");
  }
}

/* ==================== REAL-TIME SSE & UNREAD COUNTS ==================== */

async function refreshFolderCounts() {
  if (!state.email) return;
  try {
    const res = await api("/api/folders/counts");
    if (res.counts) {
      state.folderCounts = res.counts;
      renderFolders();
      updateWindowTitle();
    }
  } catch (_err) {}
}

function updateWindowTitle() {
  const inboxUnseen = state.folderCounts["INBOX"]?.unseen || 0;
  document.title = inboxUnseen > 0 ? `(${inboxUnseen}) TriageMail` : "TriageMail";
}

function stopRealtimeUpdates() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  const pill = $("live-indicator");
  if (pill) pill.classList.add("hidden");
}

function startRealtimeUpdates(folder) {
  stopRealtimeUpdates();
  if (!state.email) return;

  const pollSec = Math.max(5, Math.min(300, Number(state.settings.poll_interval_seconds) || 15));
  const sseInterval = Math.min(pollSec, 15);
  const url = `/api/events?folder=${encodeURIComponent(folder)}&interval=${sseInterval}`;
  const es = new EventSource(url);
  state.eventSource = es;

  es.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data);
      if (data.counts) {
        state.folderCounts = data.counts;
        renderFolders();
        updateWindowTitle();
      }
      if (data.type === "connected" || data.type === "sync") {
        $("live-indicator").classList.remove("hidden");
      } else if (data.type === "folder_update") {
        if (state.currentFolder === folder) {
          loadMessages({ silent: true });
        }
        if (data.notification) {
          handleIncomingMailNotification(data.notification);
        } else if (data.new_emails) {
          const msgText =
            data.delta > 1 ? `${data.delta} nuove email ricevute!` : "Nuova email ricevuta!";
          playNotificationChime();
          showToast(msgText, "success");
          fireDesktopNotification("TriageMail", msgText);
        }
      } else if (data.type === "background_notification" && data.notification) {
        handleIncomingMailNotification(data.notification);
      } else if (data.type === "disconnected") {
        stopRealtimeUpdates();
      }
    } catch (_err) {}
  };

  es.onerror = () => {
    const pill = $("live-indicator");
    if (pill) pill.classList.add("hidden");
  };
}

/* ==================== FOLDERS, MOVE DROPDOWNS & LIST ==================== */

function populateMoveDropdowns() {
  const selects = [$("bulk-move-select"), $("reader-move-select")];
  for (const sel of selects) {
    if (!sel) continue;
    const defaultLabel = sel.id === "bulk-move-select" ? "Sposta in..." : "Sposta...";
    sel.innerHTML = "";
    const opt0 = document.createElement("option");
    opt0.value = "";
    opt0.textContent = defaultLabel;
    sel.appendChild(opt0);

    for (const f of state.folders) {
      if (f.special === "\\All" || f.special === "\\Sent" || f.special === "\\Drafts") continue;
      const opt = document.createElement("option");
      opt.value = f.name;
      opt.textContent = f.label;
      sel.appendChild(opt);
    }
  }
}

function renderFolders() {
  const nav = $("folder-list");
  nav.innerHTML = "";
  for (const folder of state.folders) {
    const btn = document.createElement("button");
    const isActiveFolder = !state.sendersView.active && folder.name === state.currentFolder;
    btn.className = `folder-item ${isActiveFolder ? "active" : ""}`;
    btn.dataset.folderName = folder.name;
    btn.dataset.folderSpecial = folder.special || "";
    btn.dataset.folderLabel = folder.label || folder.name;
    const iconSvg = FOLDER_ICON_MAP[folder.special] || ICONS.folder;
    btn.innerHTML = `${iconSvg}<span class="folder-label"></span>`;
    btn.querySelector(".folder-label").textContent = folder.label;
    btn.title = folder.name;

    const counts = state.folderCounts[folder.name];
    if (folder.special === "\\Trash") {
      const trashMsgs = counts?.messages || 0;
      if (trashMsgs > 0) {
        const emptyInline = document.createElement("span");
        emptyInline.className = "folder-empty-trash-btn";
        emptyInline.textContent = "Svuota";
        emptyInline.title = `Svuota Cestino (${trashMsgs} email)`;
        emptyInline.onclick = (ev) => {
          ev.stopPropagation();
          handleEmptyTrash();
        };
        btn.appendChild(emptyInline);
      }
      btn.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        handleEmptyTrash();
      });
    } else if (counts) {
      const badgeVal = folder.special === "\\Drafts" ? counts.messages : counts.unseen;
      if (badgeVal > 0 && folder.special !== "\\All" && folder.special !== "\\Sent") {
        const badge = document.createElement("span");
        badge.className = "folder-badge";
        badge.textContent = badgeVal > 99 ? "99+" : String(badgeVal);
        btn.appendChild(badge);
      }
    }

    btn.onclick = () => selectFolder(folder.name, folder.label);
    nav.appendChild(btn);
  }
}

function updateEmptyTrashButtonsVisibility() {
  const isCurrentTrash = state.folders.some(
    (f) => f.name === state.currentFolder && f.special === "\\Trash"
  );
  const subheaderBtn = $("btn-empty-trash");
  if (subheaderBtn) {
    subheaderBtn.classList.toggle("hidden", !isCurrentTrash);
  }

  const isSendersTrash = state.folders.some(
    (f) => f.name === state.sendersView.folder && f.special === "\\Trash"
  );
  const sendersTrashBtn = $("btn-senders-empty-trash");
  if (sendersTrashBtn) {
    sendersTrashBtn.classList.toggle("hidden", !isSendersTrash);
  }
}

async function handleEmptyTrash() {
  const trashFolder = state.folders.find((f) => f.special === "\\Trash");
  if (!trashFolder) {
    showToast("Cartella Cestino non trovata.", "error");
    return;
  }

  const knownCount =
    state.currentFolder === trashFolder.name && state.total > 0
      ? state.total
      : state.folderCounts[trashFolder.name]?.messages || 0;

  const countHint = knownCount > 0 ? ` (${knownCount} email)` : "";
  const ok = await showConfirmDialog({
    title: "Svuota definitivamente il Cestino",
    message: `Tutte le email presenti nel Cestino${countHint} verranno eliminate definitivamente e non potranno più essere recuperate.`,
    variant: "danger",
    icon: "trash",
    confirmLabel: `Svuota Cestino${countHint}`,
    cancelLabel: "Annulla",
  });
  if (!ok) return;

  const btn1 = $("btn-empty-trash");
  const btn2 = $("btn-senders-empty-trash");
  if (btn1) btn1.disabled = true;
  if (btn2) btn2.disabled = true;

  try {
    const res = await api("/api/trash/empty", { method: "POST" });
    const n = res.deleted_count || 0;

    if (state.currentFolder === trashFolder.name) {
      state.messages = [];
      state.total = 0;
      state.checkedUids.clear();
      state.selectedKey = null;
      state.currentMessage = null;
      showReaderEmpty();
      renderMessageList();
      updatePagination();
      updateBulkBar();
    }

    if (state.sendersView.data && state.sendersView.folder === trashFolder.name) {
      state.sendersView.data.senders = [];
      state.sendersView.data.scanned_messages = 0;
      state.sendersView.data.senders_count = 0;
      state.sendersView.data.subjects_count = 0;
      state.sendersView.selectedUids.clear();
      if (state.sendersView.active) {
        renderSendersTree();
      }
    }

    await refreshFolderCounts();
    showToast(
      n === 0
        ? "Il Cestino era già vuoto"
        : `Cestino svuotato (${n} email eliminate definitivamente)`,
      "success"
    );
  } catch (err) {
    showToast(`Errore svuotamento Cestino: ${err.message}`, "error");
  } finally {
    if (btn1) btn1.disabled = false;
    if (btn2) btn2.disabled = false;
  }
}

function selectFolder(folderName, folderLabel) {
  if (state.sendersView.active) {
    closeSendersView({ reloadList: false });
  }
  state.currentFolder = folderName;
  state.currentFolderLabel = folderLabel || folderName;
  state.page = 1;
  state.selectedKey = null;
  state.currentMessage = null;
  state.threadMessages = [];
  state.checkedUids.clear();
  updateBulkBar();

  $("current-folder-title").textContent = state.currentFolderLabel;
  updateEmptyTrashButtonsVisibility();
  renderFolders();
  showReaderEmpty();
  loadMessages();
  startRealtimeUpdates(folderName);
}

async function loadMessages({ silent = false } = {}) {
  if (state.listAbort) {
    state.listAbort.abort();
  }
  const controller = new AbortController();
  state.listAbort = controller;
  const reqId = ++state.listReqSeq;

  const listEl = $("message-list");
  if (!silent) {
    listEl.innerHTML = `<div class="list-empty"><div class="spinner" style="margin:0 auto 10px"></div>Caricamento...</div>`;
  }

  const params = new URLSearchParams({
    folder: state.currentFolder,
    page: String(state.page),
    page_size: String(state.pageSize),
    search: state.search,
    include_threads: state.groupByThread ? "true" : "false",
  });

  try {
    const data = await api(`/api/messages?${params.toString()}`, { signal: controller.signal });
    if (reqId !== state.listReqSeq) return;
    state.messages = data.messages || [];
    state.total = data.total || 0;

    // Mantieni solo gli UID ancora presenti nella pagina
    const validUids = new Set(state.messages.map((m) => m.uid));
    for (const u of Array.from(state.checkedUids)) {
      if (!validUids.has(u)) state.checkedUids.delete(u);
    }

    renderMessageList();
    updatePagination();
    updateBulkBar();
  } catch (err) {
    if (err.name === "AbortError") return;
    if (!silent) {
      listEl.innerHTML = "";
      const errDiv = document.createElement("div");
      errDiv.className = "list-empty danger-text";
      errDiv.textContent = err.message;
      listEl.appendChild(errDiv);
    }
  }
}

function updatePagination() {
  const total = state.total;
  const start = total === 0 ? 0 : (state.page - 1) * state.pageSize + 1;
  const end = Math.min(state.page * state.pageSize, total);
  $("pagination-info").textContent = total === 0 ? "0" : `${start}-${end} di ${total}`;
  $("btn-prev-page").disabled = state.page <= 1;
  $("btn-next-page").disabled = end >= total;
}

/* ==================== BULK SELECTION & ACTIONS ==================== */

function updateBulkBar() {
  const count = state.checkedUids.size;
  const bar = $("bulk-bar");
  const selectAll = $("select-all-checkbox");
  if (selectAll) {
    selectAll.checked = state.messages.length > 0 && count === state.messages.length;
    selectAll.indeterminate = count > 0 && count < state.messages.length;
  }
  if (count === 0) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  $("bulk-count").textContent = count === 1 ? "1 selezionata" : `${count} selezionate`;
}

async function runBulkAction(action, targetFolder = "") {
  const uids = Array.from(state.checkedUids);
  if (!uids.length) return;

  if (action === "trash") {
    const isTrash = state.folders.some((f) => f.name === state.currentFolder && f.special === "\\Trash");
    if (isTrash) {
      const ok = await showConfirmDialog({
        title: "Eliminazione definitiva",
        message: `Stai per eliminare definitivamente ${uids.length} email dal Cestino. L'operazione non può essere annullata.`,
        variant: "danger",
        icon: "trash",
        confirmLabel: `Elimina ${uids.length} email`,
        cancelLabel: "Annulla",
      });
      if (!ok) return;
      action = "delete_permanent";
    }
  }

  try {
    await api("/api/messages/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: state.currentFolder,
        uids,
        action,
        target_folder: targetFolder,
      }),
    });
    state.checkedUids.clear();
    updateBulkBar();
    if (["archive", "spam", "trash", "delete_permanent", "move"].includes(action)) {
      showReaderEmpty();
      state.selectedKey = null;
      state.currentMessage = null;
    }
    await loadMessages();
    refreshFolderCounts();
    showToast("Operazione completata", "success");
  } catch (err) {
    showToast(`Errore: ${err.message}`, "error");
  }
}

/* ==================== DRAG & DROP EMAIL TRA CARTELLE / CESTINO ==================== */

function resolveFolderDropSpec(folderBtn, sourceFolder) {
  if (!folderBtn) return null;
  const targetName = folderBtn.dataset.folderName || "";
  const special = folderBtn.dataset.folderSpecial || "";
  const label = folderBtn.dataset.folderLabel || targetName;

  if (!targetName || targetName === sourceFolder) return null;
  if (special === "\\Sent" || special === "\\Drafts") return null;

  if (special === "\\Trash") {
    return {
      action: "trash",
      targetFolder: targetName,
      verb: `Sposta in ${label}`,
      toastDone: (n) => (n === 1 ? "Email spostata nel Cestino" : `${n} email spostate nel Cestino`),
      variant: "danger",
      removesFromCurrent: true,
    };
  }
  if (special === "\\Junk") {
    return {
      action: "spam",
      targetFolder: targetName,
      verb: `Segnala come ${label}`,
      toastDone: (n) => (n === 1 ? "Email spostata in Spam" : `${n} email spostate in Spam`),
      variant: "danger",
      removesFromCurrent: true,
    };
  }
  if (special === "\\Flagged") {
    return {
      action: "star",
      targetFolder: targetName,
      verb: `Aggiungi a ${label}`,
      toastDone: (n) => (n === 1 ? "Aggiunta a Speciali" : `${n} email aggiunte a Speciali`),
      variant: "star",
      removesFromCurrent: false,
    };
  }
  if (special === "\\All") {
    return {
      action: "archive",
      targetFolder: targetName,
      verb: "Archivia",
      toastDone: (n) => (n === 1 ? "Email archiviata" : `${n} email archiviate`),
      variant: "normal",
      removesFromCurrent: true,
    };
  }
  return {
    action: "move",
    targetFolder: targetName,
    verb: `Sposta in ${label}`,
    toastDone: (n) => (n === 1 ? `Email spostata in ${label}` : `${n} email spostate in ${label}`),
    variant: "normal",
    removesFromCurrent: true,
  };
}

async function performFolderDrop(sourceFolder, uids, dropSpec) {
  if (!uids.length || !dropSpec) return;
  try {
    await api("/api/messages/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: sourceFolder,
        uids,
        action: dropSpec.action,
        target_folder: dropSpec.action === "move" ? dropSpec.targetFolder : "",
      }),
    });

    if (sourceFolder === state.currentFolder) {
      for (const u of uids) state.checkedUids.delete(u);
      updateBulkBar();
    }

    if (dropSpec.removesFromCurrent && state.sendersView.data && state.sendersView.folder === sourceFolder) {
      pruneDeletedUidsFromSendersData(uids);
      if (state.sendersView.active) {
        renderSendersTree();
      }
    }

    if (
      dropSpec.removesFromCurrent &&
      state.currentMessage &&
      state.currentMessage.folder === sourceFolder &&
      uids.includes(state.currentMessage.uid)
    ) {
      showReaderEmpty();
      state.selectedKey = null;
      state.currentMessage = null;
    }

    await loadMessages({ silent: true });
    refreshFolderCounts();
    showToast(dropSpec.toastDone(uids.length), "success");
  } catch (err) {
    showToast(`Impossibile completare lo spostamento: ${err.message}`, "error");
  }
}

function attachEmailDragSource(rowEl, sourceFolder, anchorUid, subjectLabel, explicitUids = null) {
  let suppressNextClick = false;
  rowEl.addEventListener(
    "click",
    (ev) => {
      if (suppressNextClick) {
        ev.stopPropagation();
        ev.preventDefault();
        suppressNextClick = false;
      }
    },
    true
  );

  rowEl.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    if (e.target.closest("button, input, a, select")) return;

    const startX = e.clientX;
    const startY = e.clientY;
    let started = false;
    let ghostEl = null;
    let hoveredBtn = null;
    let activeSpec = null;
    let dragUids = [];

    const clearFolderHighlights = () => {
      document.querySelectorAll("#folder-list .folder-item").forEach((el) => {
        el.classList.remove("drop-allowed", "drop-hover", "drop-danger", "drop-star");
      });
    };

    const cleanup = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("keydown", onEsc, true);
      document.body.classList.remove("dragging-emails");
      document
        .querySelectorAll(".dragging-source")
        .forEach((el) => el.classList.remove("dragging-source"));
      clearFolderHighlights();
      if (ghostEl) {
        ghostEl.remove();
        ghostEl = null;
      }
    };

    const onEsc = (ke) => {
      if (ke.key === "Escape" && started) {
        ke.stopPropagation();
        ke.preventDefault();
        activeSpec = null;
        cleanup();
      }
    };

    const onMove = (ev) => {
      if (!started) {
        if (Math.hypot(ev.clientX - startX, ev.clientY - startY) < 6) return;
        started = true;

        if (Array.isArray(explicitUids) && explicitUids.length) {
          dragUids = explicitUids.slice();
        } else if (sourceFolder === state.currentFolder && state.checkedUids.has(anchorUid)) {
          dragUids = Array.from(state.checkedUids);
        } else {
          dragUids = [anchorUid];
        }

        document.body.classList.add("dragging-emails");
        rowEl.classList.add("dragging-source");
        if (dragUids.length > 1) {
          document.querySelectorAll("#message-list .message-item").forEach((itemEl) => {
            const cb = itemEl.querySelector(".row-checkbox");
            if (cb && cb.checked) itemEl.classList.add("dragging-source");
          });
        }

        document.querySelectorAll("#folder-list .folder-item").forEach((fBtn) => {
          if (resolveFolderDropSpec(fBtn, sourceFolder)) {
            fBtn.classList.add("drop-allowed");
          }
        });

        ghostEl = document.createElement("div");
        ghostEl.className = "email-drag-ghost";
        const badge = document.createElement("span");
        badge.className = "drag-ghost-badge";
        badge.textContent = String(dragUids.length);
        const titleSpan = document.createElement("span");
        titleSpan.className = "drag-ghost-label";
        const cleanSubj = (subjectLabel || "(Nessun oggetto)").slice(0, 32);
        titleSpan.textContent =
          dragUids.length > 1 ? `${dragUids.length} email` : cleanSubj;
        const targetSpan = document.createElement("span");
        targetSpan.className = "drag-ghost-target";
        targetSpan.textContent = "→ Trascina su una cartella";

        ghostEl.appendChild(badge);
        ghostEl.appendChild(titleSpan);
        ghostEl.appendChild(targetSpan);
        document.body.appendChild(ghostEl);
        window.addEventListener("keydown", onEsc, true);
      }

      if (ghostEl) {
        const gx = Math.min(window.innerWidth - 260, ev.clientX + 14);
        const gy = Math.min(window.innerHeight - 48, ev.clientY + 12);
        ghostEl.style.transform = `translate3d(${gx}px, ${gy}px, 0)`;
      }

      // Auto-scroll fluido della lista cartelle se si trascina vicino ai bordi
      const nav = $("folder-list");
      if (nav) {
        const rect = nav.getBoundingClientRect();
        if (ev.clientX >= rect.left && ev.clientX <= rect.right) {
          if (ev.clientY >= rect.top && ev.clientY < rect.top + 34) {
            nav.scrollTop -= 8;
          } else if (ev.clientY <= rect.bottom && ev.clientY > rect.bottom - 34) {
            nav.scrollTop += 8;
          }
        }
      }

      const elUnder = document.elementFromPoint(ev.clientX, ev.clientY);
      const folderBtn = elUnder ? elUnder.closest(".folder-item") : null;
      const spec = folderBtn ? resolveFolderDropSpec(folderBtn, sourceFolder) : null;

      if (hoveredBtn && hoveredBtn !== folderBtn) {
        hoveredBtn.classList.remove("drop-hover", "drop-danger", "drop-star");
      }
      hoveredBtn = folderBtn;
      activeSpec = spec;

      if (folderBtn && spec) {
        folderBtn.classList.add("drop-hover");
        folderBtn.classList.toggle("drop-danger", spec.variant === "danger");
        folderBtn.classList.toggle("drop-star", spec.variant === "star");
        if (ghostEl) {
          ghostEl.classList.toggle("danger", spec.variant === "danger");
          ghostEl.querySelector(".drag-ghost-target").textContent = `→ ${spec.verb}`;
        }
      } else if (ghostEl) {
        ghostEl.classList.remove("danger");
        ghostEl.querySelector(".drag-ghost-target").textContent = "→ Trascina su una cartella";
      }
    };

    const onUp = () => {
      const finalSpec = activeSpec;
      const finalUids = dragUids.slice();
      const wasDragging = started;
      cleanup();
      if (wasDragging) {
        suppressNextClick = true;
        setTimeout(() => {
          suppressNextClick = false;
        }, 80);
        if (finalSpec && finalUids.length) {
          performFolderDrop(sourceFolder, finalUids, finalSpec);
        }
      }
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
}

/* ==================== THREAD GROUPING & MESSAGE ROWS ==================== */

function normalizeSubjectKey(subject) {
  return String(subject || "")
    .replace(/^(\s*(re|fwd|fw|r|i)\s*:\s*)+/i, "")
    .trim()
    .toLowerCase();
}

function updateThreadToggleButton() {
  const btn = $("btn-toggle-threads");
  if (!btn) return;
  btn.classList.toggle("active", state.groupByThread);
  btn.title = state.groupByThread
    ? "Conversazioni compattate (attivo) — clicca per vista singole email"
    : "Vista singole email — clicca per compattare per conversazione";
}

async function toggleThreadGrouping() {
  state.groupByThread = !state.groupByThread;
  state.settings.group_by_thread = state.groupByThread;
  localStorage.setItem("triagemail_group_threads", String(state.groupByThread));
  updateThreadToggleButton();
  loadMessages();
  try {
    await api("/api/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ group_by_thread: state.groupByThread }),
    });
  } catch (_err) {}
}

function groupMessagesIntoThreads(messages) {
  const map = new Map();
  const order = [];
  for (const m of messages) {
    const key = m.thread_id ? `th:${m.thread_id}` : `subj:${normalizeSubjectKey(m.subject) || m.uid}`;
    if (!map.has(key)) {
      map.set(key, { key, anchor: m, items: [] });
      order.push(key);
    }
    map.get(key).items.push(m);
  }
  return order.map((k) => {
    const entry = map.get(k);
    // Usa eventuali thread_messages completi caricati da All Mail, altrimenti i messaggi della pagina
    const richList =
      entry.anchor.thread_messages && entry.anchor.thread_messages.length > entry.items.length
        ? entry.anchor.thread_messages
        : entry.items;
    return {
      key: entry.key,
      anchor: entry.anchor,
      messages: richList,
    };
  });
}

function buildMessageRowElement(m, threadMeta = null) {
  const item = document.createElement("div");
  item.className = "message-item";
  const mKey = msgKey(m.folder, m.uid);
  const isUnread = threadMeta ? threadMeta.hasUnread : !m.is_read;
  const isStarred = threadMeta ? threadMeta.hasStarred : m.is_starred;
  const hasAtt = threadMeta ? threadMeta.hasAttachments : m.has_attachments;
  const isSelected = threadMeta
    ? threadMeta.messages.some((x) => msgKey(x.folder, x.uid) === state.selectedKey) && !threadMeta.isExpanded
    : mKey === state.selectedKey;

  if (isUnread) item.classList.add("unread");
  if (isSelected || mKey === state.selectedKey) item.classList.add("selected");

  // Checkbox selezione multipla (ancorata agli UID della cartella corrente)
  const anchorUid = threadMeta ? threadMeta.anchorUid : m.uid;
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.className = "row-checkbox";
  cb.checked = state.checkedUids.has(anchorUid);
  cb.onclick = (ev) => {
    ev.stopPropagation();
    if (cb.checked) state.checkedUids.add(anchorUid);
    else state.checkedUids.delete(anchorUid);
    updateBulkBar();
  };
  item.appendChild(cb);

  const senderText = threadMeta
    ? threadMeta.participantsLabel
    : m.is_draft && m.to_name
      ? `A: ${m.to_name}`
      : m.from_name || m.from_email || "(Sconosciuto)";

  const av = document.createElement("div");
  av.className = "msg-avatar";
  av.style.background = avatarColor(m.from_email || senderText);
  av.textContent = (m.from_name || m.from_email || "?")[0].toUpperCase();
  if (isUnread) {
    const dot = document.createElement("span");
    dot.className = "unread-indicator";
    av.appendChild(dot);
  }

  const content = document.createElement("div");
  content.className = "msg-content";

  const top = document.createElement("div");
  top.className = "msg-row-top";

  const sender = document.createElement("span");
  sender.className = "msg-sender";
  if (m.is_draft) {
    const dTag = document.createElement("span");
    dTag.className = "draft-tag";
    dTag.textContent = "[Bozza]";
    sender.appendChild(dTag);
  }
  sender.appendChild(document.createTextNode(senderText));

  const date = document.createElement("span");
  date.className = "msg-date";
  date.textContent = m.date_display;

  top.appendChild(sender);
  top.appendChild(date);

  const bottom = document.createElement("div");
  bottom.className = "msg-row-bottom";

  const subj = document.createElement("span");
  subj.className = "msg-subject";
  subj.textContent = m.subject;

  const badges = document.createElement("div");
  badges.className = "msg-badges";

  if (threadMeta && threadMeta.messages.length > 1) {
    const expBtn = document.createElement("button");
    expBtn.type = "button";
    expBtn.className = `thread-expand-btn ${threadMeta.isExpanded ? "expanded" : ""}`;
    expBtn.title = threadMeta.isExpanded ? "Comprimi conversazione" : "Espandi conversazione";
    expBtn.innerHTML = `${ICONS.chevronRight}<span>${threadMeta.messages.length}</span>`;
    expBtn.onclick = (ev) => {
      ev.stopPropagation();
      if (state.expandedThreads.has(threadMeta.key)) {
        state.expandedThreads.delete(threadMeta.key);
      } else {
        state.expandedThreads.add(threadMeta.key);
      }
      renderMessageList();
    };
    badges.appendChild(expBtn);
  }

  if (hasAtt) {
    const clip = document.createElement("span");
    clip.innerHTML = ICONS.paperclip;
    clip.style.display = "inline-flex";
    clip.title = "Contiene allegati";
    badges.appendChild(clip);
  }

  const starBtn = document.createElement("button");
  starBtn.className = `star-btn ${isStarred ? "starred" : ""}`;
  starBtn.innerHTML = isStarred ? ICONS.starFilled : ICONS.star;
  starBtn.title = isStarred ? "Rimuovi stella" : "Segna come speciale";
  starBtn.onclick = (ev) => {
    ev.stopPropagation();
    toggleStar(m.uid, !m.is_starred, m.folder);
  };
  badges.appendChild(starBtn);

  bottom.appendChild(subj);
  bottom.appendChild(badges);

  content.appendChild(top);
  content.appendChild(bottom);

  item.appendChild(av);
  item.appendChild(content);
  const dragSourceFolder = threadMeta ? state.currentFolder : m.folder;
  attachEmailDragSource(item, dragSourceFolder, anchorUid, m.subject);
  item.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    openEmailContextMenu(ev.clientX, ev.clientY, m, dragSourceFolder, anchorUid);
  });
  item.onclick = () => {
    if (threadMeta && threadMeta.messages.length > 1 && !threadMeta.isExpanded) {
      state.expandedThreads.add(threadMeta.key);
    }
    openMessage(m.uid, m.folder, m.thread_id);
  };
  return item;
}

function renderMessageList() {
  const listEl = $("message-list");
  listEl.innerHTML = "";

  if (!state.messages.length) {
    listEl.innerHTML = `<div class="list-empty">Nessuna email trovata.</div>`;
    return;
  }

  if (!state.groupByThread) {
    for (const m of state.messages) {
      listEl.appendChild(buildMessageRowElement(m));
    }
    return;
  }

  const threads = groupMessagesIntoThreads(state.messages);
  for (const th of threads) {
    if (th.messages.length === 1) {
      listEl.appendChild(buildMessageRowElement(th.anchor));
      continue;
    }

    const latest = th.messages[0];
    const isExpanded = state.expandedThreads.has(th.key);
    const uniqueNames = [];
    for (const m of th.messages) {
      const n = m.is_from_me ? "Tu" : (m.from_name || m.from_email || "?").split(" ")[0];
      if (!uniqueNames.includes(n)) uniqueNames.push(n);
    }
    const participantsLabel =
      uniqueNames.length <= 2
        ? uniqueNames.join(", ")
        : `${uniqueNames.slice(0, 2).join(", ")} +${uniqueNames.length - 2}`;

    const groupEl = document.createElement("div");
    groupEl.className = "thread-group";

    const headerRow = buildMessageRowElement(latest, {
      key: th.key,
      anchorUid: th.anchor.uid,
      messages: th.messages,
      isExpanded,
      participantsLabel,
      hasUnread: th.messages.some((x) => !x.is_read) || !th.anchor.is_read,
      hasStarred: th.messages.some((x) => x.is_starred) || th.anchor.is_starred,
      hasAttachments: th.messages.some((x) => x.has_attachments) || th.anchor.has_attachments,
    });
    groupEl.appendChild(headerRow);

    if (isExpanded) {
      const childrenBox = document.createElement("div");
      childrenBox.className = "thread-children";

      for (const child of th.messages) {
        const cItem = document.createElement("div");
        cItem.className = "thread-child-item";
        const cKey = msgKey(child.folder, child.uid);
        if (!child.is_read) cItem.classList.add("unread");
        if (cKey === state.selectedKey) cItem.classList.add("selected");

        const cName = child.is_from_me ? "Tu" : child.from_name || child.from_email || "(Sconosciuto)";
        const cAv = document.createElement("div");
        cAv.className = "msg-avatar xs";
        cAv.style.background = avatarColor(child.from_email || cName);
        cAv.textContent = cName[0].toUpperCase();

        const cContent = document.createElement("div");
        cContent.className = "msg-content";

        const cTop = document.createElement("div");
        cTop.className = "msg-row-top";

        const cSender = document.createElement("span");
        cSender.className = "msg-sender";
        cSender.textContent = cName;

        const cDate = document.createElement("span");
        cDate.className = "msg-date";
        cDate.textContent = child.date_display;

        cTop.appendChild(cSender);
        cTop.appendChild(cDate);
        cContent.appendChild(cTop);

        cItem.appendChild(cAv);
        cItem.appendChild(cContent);

        if (child.has_attachments) {
          const clip = document.createElement("span");
          clip.innerHTML = ICONS.paperclip;
          clip.style.display = "inline-flex";
          clip.style.color = "var(--text-muted)";
          cItem.appendChild(clip);
        }

        attachEmailDragSource(cItem, child.folder, child.uid, child.subject);
        cItem.onclick = () => openMessage(child.uid, child.folder, child.thread_id);
        childrenBox.appendChild(cItem);
      }

      groupEl.appendChild(childrenBox);
    }

    listEl.appendChild(groupEl);
  }
}

/* ==================== READER & THREAD CONVERSATION ==================== */

function showReaderEmpty() {
  if (state.autoReadTimer) {
    clearTimeout(state.autoReadTimer);
    state.autoReadTimer = null;
  }
  $("reader-empty").classList.remove("hidden");
  $("reader-loading").classList.add("hidden");
  $("reader-content").classList.add("hidden");
}

function captureAdjacentMessageCandidates(currentUid, currentFolder) {
  const idx = state.messages.findIndex((m) => m.uid === currentUid && m.folder === currentFolder);
  if (idx < 0) return { next: null, prev: null };
  return {
    next: state.messages[idx + 1] || null,
    prev: state.messages[idx - 1] || null,
  };
}

function navigateAfterMessageRemoval(neighbors) {
  const action = state.settings.after_delete_action || "empty";
  const candidate =
    action === "next"
      ? neighbors?.next || neighbors?.prev
      : action === "prev"
        ? neighbors?.prev || neighbors?.next
        : null;
  if (candidate) {
    openMessage(candidate.uid, candidate.folder, candidate.thread_id);
  } else {
    state.selectedKey = null;
    state.currentMessage = null;
    showReaderEmpty();
  }
}

async function openMessage(uid, folder = null, threadId = "", forceAllowImages = false) {
  const targetFolder = folder || state.currentFolder;
  const key = msgKey(targetFolder, uid);
  if (state.autoReadTimer) {
    clearTimeout(state.autoReadTimer);
    state.autoReadTimer = null;
  }
  if (forceAllowImages) {
    state.allowImagesForKey.add(key);
  }
  const allowImages = !state.settings.block_external_images || state.allowImagesForKey.has(key);
  const autoReadMode = state.settings.auto_mark_read || "immediately";
  const markReadImmediately = autoReadMode === "immediately";

  if (state.openAbort) {
    state.openAbort.abort();
  }
  const controller = new AbortController();
  state.openAbort = controller;
  const reqId = ++state.openReqSeq;

  state.selectedKey = key;
  renderMessageList();

  $("reader-empty").classList.add("hidden");
  $("reader-content").classList.add("hidden");
  $("reader-loading").classList.remove("hidden");

  try {
    const params = new URLSearchParams({
      folder: targetFolder,
      mark_read: markReadImmediately ? "true" : "false",
      allow_images: allowImages ? "true" : "false",
    });
    const msg = await api(`/api/messages/${encodeURIComponent(uid)}?${params.toString()}`, {
      signal: controller.signal,
    });
    if (reqId !== state.openReqSeq) return;
    state.currentMessage = msg;

    // Aggiorna stato letto nella lista locale se marcato subito
    if (markReadImmediately) {
      let markedUnreadToRead = false;
      for (const m of state.messages) {
        if (m.uid === uid && m.folder === targetFolder && !m.is_read) {
          m.is_read = true;
          markedUnreadToRead = true;
        }
        if (m.thread_messages) {
          for (const tm of m.thread_messages) {
            if (tm.uid === uid && tm.folder === targetFolder) tm.is_read = true;
          }
        }
      }
      if (markedUnreadToRead) {
        renderMessageList();
        refreshFolderCounts();
      }
    } else if (autoReadMode === "after_2s" && !msg.is_read) {
      state.autoReadTimer = setTimeout(async () => {
        if (state.selectedKey !== key || !state.currentMessage || state.currentMessage.is_read) return;
        try {
          await api(`/api/messages/${encodeURIComponent(uid)}/flags`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ folder: targetFolder, is_read: true }),
          });
          if (state.currentMessage && state.currentMessage.uid === uid) {
            state.currentMessage.is_read = true;
            $("toggle-read-label").textContent = "Non letta";
          }
          for (const item of state.messages) {
            if (item.uid === uid && item.folder === targetFolder) item.is_read = true;
          }
          renderMessageList();
          refreshFolderCounts();
        } catch (_err) {}
      }, 2000);
    }

    renderMessageReader(msg);

    // Carica i messaggi completi della conversazione per lo switcher rapido nel reader
    const tid = threadId || msg.thread_id || "";
    if (tid && state.groupByThread) {
      const tParams = new URLSearchParams({
        folder: targetFolder,
        thread_id: tid,
        allow_images: allowImages ? "true" : "false",
      });
      api(`/api/messages/${encodeURIComponent(uid)}/thread?${tParams.toString()}`, {
        signal: controller.signal,
      })
        .then((res) => {
          if (reqId !== state.openReqSeq) return;
          state.threadMessages = res.messages || [];
          renderThreadSwitcherBar();
        })
        .catch(() => {});
    } else {
      state.threadMessages = [];
      renderThreadSwitcherBar();
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    showReaderEmpty();
    showToast(`Errore apertura email: ${err.message}`, "error");
  }
}

function renderThreadSwitcherBar() {
  const bar = $("thread-switcher-bar");
  const pill = $("thread-count-pill");
  bar.innerHTML = "";

  if (!state.threadMessages || state.threadMessages.length <= 1) {
    bar.classList.add("hidden");
    pill.classList.add("hidden");
    return;
  }

  pill.textContent = `${state.threadMessages.length} messaggi nella conversazione`;
  pill.classList.remove("hidden");
  bar.classList.remove("hidden");

  state.threadMessages.forEach((tm, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    const isCurrent =
      state.currentMessage &&
      ((tm.message_id && tm.message_id === state.currentMessage.message_id) ||
        (tm.uid === state.currentMessage.uid && tm.folder === state.currentMessage.folder));
    btn.className = `thread-msg-chip ${isCurrent ? "active" : ""}`;
    const who =
      tm.from?.[0]?.email?.toLowerCase() === state.email.toLowerCase()
        ? "Tu"
        : (tm.from?.[0]?.name || tm.from?.[0]?.email || "?").split(" ")[0];
    btn.textContent = `${idx + 1}. ${who} (${tm.date_display || ""})`;
    btn.onclick = () => {
      state.currentMessage = tm;
      state.selectedKey = msgKey(tm.folder, tm.uid);
      renderMessageReader(tm);
      renderThreadSwitcherBar();
    };
    bar.appendChild(btn);
  });
}

function isPreviewableAttachment(contentType) {
  const ct = String(contentType || "").toLowerCase();
  if (ct === "image/svg+xml") return false;
  return ct === "application/pdf" || ct.startsWith("image/") || ct.startsWith("text/plain");
}

function renderMessageReader(msg) {
  $("reader-loading").classList.add("hidden");
  $("reader-empty").classList.add("hidden");
  $("reader-content").classList.remove("hidden");

  $("email-subject").textContent = msg.subject;

  // Bottone "Continua bozza"
  const editDraftBtn = $("btn-edit-draft");
  if (msg.is_draft) {
    editDraftBtn.classList.remove("hidden");
  } else {
    editDraftBtn.classList.add("hidden");
  }

  const firstFrom = msg.from?.[0] || { name: "?", email: "" };
  const av = $("email-avatar");
  av.textContent = (firstFrom.name || firstFrom.email || "?")[0].toUpperCase();
  av.style.background = avatarColor(firstFrom.email || firstFrom.name);
  $("email-from-name").textContent = firstFrom.name || firstFrom.email;
  $("email-from-addr").textContent = firstFrom.email ? `<${firstFrom.email}>` : "";
  $("email-to").textContent = formatAddrList(msg.to) || "-";

  if (msg.cc && msg.cc.length) {
    $("email-cc").textContent = formatAddrList(msg.cc);
    $("email-cc-wrap").classList.remove("hidden");
  } else {
    $("email-cc-wrap").classList.add("hidden");
  }

  $("email-date").textContent = msg.date_display || msg.date_raw;

  $("toggle-read-label").textContent = msg.is_read ? "Non letta" : "Letta";
  const starBtn = $("btn-toggle-star");
  starBtn.innerHTML = msg.is_starred ? ICONS.starFilled : ICONS.star;
  starBtn.style.color = msg.is_starred ? "var(--star)" : "";

  // Banner Privacy Immagini Esterne
  const imgBanner = $("external-images-banner");
  if (msg.external_images_blocked) {
    imgBanner.classList.remove("hidden");
  } else {
    imgBanner.classList.add("hidden");
  }

  // Allegati (Anteprima + Scarica + Salva su PC)
  const attSection = $("attachments-section");
  const attList = $("attachments-list");
  attList.innerHTML = "";

  if (msg.attachments && msg.attachments.length) {
    attSection.classList.remove("hidden");
    $("attachments-title").textContent = `Allegati (${msg.attachments.length})`;

    for (const att of msg.attachments) {
      const chip = document.createElement("div");
      chip.className = "att-chip";

      const fileIcon = document.createElement("span");
      fileIcon.className = "att-file-icon";
      fileIcon.innerHTML = ICONS.file;

      const info = document.createElement("div");
      info.className = "att-info";

      const nameEl = document.createElement("span");
      nameEl.className = "att-name";
      nameEl.textContent = att.filename;
      nameEl.title = att.filename;

      const sizeEl = document.createElement("span");
      sizeEl.className = "att-size";
      sizeEl.textContent = formatBytes(att.size);

      info.appendChild(nameEl);
      info.appendChild(sizeEl);

      const btnGroup = document.createElement("div");
      btnGroup.className = "att-btn-group";

      const dlUrl = `/api/messages/${encodeURIComponent(msg.uid)}/attachments/${att.index}/download?folder=${encodeURIComponent(msg.folder)}`;

      if (isPreviewableAttachment(att.content_type)) {
        const prevBtn = document.createElement("button");
        prevBtn.type = "button";
        prevBtn.className = "btn btn-secondary btn-xs";
        prevBtn.innerHTML = `${ICONS.eye}<span>Anteprima</span>`;
        prevBtn.onclick = () => openAttachmentPreview(msg.folder, msg.uid, att, dlUrl);
        btnGroup.appendChild(prevBtn);
      }

      const dlLink = document.createElement("a");
      dlLink.className = "btn btn-ghost btn-xs";
      dlLink.href = dlUrl;
      dlLink.download = att.filename;
      dlLink.title = "Salva allegato con nome...";
      dlLink.innerHTML = ICONS.download;
      btnGroup.appendChild(dlLink);

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "btn btn-primary btn-xs";
      saveBtn.innerHTML = `<span>Salva su PC</span>`;
      saveBtn.onclick = () => saveSingleAttachment(msg.folder, msg.uid, att.index);
      btnGroup.appendChild(saveBtn);

      chip.appendChild(fileIcon);
      chip.appendChild(info);
      chip.appendChild(btnGroup);
      attList.appendChild(chip);
    }
  } else {
    attSection.classList.add("hidden");
  }

  // Corpo email (già sanitizzato server-side in backend/mail_service.py)
  const iframe = $("email-iframe");
  const textBody = $("email-text-body");
  const fontPx =
    state.settings.reader_font_size === "small"
      ? 13
      : state.settings.reader_font_size === "large"
        ? 16
        : 14;
  if (msg.body_html && msg.body_html.trim()) {
    textBody.classList.add("hidden");
    iframe.classList.remove("hidden");
    const htmlDoc = `<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none';"><base target="_blank"><style>body{font-family:"Segoe UI",Arial,sans-serif;font-size:${fontPx}px;line-height:1.55;color:#1f2937;margin:20px;word-wrap:break-word;}img{max-width:100%;height:auto;}a{color:#2563eb;}blockquote{border-left:3px solid #cbd5e1;margin:8px 0;padding-left:12px;color:#475569;}</style></head><body>${msg.body_html}</body></html>`;
    iframe.srcdoc = htmlDoc;
  } else {
    iframe.classList.add("hidden");
    iframe.srcdoc = "";
    textBody.classList.remove("hidden");
    textBody.textContent = msg.body_text || "(Nessun contenuto)";
  }
}

/* ==================== ATTACHMENT PREVIEW MODAL ==================== */

function openAttachmentPreview(folder, uid, att, dlUrl) {
  const prevUrl = `/api/messages/${encodeURIComponent(uid)}/attachments/${att.index}/preview?folder=${encodeURIComponent(folder)}`;
  $("preview-title").textContent = att.filename;
  const dl = $("preview-download-link");
  dl.href = dlUrl;
  dl.download = att.filename;

  const body = $("preview-body");
  body.innerHTML = "";
  const ct = String(att.content_type || "").toLowerCase();
  if (ct.startsWith("image/")) {
    const img = document.createElement("img");
    img.src = prevUrl;
    img.alt = att.filename;
    body.appendChild(img);
  } else {
    const ifr = document.createElement("iframe");
    ifr.src = prevUrl;
    body.appendChild(ifr);
  }
  $("preview-modal").classList.remove("hidden");
}

function closeAttachmentPreview() {
  $("preview-body").innerHTML = "";
  $("preview-modal").classList.add("hidden");
}

/* ==================== MESSAGE ACTIONS ==================== */

async function toggleStar(uid, isStarred, folder = null) {
  const targetFolder = folder || state.currentFolder;
  try {
    await api(`/api/messages/${encodeURIComponent(uid)}/flags`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder: targetFolder, is_starred: isStarred }),
    });
    for (const m of state.messages) {
      if (m.uid === uid && m.folder === targetFolder) m.is_starred = isStarred;
      if (m.thread_messages) {
        for (const tm of m.thread_messages) {
          if (tm.uid === uid && tm.folder === targetFolder) tm.is_starred = isStarred;
        }
      }
    }
    if (state.currentMessage?.uid === uid && state.currentMessage?.folder === targetFolder) {
      state.currentMessage.is_starred = isStarred;
      $("btn-toggle-star").innerHTML = isStarred ? ICONS.starFilled : ICONS.star;
      $("btn-toggle-star").style.color = isStarred ? "var(--star)" : "";
    }
    renderMessageList();
  } catch (err) {
    showToast(`Errore aggiornamento stella: ${err.message}`, "error");
  }
}

async function toggleReadCurrent() {
  const msg = state.currentMessage;
  if (!msg) return;
  const newRead = !msg.is_read;
  try {
    await api(`/api/messages/${encodeURIComponent(msg.uid)}/flags`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder: msg.folder, is_read: newRead }),
    });
    msg.is_read = newRead;
    for (const item of state.messages) {
      if (item.uid === msg.uid && item.folder === msg.folder) item.is_read = newRead;
    }
    $("toggle-read-label").textContent = newRead ? "Non letta" : "Letta";
    renderMessageList();
    refreshFolderCounts();
    showToast(newRead ? "Segnata come letta" : "Segnata come non letta", "success");
  } catch (err) {
    showToast(`Errore: ${err.message}`, "error");
  }
}

async function archiveCurrentMessage() {
  const msg = state.currentMessage;
  if (!msg) return;
  const neighbors = captureAdjacentMessageCandidates(msg.uid, msg.folder);
  try {
    await api("/api/messages/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: msg.folder,
        uids: [msg.uid],
        action: "archive",
      }),
    });
    await loadMessages();
    navigateAfterMessageRemoval(neighbors);
    refreshFolderCounts();
    showToast("Email archiviata", "success");
  } catch (err) {
    showToast(`Impossibile archiviare: ${err.message}`, "error");
  }
}

async function moveCurrentMessage(targetFolder) {
  const msg = state.currentMessage;
  if (!msg || !targetFolder) return;
  const neighbors = captureAdjacentMessageCandidates(msg.uid, msg.folder);
  try {
    await api("/api/messages/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: msg.folder,
        uids: [msg.uid],
        action: "move",
        target_folder: targetFolder,
      }),
    });
    await loadMessages();
    navigateAfterMessageRemoval(neighbors);
    refreshFolderCounts();
    showToast("Email spostata", "success");
  } catch (err) {
    showToast(`Impossibile spostare: ${err.message}`, "error");
  }
}

async function deleteCurrentMessage() {
  const msg = state.currentMessage;
  if (!msg) return;

  const isTrashFolder = state.folders.some(
    (f) => f.name === msg.folder && f.special === "\\Trash"
  );
  if (isTrashFolder || state.settings.confirm_before_trash) {
    const ok = await showConfirmDialog({
      title: isTrashFolder ? "Elimina definitivamente" : "Sposta nel Cestino",
      message: isTrashFolder
        ? "Questa email verrà eliminata definitivamente e non potrà più essere recuperata."
        : `Vuoi spostare "${(msg.subject || "questa email").slice(0, 80)}" nel Cestino?`,
      variant: "danger",
      icon: "trash",
      confirmLabel: isTrashFolder ? "Elimina definitivamente" : "Sposta nel Cestino",
      cancelLabel: "Annulla",
    });
    if (!ok) return;
  }

  const neighbors = captureAdjacentMessageCandidates(msg.uid, msg.folder);
  try {
    const params = new URLSearchParams({
      folder: msg.folder,
      permanent: isTrashFolder ? "true" : "false",
    });
    const res = await api(`/api/messages/${encodeURIComponent(msg.uid)}?${params.toString()}`, {
      method: "DELETE",
    });
    await loadMessages();
    navigateAfterMessageRemoval(neighbors);
    refreshFolderCounts();
    showToast(
      res.permanent ? "Email eliminata definitivamente" : "Email spostata nel Cestino",
      "success"
    );
  } catch (err) {
    showToast(`Errore eliminazione: ${err.message}`, "error");
  }
}

async function saveSingleAttachment(folder, uid, index) {
  try {
    const res = await api(`/api/messages/${encodeURIComponent(uid)}/attachments/${index}/save`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder }),
    });
    showToast(`Salvato: ${res.filename}`, "success", {
      label: "Apri cartella",
      onClick: () => openDownloadFolder(),
    });
  } catch (err) {
    showToast(`Errore salvataggio: ${err.message}`, "error");
  }
}

async function saveAllAttachments() {
  const msg = state.currentMessage;
  if (!msg) return;
  try {
    const res = await api(`/api/messages/${encodeURIComponent(msg.uid)}/attachments/save-all`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder: msg.folder }),
    });
    showToast(`Salvati ${res.saved.length} allegati su PC`, "success", {
      label: "Apri cartella",
      onClick: () => openDownloadFolder(),
    });
  } catch (err) {
    showToast(`Errore salvataggio allegati: ${err.message}`, "error");
  }
}

async function openDownloadFolder() {
  try {
    await api("/api/open-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
  } catch (err) {
    showToast(`Impossibile aprire la cartella: ${err.message}`, "error");
  }
}

/* ==================== COMPOSE (RICH HTML, DRAFTS, CONTACTS, DRAG & DROP) ==================== */

function cleanHtmlForQuoting(html) {
  if (!html) return "";
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
  tpl.content
    .querySelectorAll("style, script, head, meta, link, title, noscript, iframe, object")
    .forEach((el) => el.remove());
  return tpl.innerHTML.trim();
}

function buildSignatureHtml() {
  if (!state.signature || !state.signature.trim()) return "";
  const escaped = escapeHtml(state.signature.trim()).replace(/\n/g, "<br>");
  return `<div class="email-signature"><br>-- <br>${escaped}</div>`;
}

function placeCursorAtStart(el) {
  el.focus();
  const sel = window.getSelection();
  if (!sel) return;
  const range = document.createRange();
  range.setStart(el, 0);
  range.collapse(true);
  sel.removeAllRanges();
  sel.addRange(range);
}

function openComposeModal(mode = "new") {
  const msg = state.currentMessage;
  state.composeFiles = [];
  $("compose-files").value = "";
  renderComposeFiles();
  $("compose-error").classList.add("hidden");
  $("draft-status-label").textContent = "";
  $("forward-attachments-box").classList.add("hidden");
  $("forward-attachments-list").innerHTML = "";

  const editor = $("compose-editor");
  const sigHtml = buildSignatureHtml();

  const fromBadge = $("compose-from-badge");
  if (fromBadge && state.email) {
    const activeAcc = state.accounts.find((a) => a.email.toLowerCase() === state.email.toLowerCase());
    const accColor = safeColor(activeAcc?.color, state.email);
    const accLbl = activeAcc?.label || state.email.split("@")[0];
    fromBadge.innerHTML = `<span class="compose-from-dot" style="background:${accColor}"></span><span>Da: ${escapeHtml(accLbl)} &lt;${escapeHtml(state.email)}&gt;</span>`;
    fromBadge.classList.remove("hidden");
  } else if (fromBadge) {
    fromBadge.classList.add("hidden");
  }

  state.composeContext = {
    mode,
    inReplyTo: "",
    references: "",
    draftUid: "",
    forwardFolder: "",
    forwardUid: "",
    forwardAttachments: [],
    dirty: false,
  };

  if (mode === "new" || !msg) {
    $("compose-title").textContent = "Nuova email";
    $("compose-to").value = "";
    $("compose-cc").value = "";
    $("compose-bcc").value = "";
    $("compose-subject").value = "";
    editor.innerHTML = sigHtml ? `<div><br></div>${sigHtml}` : "";
  } else if (mode === "edit_draft") {
    $("compose-title").textContent = "Modifica bozza";
    $("compose-to").value = (msg.to || []).map((a) => a.email).filter(Boolean).join(", ");
    $("compose-cc").value = (msg.cc || []).map((a) => a.email).filter(Boolean).join(", ");
    $("compose-bcc").value = (msg.bcc || []).map((a) => a.email).filter(Boolean).join(", ");
    $("compose-subject").value = msg.subject === "(Nessun oggetto)" ? "" : msg.subject || "";
    if (msg.body_html && msg.body_html.trim()) {
      editor.innerHTML = cleanHtmlForQuoting(msg.body_html);
    } else {
      editor.innerHTML = escapeHtml(msg.body_text || "").replace(/\n/g, "<br>");
    }
    state.composeContext.draftUid = msg.uid;
    state.composeContext.inReplyTo = msg.in_reply_to || "";
    state.composeContext.references = msg.references || "";
  } else if (mode === "reply" || mode === "reply_all") {
    $("compose-title").textContent = mode === "reply_all" ? "Rispondi a tutti" : "Rispondi";
    const replyTarget = msg.reply_to?.length ? msg.reply_to : msg.from;
    const toEmails = replyTarget.map((a) => a.email).filter(Boolean);
    $("compose-to").value = toEmails.join(", ");

    if (mode === "reply_all") {
      const myEmail = state.email.toLowerCase();
      const ccSet = new Set();
      for (const list of [msg.to || [], msg.cc || []]) {
        for (const a of list) {
          if (a.email && a.email.toLowerCase() !== myEmail && !toEmails.includes(a.email)) {
            ccSet.add(a.email);
          }
        }
      }
      $("compose-cc").value = Array.from(ccSet).join(", ");
    } else {
      $("compose-cc").value = "";
    }

    $("compose-bcc").value = "";
    const subj = msg.subject || "";
    $("compose-subject").value = /^re:/i.test(subj) ? subj : `Re: ${subj}`;

    const quotedContent = msg.body_html?.trim()
      ? cleanHtmlForQuoting(msg.body_html)
      : escapeHtml(msg.body_text || "").replace(/\n/g, "<br>");
    const fromStr = escapeHtml(formatAddrList(msg.from));
    const dateStr = escapeHtml(msg.date_display || msg.date_raw);

    editor.innerHTML = `<div><br></div>${sigHtml}<br><div style="color:#64748b;font-size:12.5px;margin-bottom:4px;">Il ${dateStr}, ${fromStr} ha scritto:</div><blockquote>${quotedContent}</blockquote>`;

    state.composeContext.inReplyTo = msg.message_id || "";
    state.composeContext.references = [msg.references, msg.message_id].filter(Boolean).join(" ").trim();
  } else if (mode === "forward") {
    $("compose-title").textContent = "Inoltra email";
    $("compose-to").value = "";
    $("compose-cc").value = "";
    $("compose-bcc").value = "";
    const subj = msg.subject || "";
    $("compose-subject").value = /^(fwd|fw|i):/i.test(subj) ? subj : `Fwd: ${subj}`;

    const origHtml = msg.body_html?.trim()
      ? cleanHtmlForQuoting(msg.body_html)
      : escapeHtml(msg.body_text || "").replace(/\n/g, "<br>");
    const headerHtml = [
      "---------- Messaggio inoltrato ----------",
      `Da: ${escapeHtml(formatAddrList(msg.from))}`,
      `Data: ${escapeHtml(msg.date_display || msg.date_raw)}`,
      `Oggetto: ${escapeHtml(msg.subject)}`,
      `A: ${escapeHtml(formatAddrList(msg.to))}`,
    ].join("<br>");

    editor.innerHTML = `<div><br></div>${sigHtml}<br><div style="color:#64748b;font-size:12.5px;margin-bottom:8px;">${headerHtml}</div><div>${origHtml}</div>`;

    if (msg.attachments && msg.attachments.length) {
      state.composeContext.forwardFolder = msg.folder;
      state.composeContext.forwardUid = msg.uid;
      state.composeContext.forwardAttachments = msg.attachments;

      const listEl = $("forward-attachments-list");
      for (const att of msg.attachments) {
        const lbl = document.createElement("label");
        lbl.className = "forward-att-item";
        lbl.innerHTML = `<input type="checkbox" value="${att.index}" checked /> <span></span>`;
        lbl.querySelector("span").textContent = `${att.filename} (${formatBytes(att.size)})`;
        lbl.querySelector("input").onchange = updateComposeSizeMeter;
        listEl.appendChild(lbl);
      }
      $("forward-attachments-box").classList.remove("hidden");
    }
  }

  updateComposeSizeMeter();
  $("compose-modal").classList.remove("hidden");
  if (mode === "reply" || mode === "reply_all" || mode === "edit_draft") {
    placeCursorAtStart(editor);
  } else {
    $("compose-to").focus();
  }
}

async function requestCloseComposeModal(force = false) {
  if (!force && state.composeContext.dirty) {
    const ok = await showConfirmDialog({
      title: "Modifiche non inviate",
      message: "Hai del testo o degli allegati non ancora inviati. Vuoi chiudere la finestra scartando le modifiche?",
      variant: "warning",
      icon: "warning",
      confirmLabel: "Scarta modifiche",
      cancelLabel: "Continua a scrivere",
    });
    if (!ok) return;
  }
  hideAllContactSuggests();
  $("compose-modal").classList.add("hidden");
  state.composeContext.dirty = false;
}

function getTotalComposeAttachmentBytes() {
  let sum = state.composeFiles.reduce((acc, f) => acc + (f.size || 0), 0);
  if (state.composeContext.mode === "forward" && state.composeContext.forwardAttachments?.length) {
    const checkedIndices = new Set(
      Array.from($("forward-attachments-list").querySelectorAll("input[type='checkbox']:checked")).map(
        (cb) => Number(cb.value)
      )
    );
    for (const att of state.composeContext.forwardAttachments) {
      if (checkedIndices.has(att.index)) sum += att.size || 0;
    }
  }
  return sum;
}

function updateComposeSizeMeter() {
  const meter = $("compose-size-meter");
  if (!meter) return;
  const bytes = getTotalComposeAttachmentBytes();
  meter.textContent = `${formatBytes(bytes)} / 25 MB`;
  meter.classList.toggle("danger-text", bytes > MAX_ATTACHMENT_BYTES);
}

function addComposeFiles(fileList) {
  for (const file of fileList) {
    state.composeFiles.push(file);
    state.composeContext.dirty = true;
  }
  renderComposeFiles();
  updateComposeSizeMeter();
}

function renderComposeFiles() {
  const container = $("compose-file-list");
  container.innerHTML = "";
  state.composeFiles.forEach((file, idx) => {
    const chip = document.createElement("div");
    chip.className = "file-chip";
    chip.innerHTML = `<span></span><button type="button" title="Rimuovi">✕</button>`;
    chip.querySelector("span").textContent = `${file.name} (${formatBytes(file.size)})`;
    chip.querySelector("button").onclick = () => {
      state.composeFiles.splice(idx, 1);
      renderComposeFiles();
      updateComposeSizeMeter();
    };
    container.appendChild(chip);
  });
}

function buildComposeFormData() {
  const editor = $("compose-editor");
  const htmlContent = editor.innerHTML.trim();
  const plainText = (editor.innerText || editor.textContent || "").trim();

  const fd = new FormData();
  fd.append("to", $("compose-to").value.trim());
  fd.append("cc", $("compose-cc").value.trim());
  fd.append("bcc", $("compose-bcc").value.trim());
  fd.append("subject", $("compose-subject").value.trim());
  fd.append("body", plainText);
  fd.append("body_html", htmlContent);
  fd.append("in_reply_to", state.composeContext.inReplyTo || "");
  fd.append("references", state.composeContext.references || "");
  if (state.composeContext.draftUid) {
    fd.append("draft_uid", state.composeContext.draftUid);
  }

  if (state.composeContext.mode === "forward" && state.composeContext.forwardUid) {
    const checked = Array.from(
      $("forward-attachments-list").querySelectorAll("input[type='checkbox']:checked")
    ).map((cb) => cb.value);
    if (checked.length) {
      fd.append("forward_folder", state.composeContext.forwardFolder);
      fd.append("forward_uid", state.composeContext.forwardUid);
      fd.append("forward_attachment_indices", checked.join(","));
    }
  }

  for (const file of state.composeFiles) {
    fd.append("files", file, file.name);
  }
  return fd;
}

async function handleSaveDraft() {
  const errBox = $("compose-error");
  errBox.classList.add("hidden");
  if (getTotalComposeAttachmentBytes() > MAX_ATTACHMENT_BYTES) {
    errBox.textContent = "Gli allegati superano il limite massimo di 25 MB.";
    errBox.classList.remove("hidden");
    return;
  }

  const btn = $("compose-save-draft");
  btn.disabled = true;
  btn.textContent = "Salvataggio...";

  try {
    const fd = buildComposeFormData();
    const res = await api("/api/drafts", { method: "POST", body: fd });
    if (res.uid) {
      state.composeContext.draftUid = res.uid;
    }
    state.composeContext.dirty = false;
    $("draft-status-label").textContent = "Bozza salvata";
    showToast("Bozza salvata", "success");
    refreshFolderCounts();
    if (state.folders.some((f) => f.name === state.currentFolder && f.special === "\\Drafts")) {
      loadMessages({ silent: true });
    }
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Salva in Bozze";
  }
}

async function handleComposeSubmit(e) {
  e.preventDefault();
  const errBox = $("compose-error");
  errBox.classList.add("hidden");

  if (getTotalComposeAttachmentBytes() > MAX_ATTACHMENT_BYTES) {
    errBox.textContent = "Gli allegati superano il limite massimo di 25 MB.";
    errBox.classList.remove("hidden");
    return;
  }

  const sendBtn = $("compose-send");
  sendBtn.disabled = true;
  sendBtn.querySelector("span").textContent = "Invio in corso...";

  try {
    const fd = buildComposeFormData();
    await api("/api/send", { method: "POST", body: fd });
    state.composeContext.dirty = false;
    requestCloseComposeModal(true);
    showToast("Email inviata con successo!", "success");
    refreshFolderCounts();
    if (state.folders.some((f) => f.name === state.currentFolder && f.special === "\\Drafts")) {
      loadMessages({ silent: true });
      showReaderEmpty();
    }
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    sendBtn.disabled = false;
    sendBtn.querySelector("span").textContent = "Invia email";
  }
}

/* ==================== CONTACTS AUTOCOMPLETE ==================== */

function hideAllContactSuggests() {
  for (const id of ["suggest-to", "suggest-cc", "suggest-bcc"]) {
    const el = $(id);
    if (el) el.classList.add("hidden");
  }
}

function wireContactAutocomplete(inputId, suggestId) {
  const inp = $(inputId);
  const box = $(suggestId);
  if (!inp || !box) return;
  let timer = null;

  inp.addEventListener("input", () => {
    state.composeContext.dirty = true;
    clearTimeout(timer);
    const parts = inp.value.split(",");
    const lastToken = parts[parts.length - 1].trim();
    if (lastToken.length < 1) {
      box.classList.add("hidden");
      return;
    }
    timer = setTimeout(async () => {
      try {
        const res = await api(`/api/contacts?q=${encodeURIComponent(lastToken)}`);
        const contacts = res.contacts || [];
        if (!contacts.length) {
          box.classList.add("hidden");
          return;
        }
        box.innerHTML = "";
        for (const c of contacts) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "contact-suggest-item";
          const nameSpan = document.createElement("strong");
          nameSpan.textContent = c.name;
          const mailSpan = document.createElement("span");
          mailSpan.className = "muted small";
          mailSpan.textContent = c.email;
          btn.appendChild(nameSpan);
          btn.appendChild(mailSpan);
          btn.onclick = () => {
            parts[parts.length - 1] = c.name && c.name !== c.email ? `${c.name} <${c.email}>` : c.email;
            inp.value = parts.map((p) => p.trim()).filter(Boolean).join(", ") + ", ";
            box.classList.add("hidden");
            inp.focus();
          };
          box.appendChild(btn);
        }
        box.classList.remove("hidden");
      } catch (_err) {}
    }, 160);
  });
}

/* ==================== SENDERS & SUBJECTS GROUPING PAGE ==================== */

function populateSendersFolderSelect() {
  const sel = $("senders-folder-select");
  if (!sel) return;
  sel.innerHTML = "";
  for (const f of state.folders) {
    const opt = document.createElement("option");
    opt.value = f.name;
    opt.textContent = f.label;
    sel.appendChild(opt);
  }
}

function openSendersView(targetFolder = null) {
  const folder = targetFolder || state.currentFolder || "INBOX";
  state.sendersView.active = true;
  state.sendersView.folder = folder;

  const sel = $("senders-folder-select");
  if (sel) sel.value = folder;

  $("app-view").classList.add("mode-senders");
  $("list-pane").classList.add("hidden");
  $("resizer-list").classList.add("hidden");
  $("reader-pane").classList.add("hidden");
  $("senders-pane").classList.remove("hidden");
  $("btn-senders-view").classList.add("active");

  renderFolders();
  loadSendersGrouped();
}

function closeSendersView({ reloadList = true } = {}) {
  if (state.sendersView.abort) {
    state.sendersView.abort.abort();
  }
  state.sendersView.active = false;
  $("app-view").classList.remove("mode-senders");
  $("senders-pane").classList.add("hidden");
  $("list-pane").classList.remove("hidden");
  $("resizer-list").classList.remove("hidden");
  $("reader-pane").classList.remove("hidden");
  $("btn-senders-view").classList.remove("active");

  renderFolders();
  if (reloadList) {
    loadMessages({ silent: true });
  }
}

async function loadSendersGrouped() {
  if (state.sendersView.abort) {
    state.sendersView.abort.abort();
  }
  const controller = new AbortController();
  state.sendersView.abort = controller;
  const reqId = ++state.sendersView.reqSeq;

  state.sendersView.selectedUids.clear();
  updateSendersBulkBar();

  const treeEl = $("senders-tree-list");
  treeEl.innerHTML = `
    <div class="list-empty">
      <div class="spinner" style="margin:0 auto 12px"></div>
      <div>Scansione e raggruppamento delle email per mittente e oggetto in corso...</div>
    </div>`;
  $("senders-stats-text").textContent = "Analisi in corso...";

  const params = new URLSearchParams({
    folder: state.sendersView.folder,
    search: state.sendersView.imapQuery || "",
  });

  try {
    const data = await api(`/api/messages/grouped-by-sender?${params.toString()}`, {
      signal: controller.signal,
    });
    if (reqId !== state.sendersView.reqSeq) return;
    state.sendersView.data = data;
    renderSendersTree();
  } catch (err) {
    if (err.name === "AbortError") return;
    treeEl.innerHTML = "";
    const errDiv = document.createElement("div");
    errDiv.className = "list-empty danger-text";
    errDiv.textContent = err.message;
    treeEl.appendChild(errDiv);
  }
}

function getFilteredSortedSenders() {
  const rawList = state.sendersView.data?.senders || [];
  const q = (state.sendersView.filterText || "").trim().toLowerCase();
  const sortBy = state.sendersView.sortBy || "count_desc";

  const filtered = [];
  for (const s of rawList) {
    if (!q) {
      filtered.push({
        ...s,
        visibleSubjects: s.subjects,
        visibleCount: s.count,
        visibleSize: s.total_size,
      });
      continue;
    }

    const senderMatches =
      s.sender_email.toLowerCase().includes(q) || (s.sender_name || "").toLowerCase().includes(q);
    if (senderMatches) {
      filtered.push({
        ...s,
        visibleSubjects: s.subjects,
        visibleCount: s.count,
        visibleSize: s.total_size,
      });
    } else {
      const matchingSubjects = s.subjects.filter((sub) => sub.subject.toLowerCase().includes(q));
      if (matchingSubjects.length > 0) {
        const vCount = matchingSubjects.reduce((acc, x) => acc + x.count, 0);
        const vSize = matchingSubjects.reduce((acc, x) => acc + (x.total_size || 0), 0);
        filtered.push({
          ...s,
          visibleSubjects: matchingSubjects,
          visibleCount: vCount,
          visibleSize: vSize,
        });
      }
    }
  }

  filtered.sort((a, b) => {
    if (sortBy === "email_asc") {
      return a.sender_email.localeCompare(b.sender_email);
    }
    if (sortBy === "date_desc") {
      return (b.latest_date_iso || "").localeCompare(a.latest_date_iso || "");
    }
    if (sortBy === "size_desc") {
      return (b.visibleSize || 0) - (a.visibleSize || 0) || b.visibleCount - a.visibleCount;
    }
    return b.visibleCount - a.visibleCount || (b.latest_date_iso || "").localeCompare(a.latest_date_iso || "");
  });

  return filtered;
}

function getVisibleSendersAllUids(filteredSenders) {
  const out = [];
  for (const s of filteredSenders) {
    for (const sub of s.visibleSubjects) {
      for (const u of sub.uids) out.push(u);
    }
  }
  return out;
}

const SENDERS_CHUNK_SIZE = 80;

function updateSendersBulkBar(filteredSenders = null) {
  const selSet = state.sendersView.selectedUids;
  const count = selSet.size;
  const bar = $("senders-bulk-bar");
  const selectAllCb = $("senders-select-all");

  const visibleList = filteredSenders || state.sendersView.cachedFiltered || [];
  let totalVisibleUids = 0;
  let selectedVisibleCount = 0;
  for (const s of visibleList) {
    for (const sub of s.visibleSubjects) {
      totalVisibleUids += sub.uids.length;
      if (count > 0) {
        for (const u of sub.uids) {
          if (selSet.has(u)) selectedVisibleCount++;
        }
      }
    }
  }

  if (selectAllCb) {
    selectAllCb.checked = totalVisibleUids > 0 && selectedVisibleCount === totalVisibleUids;
    selectAllCb.indeterminate = selectedVisibleCount > 0 && selectedVisibleCount < totalVisibleUids;
  }

  if (count === 0) {
    bar.classList.add("hidden");
    return;
  }

  let selectedBytes = 0;
  for (const s of state.sendersView.data?.senders || []) {
    for (const sub of s.subjects) {
      let subSelCount = 0;
      for (const u of sub.uids) {
        if (selSet.has(u)) subSelCount++;
      }
      if (subSelCount === sub.uids.length) {
        selectedBytes += sub.total_size || 0;
      } else if (subSelCount > 0 && sub.uids.length > 0) {
        selectedBytes += Math.round(((sub.total_size || 0) * subSelCount) / sub.uids.length);
      }
    }
  }

  const isTrash = state.folders.some(
    (f) => f.name === state.sendersView.folder && f.special === "\\Trash"
  );
  $("senders-selected-count").textContent =
    count === 1 ? "1 email selezionata" : `${count} email selezionate`;
  $("senders-selected-size").textContent = selectedBytes > 0 ? `(${formatBytes(selectedBytes)})` : "";
  $("btn-senders-trash").classList.toggle("hidden", isTrash);
  $("btn-senders-trash-label").textContent = `Sposta nel Cestino (${count})`;
  bar.classList.remove("hidden");
}

function getSenderVisibleUids(sender) {
  if (!sender._visibleUids) {
    const arr = [];
    for (const sub of sender.visibleSubjects) {
      for (const u of sub.uids) arr.push(u);
    }
    sender._visibleUids = arr;
  }
  return sender._visibleUids;
}

function syncSendersSelectionInDom() {
  const selSet = state.sendersView.selectedUids;
  const treeEl = $("senders-tree-list");
  const cards = treeEl.querySelectorAll(".sender-card");

  cards.forEach((card) => {
    const idx = Number(card.dataset.senderIdx);
    const sender = state.sendersView.cachedFiltered[idx];
    if (!sender) return;

    const senderUids = getSenderVisibleUids(sender);
    let selInSender = 0;
    for (const u of senderUids) {
      if (selSet.has(u)) selInSender++;
    }

    card.classList.toggle("selected", selInSender > 0);
    const mainCb = card.querySelector(".sender-main-cb");
    if (mainCb) {
      mainCb.checked = senderUids.length > 0 && selInSender === senderUids.length;
      mainCb.indeterminate = selInSender > 0 && selInSender < senderUids.length;
    }

    const subRows = card.querySelectorAll(".sender-subject-row");
    subRows.forEach((sRow) => {
      const sIdx = Number(sRow.dataset.subIdx);
      const sub = sender.visibleSubjects[sIdx];
      if (!sub) return;
      let selSub = 0;
      for (const u of sub.uids) {
        if (selSet.has(u)) selSub++;
      }
      sRow.classList.toggle("selected", selSub > 0);
      const sCb = sRow.querySelector(".subject-row-cb");
      if (sCb) {
        sCb.checked = sub.uids.length > 0 && selSub === sub.uids.length;
        sCb.indeterminate = selSub > 0 && selSub < sub.uids.length;
      }
    });
  });

  updateSendersBulkBar(state.sendersView.cachedFiltered);
}

function buildSenderSubjectsBox(sender) {
  const selSet = state.sendersView.selectedUids;
  const subjBox = document.createElement("div");
  subjBox.className = "sender-subjects-box";

  sender.visibleSubjects.forEach((sub, sIdx) => {
    const sRow = document.createElement("div");
    sRow.dataset.subIdx = String(sIdx);

    let selSubCount = 0;
    for (const u of sub.uids) {
      if (selSet.has(u)) selSubCount++;
    }
    const subAllSelected = sub.uids.length > 0 && selSubCount === sub.uids.length;
    const subPartial = selSubCount > 0 && selSubCount < sub.uids.length;
    sRow.className = `sender-subject-row ${selSubCount > 0 ? "selected" : ""}`;

    const sCb = document.createElement("input");
    sCb.type = "checkbox";
    sCb.className = "row-checkbox subject-row-cb";
    sCb.checked = subAllSelected;
    sCb.indeterminate = subPartial;
    sCb.onchange = () => {
      if (sCb.checked) {
        for (const u of sub.uids) selSet.add(u);
      } else {
        for (const u of sub.uids) selSet.delete(u);
      }
      syncSendersSelectionInDom();
    };
    sRow.appendChild(sCb);

    const sTitle = document.createElement("span");
    sTitle.className = "subject-row-title";
    sTitle.textContent = sub.subject;
    sTitle.title = sub.subject;
    sRow.appendChild(sTitle);

    const sMeta = document.createElement("div");
    sMeta.className = "subject-row-meta";

    if (sub.latest_date_display) {
      const dSpan = document.createElement("span");
      dSpan.className = "muted small";
      dSpan.textContent = sub.latest_date_display;
      sMeta.appendChild(dSpan);
    }

    const sCount = document.createElement("span");
    sCount.className = "count-pill sm";
    sCount.textContent = sub.count === 1 ? "1 email" : `${sub.count} email`;
    sMeta.appendChild(sCount);

    const viewBtn = document.createElement("button");
    viewBtn.type = "button";
    viewBtn.className = "btn btn-ghost btn-xs";
    viewBtn.textContent = "Vedi";
    viewBtn.title = "Apri queste email nella vista posta";
    viewBtn.onclick = (ev) => {
      ev.stopPropagation();
      jumpToSenderSubjectInMailView(sender.sender_email, sub.subject);
    };
    sMeta.appendChild(viewBtn);

    sRow.appendChild(sMeta);
    attachEmailDragSource(
      sRow,
      state.sendersView.folder,
      sub.uids[0] || "",
      sub.subject,
      sub.uids
    );
    subjBox.appendChild(sRow);
  });

  return subjBox;
}

function buildSingleSenderCard(sender, idx, hasSubjectFilter) {
  const selSet = state.sendersView.selectedUids;
  const senderUids = getSenderVisibleUids(sender);
  let selInSender = 0;
  for (const u of senderUids) {
    if (selSet.has(u)) selInSender++;
  }
  const allSenderSelected = senderUids.length > 0 && selInSender === senderUids.length;
  const partialSenderSelected = selInSender > 0 && selInSender < senderUids.length;
  const isExpanded =
    state.sendersView.expandedSenders.has(sender.sender_email) ||
    (hasSubjectFilter && sender.visibleSubjects.length < sender.subjects.length);

  const card = document.createElement("div");
  card.className = `sender-card ${selInSender > 0 ? "selected" : ""}`;
  card.dataset.senderIdx = String(idx);

  const row = document.createElement("div");
  row.className = "sender-row";

  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.className = "row-checkbox sender-main-cb";
  cb.checked = allSenderSelected;
  cb.indeterminate = partialSenderSelected;
  cb.title = "Seleziona tutte le email di questo mittente";
  cb.onclick = (ev) => {
    ev.stopPropagation();
    if (cb.checked) {
      for (const u of senderUids) selSet.add(u);
    } else {
      for (const u of senderUids) selSet.delete(u);
    }
    syncSendersSelectionInDom();
  };
  row.appendChild(cb);

  const av = document.createElement("div");
  av.className = "msg-avatar";
  av.style.background = avatarColor(sender.sender_email);
  av.textContent = (sender.sender_name || sender.sender_email || "?")[0].toUpperCase();
  row.appendChild(av);

  const info = document.createElement("div");
  info.className = "sender-main-info";

  const titleLine = document.createElement("div");
  titleLine.className = "sender-title-line";

  const nameEl = document.createElement("span");
  nameEl.className = "sender-display-name";
  nameEl.textContent = sender.sender_name || sender.sender_email;

  const emailEl = document.createElement("span");
  emailEl.className = "sender-email-addr";
  emailEl.textContent =
    sender.sender_name && sender.sender_name.toLowerCase() !== sender.sender_email.toLowerCase()
      ? `<${sender.sender_email}>`
      : sender.sender_email;

  titleLine.appendChild(nameEl);
  titleLine.appendChild(emailEl);

  const subMeta = document.createElement("div");
  subMeta.className = "sender-sub-meta";
  const objWord =
    sender.visibleSubjects.length === 1
      ? "1 oggetto unico"
      : `${sender.visibleSubjects.length} oggetti diversi`;
  subMeta.textContent = `${objWord} · ${formatBytes(sender.visibleSize)}${sender.latest_date_display ? ` · Ultima: ${sender.latest_date_display}` : ""}`;

  info.appendChild(titleLine);
  info.appendChild(subMeta);
  row.appendChild(info);

  const rightMeta = document.createElement("div");
  rightMeta.className = "sender-right-meta";

  if (sender.unread_count > 0) {
    const unreadPill = document.createElement("span");
    unreadPill.className = "unread-pill";
    unreadPill.textContent = `${sender.unread_count} non lette`;
    rightMeta.appendChild(unreadPill);
  }

  const countBadge = document.createElement("span");
  countBadge.className = "count-pill";
  countBadge.textContent = sender.visibleCount === 1 ? "1 email" : `${sender.visibleCount} email`;
  rightMeta.appendChild(countBadge);

  const expBtn = document.createElement("button");
  expBtn.type = "button";
  expBtn.className = `thread-expand-btn ${isExpanded ? "expanded" : ""}`;
  expBtn.title = isExpanded ? "Comprimi oggetti" : "Mostra raggruppamento per oggetto";
  expBtn.innerHTML = `${ICONS.chevronRight}<span>Oggetti (${sender.visibleSubjects.length})</span>`;

  const toggleThisCard = () => {
    const currentlyOpen = card.querySelector(".sender-subjects-box") !== null;
    if (currentlyOpen) {
      state.sendersView.expandedSenders.delete(sender.sender_email);
      card.querySelector(".sender-subjects-box")?.remove();
      expBtn.classList.remove("expanded");
    } else {
      state.sendersView.expandedSenders.add(sender.sender_email);
      card.appendChild(buildSenderSubjectsBox(sender));
      expBtn.classList.add("expanded");
    }
  };

  expBtn.onclick = (ev) => {
    ev.stopPropagation();
    toggleThisCard();
  };
  rightMeta.appendChild(expBtn);

  const delQuickBtn = document.createElement("button");
  delQuickBtn.type = "button";
  delQuickBtn.className = "icon-btn danger-text";
  delQuickBtn.title = `Elimina tutte le ${senderUids.length} email di ${sender.sender_email}`;
  delQuickBtn.innerHTML = ICONS.trashSm;
  delQuickBtn.onclick = (ev) => {
    ev.stopPropagation();
    deleteSpecificUidsFromSendersView(senderUids, `di ${sender.sender_email}`, false);
  };
  rightMeta.appendChild(delQuickBtn);

  row.appendChild(rightMeta);
  attachEmailDragSource(
    row,
    state.sendersView.folder,
    senderUids[0] || "",
    `${sender.sender_email} (${senderUids.length})`,
    senderUids
  );
  row.onclick = () => toggleThisCard();
  card.appendChild(row);

  if (isExpanded) {
    card.appendChild(buildSenderSubjectsBox(sender));
  }

  return card;
}

function appendNextSendersChunk() {
  const treeEl = $("senders-tree-list");
  const list = state.sendersView.cachedFiltered || [];
  const start = state.sendersView.renderedCount;
  if (start >= list.length) return;

  const existingMoreBtn = document.getElementById("btn-load-more-senders");
  if (existingMoreBtn) existingMoreBtn.remove();

  const end = Math.min(list.length, start + SENDERS_CHUNK_SIZE);
  const hasSubjectFilter = Boolean((state.sendersView.filterText || "").trim());
  const frag = document.createDocumentFragment();

  for (let i = start; i < end; i++) {
    frag.appendChild(buildSingleSenderCard(list[i], i, hasSubjectFilter));
  }
  state.sendersView.renderedCount = end;

  if (end < list.length) {
    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.id = "btn-load-more-senders";
    moreBtn.className = "btn btn-secondary btn-full";
    moreBtn.style.marginTop = "8px";
    moreBtn.textContent = `Mostra altri mittenti (${end} di ${list.length})`;
    moreBtn.onclick = () => appendNextSendersChunk();
    frag.appendChild(moreBtn);
  }

  treeEl.appendChild(frag);
}

function renderSendersTree() {
  const treeEl = $("senders-tree-list");
  treeEl.innerHTML = "";

  const data = state.sendersView.data;
  if (!data) return;

  const filteredSenders = getFilteredSortedSenders();
  state.sendersView.cachedFiltered = filteredSenders;
  state.sendersView.renderedCount = 0;

  const visibleSubjGroups = filteredSenders.reduce((acc, s) => acc + s.visibleSubjects.length, 0);
  const visibleMsgs = filteredSenders.reduce((acc, s) => acc + s.visibleCount, 0);

  $("senders-stats-text").textContent =
    `Email analizzate: ${data.scanned_messages} · Mittenti mostrati: ${filteredSenders.length} · Raggruppamenti oggetto: ${visibleSubjGroups} (${visibleMsgs} email)`;

  updateEmptyTrashButtonsVisibility();
  updateSendersBulkBar(filteredSenders);

  if (!filteredSenders.length) {
    treeEl.innerHTML = `<div class="list-empty">Nessun raggruppamento trovato per i criteri selezionati.</div>`;
    return;
  }

  appendNextSendersChunk();
}

function jumpToSenderSubjectInMailView(senderEmail, subject) {
  const folder = state.sendersView.folder;
  const folderObj = state.folders.find((f) => f.name === folder);
  closeSendersView({ reloadList: false });
  state.currentFolder = folder;
  state.currentFolderLabel = folderObj?.label || folder;
  $("current-folder-title").textContent = state.currentFolderLabel;
  const safeSubj = subject === "(Nessun oggetto)" ? "" : ` subject:"${subject.replace(/"/g, "")}"`;
  const q = senderEmail.includes("@") ? `from:${senderEmail}${safeSubj}` : subject;
  state.search = q;
  $("search-input").value = q;
  state.page = 1;
  renderFolders();
  loadMessages();
}

function pruneDeletedUidsFromSendersData(deletedUids) {
  if (!state.sendersView.data) return;
  const delSet = new Set(deletedUids.map(String));
  for (const u of delSet) {
    state.sendersView.selectedUids.delete(u);
  }

  const nextSenders = [];
  let totalScanned = 0;
  let totalSubjects = 0;

  for (const s of state.sendersView.data.senders) {
    const nextSubs = [];
    let sCount = 0;
    let sSize = 0;
    let sUnread = 0;

    for (const sub of s.subjects) {
      const prevLen = sub.uids.length;
      const remUids = sub.uids.filter((u) => !delSet.has(String(u)));
      if (!remUids.length) continue;
      const ratio = prevLen > 0 ? remUids.length / prevLen : 1;
      const nextSub = {
        ...sub,
        uids: remUids,
        count: remUids.length,
        total_size: Math.round((sub.total_size || 0) * ratio),
        unread_count: Math.min(sub.unread_count || 0, remUids.length),
      };
      nextSubs.push(nextSub);
      sCount += nextSub.count;
      sSize += nextSub.total_size;
      sUnread += nextSub.unread_count;
    }

    if (nextSubs.length > 0) {
      nextSenders.push({
        ...s,
        subjects: nextSubs,
        subjects_count: nextSubs.length,
        count: sCount,
        total_size: sSize,
        unread_count: sUnread,
      });
      totalScanned += sCount;
      totalSubjects += nextSubs.length;
    }
  }

  state.sendersView.data.senders = nextSenders;
  state.sendersView.data.scanned_messages = totalScanned;
  state.sendersView.data.senders_count = nextSenders.length;
  state.sendersView.data.subjects_count = totalSubjects;
}

async function deleteSpecificUidsFromSendersView(uids, contextLabel, forcePermanent = false) {
  if (!uids.length) return;
  const folder = state.sendersView.folder;
  const isTrash = state.folders.some((f) => f.name === folder && f.special === "\\Trash");
  const permanent = forcePermanent || isTrash;

  const countLabel = uids.length === 1 ? "1 email" : `${uids.length} email`;
  const ok = await showConfirmDialog({
    title: permanent ? "Eliminazione definitiva in blocco" : "Sposta in blocco nel Cestino",
    message: permanent
      ? `Stai per eliminare definitivamente ${countLabel} ${contextLabel}. L'azione è irreversibile.`
      : `Vuoi spostare nel Cestino ${countLabel} ${contextLabel}?`,
    variant: "danger",
    icon: "trash",
    confirmLabel: permanent ? `Elimina ${countLabel}` : `Sposta nel Cestino (${uids.length})`,
    cancelLabel: "Annulla",
  });
  if (!ok) return;

  const trashBtn = $("btn-senders-trash");
  const permBtn = $("btn-senders-delete-perm");
  trashBtn.disabled = true;
  permBtn.disabled = true;

  try {
    await api("/api/messages/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder,
        uids,
        action: permanent ? "delete_permanent" : "trash",
      }),
    });

    pruneDeletedUidsFromSendersData(uids);
    renderSendersTree();
    refreshFolderCounts();

    showToast(
      permanent
        ? `${uids.length} email eliminate definitivamente`
        : `${uids.length} email spostate nel Cestino`,
      "success"
    );
  } catch (err) {
    showToast(`Errore durante l'eliminazione in blocco: ${err.message}`, "error");
  } finally {
    trashBtn.disabled = false;
    permBtn.disabled = false;
  }
}

/* ==================== KEYBOARD NAVIGATION & SHORTCUTS ==================== */

function navigateListByDelta(delta) {
  if (!state.messages.length) return;
  const idx = state.messages.findIndex((m) => msgKey(m.folder, m.uid) === state.selectedKey);
  let nextIdx = idx === -1 ? 0 : idx + delta;
  nextIdx = Math.max(0, Math.min(state.messages.length - 1, nextIdx));
  const target = state.messages[nextIdx];
  if (target) {
    openMessage(target.uid, target.folder, target.thread_id);
  }
}

function closeEmailContextMenu() {
  const existing = document.getElementById("email-context-menu");
  if (existing) existing.remove();
}

function openEmailContextMenu(clientX, clientY, m, sourceFolder, anchorUid) {
  closeEmailContextMenu();
  const menu = document.createElement("div");
  menu.id = "email-context-menu";
  menu.className = "custom-context-menu";

  const addAction = (label, onClick, danger = false) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `ctx-menu-item ${danger ? "danger" : ""}`;
    btn.textContent = label;
    btn.onclick = (ev) => {
      ev.stopPropagation();
      closeEmailContextMenu();
      onClick();
    };
    menu.appendChild(btn);
  };

  const addSep = () => {
    const s = document.createElement("div");
    s.className = "ctx-menu-sep";
    menu.appendChild(s);
  };

  addAction("Apri email", () => openMessage(m.uid, m.folder, m.thread_id));
  addAction(m.is_read ? "Segna come non letta" : "Segna come letta", async () => {
    try {
      await api("/api/messages/bulk", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          folder: sourceFolder,
          uids: [anchorUid],
          action: m.is_read ? "mark_unread" : "mark_read",
        }),
      });
      await loadMessages({ silent: true });
      refreshFolderCounts();
    } catch (err) {
      showToast(`Errore: ${err.message}`, "error");
    }
  });
  addAction(m.is_starred ? "Rimuovi stella" : "Segna come speciale", () =>
    toggleStar(m.uid, !m.is_starred, m.folder)
  );
  addSep();
  addAction("Archivia", () =>
    performFolderDrop(sourceFolder, [anchorUid], {
      action: "archive",
      targetFolder: "",
      toastDone: () => "Email archiviata",
      removesFromCurrent: true,
    })
  );
  addAction(
    "Sposta nel Cestino",
    () =>
      performFolderDrop(sourceFolder, [anchorUid], {
        action: "trash",
        targetFolder: "",
        toastDone: () => "Email spostata nel Cestino",
        removesFromCurrent: true,
      }),
    true
  );

  document.body.appendChild(menu);
  const x = Math.min(window.innerWidth - 220, clientX);
  const y = Math.min(window.innerHeight - 210, clientY);
  menu.style.left = `${Math.max(8, x)}px`;
  menu.style.top = `${Math.max(8, y)}px`;
}

function isTypingInField(target) {
  if (!target) return false;
  const tag = (target.tagName || "").toLowerCase();
  return tag === "input" || tag === "textarea" || tag === "select" || target.isContentEditable;
}

/* ==================== EVENT WIRING ==================== */

document.addEventListener("DOMContentLoaded", () => {
  $("login-form").addEventListener("submit", handleLoginSubmit);
  document.querySelectorAll("[data-login-provider]").forEach((btn) => {
    btn.addEventListener("click", () => {
      cancelOutlookOAuthFlow();
      setLoginProvider(btn.dataset.loginProvider);
    });
  });
  document.querySelectorAll("[data-add-provider]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.oauthFlow && state.oauthFlow.context === "add") cancelOutlookOAuthFlow();
      setAddAccountProvider(btn.dataset.addProvider);
    });
  });
  $("login-email").addEventListener("input", (e) => {
    const detected = detectProviderFromEmail(e.target.value);
    if (detected && detected !== state.loginProvider) setLoginProvider(detected);
  });
  $("add-acc-email").addEventListener("input", (e) => {
    const detected = detectProviderFromEmail(e.target.value);
    if (detected && detected !== state.addAccountProvider) setAddAccountProvider(detected);
  });
  $("login-oauth-open").addEventListener("click", () => openOutlookVerificationPage("login"));
  $("login-oauth-cancel").addEventListener("click", cancelOutlookOAuthFlow);
  $("add-acc-oauth-open").addEventListener("click", () => openOutlookVerificationPage("add"));
  $("toggle-password").addEventListener("click", () => {
    const inp = $("login-password");
    inp.type = inp.type === "password" ? "text" : "password";
  });

  $("account-switcher-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    toggleAccountMenu();
  });
  document.addEventListener("click", (e) => {
    closeEmailContextMenu();
    const menu = $("account-menu");
    if (!menu.classList.contains("hidden") && !menu.contains(e.target)) {
      closeAccountMenu();
    }
    if (!e.target.closest(".autocomplete-wrap")) {
      hideAllContactSuggests();
    }
  });
  document.addEventListener("contextmenu", (e) => {
    if (!isTypingInField(e.target)) {
      e.preventDefault();
    }
  });

  document.querySelectorAll("[data-login-cid-mode]").forEach((btn) => {
    btn.addEventListener("click", () => setCidModeUI("login", btn.dataset.loginCidMode));
  });
  document.querySelectorAll("[data-add-cid-mode]").forEach((btn) => {
    btn.addEventListener("click", () => setCidModeUI("add", btn.dataset.addCidMode));
  });

  $("btn-login-settings")?.addEventListener("click", () => openSettingsModal("general"));
  $("btn-general-settings")?.addEventListener("click", () => openSettingsModal("general"));
  $("btn-menu-general-settings")?.addEventListener("click", () => openSettingsModal("general"));
  $("btn-account-settings").addEventListener("click", () => openSettingsModal("accounts"));
  $("settings-modal-close").addEventListener("click", closeSettingsModal);
  $("settings-cancel").addEventListener("click", closeSettingsModal);
  $("settings-form").addEventListener("submit", handleSettingsSubmit);

  document.querySelectorAll("[data-settings-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchSettingsTab(btn.dataset.settingsTab));
  });
  $("settings-custom-color")?.addEventListener("input", (e) => {
    selectAccountEditorColor(e.target.value);
  });
  $("settings-label")?.addEventListener("input", (e) => {
    const selEmail = state.settingsEditor.selectedEmail;
    const draft = selEmail ? state.settingsEditor.draftsByEmail.get(selEmail.toLowerCase()) : null;
    if (draft) {
      draft.label = e.target.value.trim() || draft.email.split("@")[0];
      $("settings-acc-avatar-preview").textContent = (draft.label || "?")[0].toUpperCase();
      renderSettingsAccountPills();
    }
  });
  $("btn-settings-add-account")?.addEventListener("click", () => {
    closeSettingsModal();
    if (state.email) {
      openAddAccountModal();
    } else {
      $("login-email")?.focus();
    }
  });
  $("cfg-cid-mode-default")?.addEventListener("change", syncMicrosoftSettingsRadioCards);
  $("cfg-cid-mode-custom")?.addEventListener("change", syncMicrosoftSettingsRadioCards);
  document.querySelectorAll(".secret-no-copy").forEach((inp) => {
    for (const evtName of ["copy", "cut", "dragstart"]) {
      inp.addEventListener(evtName, (ev) => ev.preventDefault());
    }
  });
  $("btn-test-notification")?.addEventListener("click", handleSendTestNotification);
  $("btn-clear-msg-cache")?.addEventListener("click", () => handleClearLocalCache("messages"));
  $("btn-clear-contacts-cache")?.addEventListener("click", () => handleClearLocalCache("contacts"));

  $("btn-add-account").addEventListener("click", openAddAccountModal);
  $("account-modal-close").addEventListener("click", closeAddAccountModal);
  $("account-modal-cancel").addEventListener("click", closeAddAccountModal);
  $("add-account-form").addEventListener("submit", handleAddAccountSubmit);
  $("btn-shutdown-server").addEventListener("click", handleShutdownServer);

  $("btn-compose").addEventListener("click", () => openComposeModal("new"));
  $("btn-senders-view").addEventListener("click", () => {
    if (state.sendersView.active) {
      closeSendersView();
    } else {
      openSendersView(state.currentFolder);
    }
  });
  $("btn-close-senders-view").addEventListener("click", () => closeSendersView());
  $("senders-scan-form").addEventListener("submit", (e) => {
    e.preventDefault();
    state.sendersView.folder = $("senders-folder-select").value || state.currentFolder;
    state.sendersView.imapQuery = $("senders-imap-query").value.trim();
    loadSendersGrouped();
  });
  $("senders-folder-select").addEventListener("change", (e) => {
    state.sendersView.folder = e.target.value || "INBOX";
    loadSendersGrouped();
  });
  let sendersFilterTimer = null;
  $("senders-filter-input").addEventListener("input", (e) => {
    clearTimeout(sendersFilterTimer);
    sendersFilterTimer = setTimeout(() => {
      state.sendersView.filterText = e.target.value;
      renderSendersTree();
    }, 90);
  });
  $("senders-filter-input").addEventListener("search", (e) => {
    clearTimeout(sendersFilterTimer);
    state.sendersView.filterText = e.target.value;
    renderSendersTree();
  });
  $("senders-sort-select").addEventListener("change", (e) => {
    state.sendersView.sortBy = e.target.value;
    renderSendersTree();
  });
  $("btn-expand-all-senders").addEventListener("click", () => {
    const list = state.sendersView.cachedFiltered || [];
    for (const s of list) {
      state.sendersView.expandedSenders.add(s.sender_email);
    }
    const cards = $("senders-tree-list").querySelectorAll(".sender-card");
    cards.forEach((card) => {
      const idx = Number(card.dataset.senderIdx);
      const sender = list[idx];
      if (sender && !card.querySelector(".sender-subjects-box")) {
        card.appendChild(buildSenderSubjectsBox(sender));
        card.querySelector(".thread-expand-btn")?.classList.add("expanded");
      }
    });
  });
  $("btn-collapse-all-senders").addEventListener("click", () => {
    state.sendersView.expandedSenders.clear();
    const cards = $("senders-tree-list").querySelectorAll(".sender-card");
    cards.forEach((card) => {
      card.querySelector(".sender-subjects-box")?.remove();
      card.querySelector(".thread-expand-btn")?.classList.remove("expanded");
    });
  });
  $("senders-select-all").addEventListener("change", (e) => {
    const visibleUids = getVisibleSendersAllUids(state.sendersView.cachedFiltered || []);
    if (e.target.checked) {
      for (const u of visibleUids) state.sendersView.selectedUids.add(u);
    } else {
      for (const u of visibleUids) state.sendersView.selectedUids.delete(u);
    }
    syncSendersSelectionInDom();
  });
  $("btn-senders-clear-sel").addEventListener("click", () => {
    state.sendersView.selectedUids.clear();
    syncSendersSelectionInDom();
  });
  $("senders-tree-list").addEventListener("scroll", (e) => {
    const el = e.target;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 320) {
      appendNextSendersChunk();
    }
  });
  $("btn-senders-trash").addEventListener("click", () => {
    const uids = Array.from(state.sendersView.selectedUids);
    deleteSpecificUidsFromSendersView(uids, "selezionate", false);
  });
  $("btn-senders-delete-perm").addEventListener("click", () => {
    const uids = Array.from(state.sendersView.selectedUids);
    deleteSpecificUidsFromSendersView(uids, "selezionate", true);
  });
  $("btn-theme").addEventListener("click", toggleTheme);
  $("btn-open-downloads").addEventListener("click", openDownloadFolder);
  $("btn-shortcuts").addEventListener("click", () => $("shortcuts-modal").classList.remove("hidden"));
  $("shortcuts-close").addEventListener("click", () => $("shortcuts-modal").classList.add("hidden"));
  $("btn-logout").addEventListener("click", handleLogout);

  $("btn-notifications").addEventListener("click", toggleDesktopNotifications);
  $("btn-toggle-threads").addEventListener("click", toggleThreadGrouping);
  $("btn-refresh").addEventListener("click", () => {
    loadMessages();
    refreshFolderCounts();
  });

  $("search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    state.search = $("search-input").value.trim();
    state.page = 1;
    loadMessages();
  });
  $("search-input").addEventListener("search", () => {
    if (!$("search-input").value.trim() && state.search) {
      state.search = "";
      state.page = 1;
      loadMessages();
    }
  });

  // Selezione multipla (Bulk)
  $("select-all-checkbox").addEventListener("change", (e) => {
    if (e.target.checked) {
      for (const m of state.messages) state.checkedUids.add(m.uid);
    } else {
      state.checkedUids.clear();
    }
    renderMessageList();
    updateBulkBar();
  });
  $("bulk-archive").addEventListener("click", () => runBulkAction("archive"));
  $("bulk-read").addEventListener("click", () => runBulkAction("mark_read"));
  $("bulk-unread").addEventListener("click", () => runBulkAction("mark_unread"));
  $("bulk-spam").addEventListener("click", () => runBulkAction("spam"));
  $("bulk-delete").addEventListener("click", () => runBulkAction("trash"));
  $("bulk-move-select").addEventListener("change", (e) => {
    const val = e.target.value;
    e.target.value = "";
    if (val) runBulkAction("move", val);
  });

  $("btn-empty-trash").addEventListener("click", handleEmptyTrash);
  $("btn-senders-empty-trash").addEventListener("click", handleEmptyTrash);
  $("btn-prev-page").addEventListener("click", () => {
    if (state.page > 1) {
      state.page -= 1;
      loadMessages();
    }
  });
  $("btn-next-page").addEventListener("click", () => {
    if (state.page * state.pageSize < state.total) {
      state.page += 1;
      loadMessages();
    }
  });

  // Azioni Reader
  $("btn-edit-draft").addEventListener("click", () => openComposeModal("edit_draft"));
  $("btn-reply").addEventListener("click", () => openComposeModal("reply"));
  $("btn-reply-all").addEventListener("click", () => openComposeModal("reply_all"));
  $("btn-forward").addEventListener("click", () => openComposeModal("forward"));
  $("btn-archive").addEventListener("click", archiveCurrentMessage);
  $("reader-move-select").addEventListener("change", (e) => {
    const val = e.target.value;
    e.target.value = "";
    if (val) moveCurrentMessage(val);
  });
  $("btn-toggle-read").addEventListener("click", toggleReadCurrent);
  $("btn-toggle-star").addEventListener("click", () => {
    if (state.currentMessage) {
      toggleStar(state.currentMessage.uid, !state.currentMessage.is_starred, state.currentMessage.folder);
    }
  });
  $("btn-delete").addEventListener("click", deleteCurrentMessage);
  $("btn-allow-images").addEventListener("click", () => {
    if (state.currentMessage) {
      openMessage(
        state.currentMessage.uid,
        state.currentMessage.folder,
        state.currentMessage.thread_id,
        true
      );
    }
  });

  $("btn-save-all-att").addEventListener("click", saveAllAttachments);
  $("btn-open-att-folder").addEventListener("click", openDownloadFolder);
  $("preview-close").addEventListener("click", closeAttachmentPreview);

  // Editor Rich Text & Compose
  document.querySelectorAll(".fmt-btn[data-cmd]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.execCommand(btn.dataset.cmd, false, null);
      $("compose-editor").focus();
      state.composeContext.dirty = true;
    });
  });
  $("btn-insert-link").addEventListener("click", async () => {
    const sel = window.getSelection();
    const savedRange = sel && sel.rangeCount > 0 ? sel.getRangeAt(0).cloneRange() : null;
    const url = await showPromptDialog({
      title: "Inserisci collegamento web",
      message: "Incolla o digita l'indirizzo completo (URL) da collegare al testo selezionato:",
      variant: "primary",
      icon: "link",
      inputDefault: "https://",
      inputPlaceholder: "https://esempio.com",
      confirmLabel: "Inserisci link",
      cancelLabel: "Annulla",
    });
    if (url && /^https?:\/\//i.test(url.trim())) {
      const editor = $("compose-editor");
      editor.focus();
      if (savedRange) {
        const curSel = window.getSelection();
        curSel.removeAllRanges();
        curSel.addRange(savedRange);
      }
      document.execCommand("createLink", false, url.trim());
      state.composeContext.dirty = true;
    }
  });
  $("compose-editor").addEventListener("input", () => {
    state.composeContext.dirty = true;
  });
  $("compose-subject").addEventListener("input", () => {
    state.composeContext.dirty = true;
  });

  wireContactAutocomplete("compose-to", "suggest-to");
  wireContactAutocomplete("compose-cc", "suggest-cc");
  wireContactAutocomplete("compose-bcc", "suggest-bcc");

  // Drag & Drop allegati sulla finestra Compose
  const composeCard = $("compose-card");
  const dropOverlay = $("compose-drop-overlay");
  let dragDepth = 0;
  composeCard.addEventListener("dragenter", (e) => {
    if (e.dataTransfer?.types?.includes("Files")) {
      e.preventDefault();
      dragDepth++;
      dropOverlay.classList.remove("hidden");
    }
  });
  composeCard.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types?.includes("Files")) {
      e.preventDefault();
    }
  });
  composeCard.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dropOverlay.classList.add("hidden");
  });
  composeCard.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    dropOverlay.classList.add("hidden");
    if (e.dataTransfer?.files?.length) {
      addComposeFiles(e.dataTransfer.files);
    }
  });

  $("compose-close").addEventListener("click", () => requestCloseComposeModal(false));
  $("compose-cancel").addEventListener("click", () => requestCloseComposeModal(false));
  $("compose-save-draft").addEventListener("click", handleSaveDraft);
  $("compose-form").addEventListener("submit", handleComposeSubmit);
  $("compose-files").addEventListener("change", (e) => {
    if (e.target.files?.length) addComposeFiles(e.target.files);
    e.target.value = "";
  });

  // Scorciatoie da tastiera globali
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("dialog-modal").classList.contains("hidden")) {
        e.preventDefault();
        closeAppDialog(false);
        return;
      }
      if (!$("preview-modal").classList.contains("hidden")) {
        closeAttachmentPreview();
        return;
      }
      if (!$("shortcuts-modal").classList.contains("hidden")) {
        $("shortcuts-modal").classList.add("hidden");
        return;
      }
      if (!$("settings-modal").classList.contains("hidden")) {
        closeSettingsModal();
        return;
      }
      if (!$("account-modal").classList.contains("hidden")) {
        closeAddAccountModal();
        return;
      }
      if (!$("compose-modal").classList.contains("hidden")) {
        requestCloseComposeModal(false);
        return;
      }
      closeAccountMenu();
      return;
    }

    // Ctrl+Invio invia l'email se la modale compose è aperta
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !$("compose-modal").classList.contains("hidden")) {
      e.preventDefault();
      $("compose-form").requestSubmit();
      return;
    }

    // Non attivare scorciatoie singole se non connesso, se una modale è aperta o si sta scrivendo
    const anyModalOpen =
      !$("dialog-modal").classList.contains("hidden") ||
      !$("compose-modal").classList.contains("hidden") ||
      !$("account-modal").classList.contains("hidden") ||
      !$("settings-modal").classList.contains("hidden") ||
      !$("preview-modal").classList.contains("hidden") ||
      !$("shortcuts-modal").classList.contains("hidden");
    if (!state.email || anyModalOpen || isTypingInField(e.target) || e.ctrlKey || e.altKey || e.metaKey) {
      return;
    }

    switch (e.key) {
      case "?":
        e.preventDefault();
        $("shortcuts-modal").classList.remove("hidden");
        break;
      case ",":
        e.preventDefault();
        openSettingsModal("general");
        break;
      case "/":
        e.preventDefault();
        $("search-input").focus();
        break;
      case "c":
      case "C":
        e.preventDefault();
        openComposeModal("new");
        break;
      case "j":
      case "J":
      case "ArrowDown":
        e.preventDefault();
        navigateListByDelta(1);
        break;
      case "k":
      case "K":
      case "ArrowUp":
        e.preventDefault();
        navigateListByDelta(-1);
        break;
      case "r":
      case "R":
        if (state.currentMessage) {
          e.preventDefault();
          openComposeModal("reply");
        }
        break;
      case "a":
      case "A":
        if (state.currentMessage) {
          e.preventDefault();
          openComposeModal("reply_all");
        }
        break;
      case "f":
      case "F":
        if (state.currentMessage) {
          e.preventDefault();
          openComposeModal("forward");
        }
        break;
      case "e":
      case "E":
        if (state.currentMessage) {
          e.preventDefault();
          archiveCurrentMessage();
        }
        break;
      case "s":
      case "S":
        if (state.currentMessage) {
          e.preventDefault();
          toggleStar(
            state.currentMessage.uid,
            !state.currentMessage.is_starred,
            state.currentMessage.folder
          );
        }
        break;
      case "u":
      case "U":
        if (state.currentMessage) {
          e.preventDefault();
          toggleReadCurrent();
        }
        break;
      case "Delete":
        if (state.currentMessage) {
          e.preventDefault();
          deleteCurrentMessage();
        }
        break;
    }
  });

  initApp();
});
