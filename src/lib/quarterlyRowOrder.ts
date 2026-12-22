// src/lib/quarterlyRowOrder.ts
// Client-side persistence for user-defined row order in QuarterlyDataTable,
// scoped per table mode ('screen1' ratios vs 'screen2' balance sheet) and sector group.

export type QuarterlyTableMode = 'screen1' | 'screen2';

const STORAGE_PREFIX = 'quarterly_row_order';
const SELECTION_PREFIX = 'quarterly_row_selection';

export interface RowSelectionState {
  keys: string[];
  selectedOnly: boolean;
}

/** Normalize raw company sector strings into stable sector group keys. */
export function getSectorGroup(sector?: string | null): string {
  const s = (sector || '').toLowerCase().trim();
  if (!s) return 'other';
  if (s.includes('microfinance') || s.includes('laghubitta')) return 'microfinance';
  if (s.includes('bank')) return 'bank';
  if (s.includes('hydro')) return 'hydro';
  if (s.includes('insurance')) return 'insurance';
  if (s.includes('finance')) return 'finance';
  if (s.includes('manufacturing') || s.includes('processing')) return 'manufacturing';
  if (s.includes('hotel') || s.includes('tourism')) return 'hotel';
  if (s.includes('investment')) return 'investment';
  if (s.includes('trading')) return 'trading';
  if (s.includes('telecom')) return 'telecom';
  return s.replace(/[^a-z0-9]+/g, '_') || 'other';
}

function storageKey(mode: QuarterlyTableMode, sectorGroup: string): string {
  return `${STORAGE_PREFIX}:${mode}:${sectorGroup}`;
}

/** Load saved row order keys from localStorage; returns [] if none or invalid. */
export function loadRowOrder(mode: QuarterlyTableMode, sectorGroup: string): string[] {
  try {
    const raw = localStorage.getItem(storageKey(mode, sectorGroup));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is string => typeof item === 'string' && item.length > 0);
  } catch {
    return [];
  }
}

/** Persist row order keys to localStorage. */
export function saveRowOrder(mode: QuarterlyTableMode, sectorGroup: string, order: string[]): void {
  try {
    localStorage.setItem(storageKey(mode, sectorGroup), JSON.stringify(order));
  } catch {
    // Ignore storage quota or private-browsing write errors
  }
}

/** Clear custom row order for a mode and sector group. */
export function clearRowOrder(mode: QuarterlyTableMode, sectorGroup: string): void {
  try {
    localStorage.removeItem(storageKey(mode, sectorGroup));
  } catch {
    // Ignore storage errors
  }
}

/**
 * Sort rows according to savedOrder. Rows present in savedOrder appear first
 * in that exact sequence; unseen rows follow in their original relative order.
 */
export function applyRowOrder<T extends { id: string; orderKey?: string }>(
  rows: T[],
  savedOrder: string[]
): T[] {
  if (savedOrder.length === 0) return rows;

  const rank = new Map<string, number>();
  savedOrder.forEach((key, idx) => {
    if (!rank.has(key)) rank.set(key, idx);
  });

  return rows
    .map((row, originalIdx) => ({
      row,
      originalIdx,
      savedIdx: rank.get(row.orderKey ?? row.id),
    }))
    .sort((a, b) => {
      if (a.savedIdx !== undefined && b.savedIdx !== undefined) {
        return a.savedIdx - b.savedIdx;
      }
      if (a.savedIdx !== undefined) return -1;
      if (b.savedIdx !== undefined) return 1;
      return a.originalIdx - b.originalIdx;
    })
    .map(entry => entry.row);
}

/**
 * Merge a newly reordered list of currently visible row keys back into the
 * full saved order so hidden/sector-optional rows keep their relative slots.
 */
export function mergeVisibleOrder(prevOrder: string[], nextVisibleKeys: string[]): string[] {
  const dedupedNext = Array.from(new Set(nextVisibleKeys));
  if (prevOrder.length === 0) return dedupedNext;

  const visibleSet = new Set(dedupedNext);
  const dedupedPrev = Array.from(new Set(prevOrder));
  const result: string[] = [];
  let nextIdx = 0;

  for (const key of dedupedPrev) {
    if (!visibleSet.has(key)) {
      result.push(key);
    } else if (nextIdx < dedupedNext.length) {
      result.push(dedupedNext[nextIdx++]);
    }
  }

  while (nextIdx < dedupedNext.length) {
    result.push(dedupedNext[nextIdx++]);
  }

  return result;
}

function selectionKey(mode: QuarterlyTableMode, sectorGroup: string): string {
  return `${SELECTION_PREFIX}:${mode}:${sectorGroup}`;
}

/** Load saved selected row keys and focus-filter toggle from localStorage. */
export function loadRowSelection(mode: QuarterlyTableMode, sectorGroup: string): RowSelectionState {
  try {
    const raw = localStorage.getItem(selectionKey(mode, sectorGroup));
    if (!raw) return { keys: [], selectedOnly: false };
    const parsed = JSON.parse(raw);
    const keys = Array.isArray(parsed?.keys)
      ? parsed.keys.filter((k: unknown): k is string => typeof k === 'string' && k.length > 0)
      : [];
    return { keys, selectedOnly: Boolean(parsed?.selectedOnly) };
  } catch {
    return { keys: [], selectedOnly: false };
  }
}

/** Persist selected row keys and focus-filter toggle to localStorage. */
export function saveRowSelection(
  mode: QuarterlyTableMode,
  sectorGroup: string,
  state: RowSelectionState
): void {
  try {
    if (state.keys.length === 0 && !state.selectedOnly) {
      localStorage.removeItem(selectionKey(mode, sectorGroup));
      return;
    }
    localStorage.setItem(selectionKey(mode, sectorGroup), JSON.stringify(state));
  } catch {
    // Ignore storage errors
  }
}

/** Clear saved row selection and focus-filter state for a mode and sector group. */
export function clearRowSelection(mode: QuarterlyTableMode, sectorGroup: string): void {
  try {
    localStorage.removeItem(selectionKey(mode, sectorGroup));
  } catch {
    // Ignore storage errors
  }
}

/**
 * Move all selected items together (preserving their relative order) to the
 * drop target position `overKey`.
 */
export function moveSelectedBlock<T>(
  items: T[],
  selectedKeys: Set<string>,
  getKey: (item: T) => string,
  activeKey: string,
  overKey: string
): T[] {
  const oldIndex = items.findIndex(item => getKey(item) === activeKey);
  const overIndex = items.findIndex(item => getKey(item) === overKey);
  if (oldIndex < 0 || overIndex < 0 || oldIndex === overIndex) return items;

  const selectedBlock = items.filter(item => selectedKeys.has(getKey(item)));
  if (selectedBlock.length <= 1 || !selectedKeys.has(activeKey)) {
    const copy = [...items];
    const [moved] = copy.splice(oldIndex, 1);
    copy.splice(overIndex, 0, moved);
    return copy;
  }

  const unselected = items.filter(item => !selectedKeys.has(getKey(item)));
  let insertAt: number;

  if (!selectedKeys.has(overKey)) {
    const targetIdx = unselected.findIndex(item => getKey(item) === overKey);
    insertAt = oldIndex < overIndex ? targetIdx + 1 : targetIdx;
  } else {
    insertAt = items.slice(0, overIndex).filter(item => !selectedKeys.has(getKey(item))).length;
  }

  const result = [...unselected];
  result.splice(insertAt, 0, ...selectedBlock);
  return result;
}

/** Move all selected items to the top of the list, preserving relative order. */
export function moveSelectedToTop<T>(
  items: T[],
  selectedKeys: Set<string>,
  getKey: (item: T) => string
): T[] {
  const selected = items.filter(item => selectedKeys.has(getKey(item)));
  if (selected.length === 0) return items;
  const rest = items.filter(item => !selectedKeys.has(getKey(item)));
  return [...selected, ...rest];
}
