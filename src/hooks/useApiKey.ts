/**
 * Shared Gemini API-key state.
 *
 * Every page used to re-implement this same block: read the key from
 * localStorage, fall back to the VITE_GEMINI_API_KEY build-time default, and
 * persist changes. This hook is the single source of truth for all of them.
 *
 * Only a key the user types is persisted. Copying the .env key into the browser
 * would keep it in use after .env has been given a new one.
 */

import { useState, useEffect, useCallback } from 'react';
import { currentGeminiKey, saveGeminiKey } from '@/lib/geminiKey';

export function useApiKey() {
    const [apiKey, setApiKeyState] = useState('');

    useEffect(() => {
        setApiKeyState(currentGeminiKey());
    }, []);

    const setApiKey = useCallback((key: string) => {
        saveGeminiKey(key);
        setApiKeyState(currentGeminiKey());
    }, []);

    return { apiKey, setApiKey };
}
