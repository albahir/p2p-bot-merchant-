"use client";

export type AppNotificationTone = "info" | "success" | "warning" | "error";

export interface AppNotificationItem {
  id: string;
  title: string;
  message: string;
  details?: string[];
  tone: AppNotificationTone;
  status: "pending" | "classified";
  href?: string;
  createdAt: string;
}

const STORAGE_KEY = "p2p_app_notifications_v1";
const NOTIFY_EVENT = "p2p:app-notify";
const MAX_ITEMS = 25;

export function loadNotifications(): AppNotificationItem[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveNotifications(items: AppNotificationItem[]): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items.slice(0, MAX_ITEMS)));
  } catch {
    // Ignorar error de cuota
  }
}

export function pushAppNotification(input: {
  id?: string;
  title: string;
  message: string;
  details?: string[];
  tone?: AppNotificationTone;
  status?: "pending" | "classified";
  href?: string;
  showToast?: boolean;
}): AppNotificationItem | null {
  if (typeof window === "undefined") return null;
  const item: AppNotificationItem = {
    id: input.id || `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    title: input.title,
    message: input.message,
    details: input.details && input.details.length > 0 ? input.details : undefined,
    tone: input.tone || "info",
    status: input.status || "pending",
    href: input.href,
    createdAt: new Date().toISOString(),
  };

  const prev = loadNotifications();
  const deduped = [item, ...prev.filter((x) => x.id !== item.id)].slice(0, MAX_ITEMS);
  saveNotifications(deduped);
  window.dispatchEvent(
    new CustomEvent(NOTIFY_EVENT, {
      detail: { item, items: deduped, showToast: input.showToast !== false },
    })
  );
  return item;
}

export function markNotificationClassified(id: string): AppNotificationItem[] {
  const prev = loadNotifications();
  const next = prev.map((x) => (x.id === id ? { ...x, status: "classified" as const } : x));
  saveNotifications(next);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(NOTIFY_EVENT, { detail: { items: next, showToast: false } }));
  }
  return next;
}

export function markAllNotificationsClassified(): AppNotificationItem[] {
  const prev = loadNotifications();
  const next = prev.map((x) => ({ ...x, status: "classified" as const }));
  saveNotifications(next);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(NOTIFY_EVENT, { detail: { items: next, showToast: false } }));
  }
  return next;
}

export function clearAppNotifications(): AppNotificationItem[] {
  saveNotifications([]);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(NOTIFY_EVENT, { detail: { items: [], showToast: false } }));
  }
  return [];
}

export { NOTIFY_EVENT };
