/**
 * Which Gemini key to use, and what to do when Google rejects it.
 *
 * A key typed into the app is saved in the browser and wins over VITE_GEMINI_API_KEY.
 * If that saved key stops working (revoked, replaced) and .env holds a different one,
 * the request is retried with the .env key and the stale saved copy is dropped.
 */

import { STORAGE_KEYS } from "@/lib/constants";
import { classifyAiError } from "@/lib/aiPrompt";

export const defaultGeminiKey = (): string => import.meta.env.VITE_GEMINI_API_KEY || "";

export const currentGeminiKey = (): string =>
  localStorage.getItem(STORAGE_KEYS.apiKey) || defaultGeminiKey();

/** Save a key typed by the user. Empty, or the .env key itself, means "follow .env". */
export const saveGeminiKey = (key: string): void => {
  if (!key || key === defaultGeminiKey()) localStorage.removeItem(STORAGE_KEYS.apiKey);
  else localStorage.setItem(STORAGE_KEYS.apiKey, key);
};

const isKeyRejected = async (response: Response): Promise<boolean> => {
  if (response.ok) return false;
  const data = await response.clone().json().catch(() => null);
  return classifyAiError(response.status, data?.error?.message || "") === "invalidKey";
};

export const fetchWithGeminiKey = async (
  key: string,
  send: (key: string) => Promise<Response>,
): Promise<Response> => {
  const response = await send(key);
  const fallback = defaultGeminiKey();
  if (!fallback || key === fallback || !(await isKeyRejected(response))) return response;

  const retry = await send(fallback);
  if (retry.ok) localStorage.removeItem(STORAGE_KEYS.apiKey);
  return retry;
};
