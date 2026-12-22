/**
 * Right Shares API Service
 * ========================
 * Talks to nepse_server.py's right-share portfolio & manual-override endpoints:
 *   GET    /api/right-shares/portfolio     - computed per-holding right share entitlements
 *   POST   /api/right-shares/refresh       - re-scrape right share announcements
 *   GET    /api/manual-right-shares        - list manual right share overrides
 *   POST   /api/manual-right-shares/add    - add a manual right share entry
 *   PUT    /api/manual-right-shares/<id>   - update a manual right share entry
 *   DELETE /api/manual-right-shares/<id>   - delete a manual right share entry
 */

const API_BASE = import.meta.env.DEV
    ? '/api/nepse-server/api'
    : 'http://localhost:8002/api';

export type RightShareStatus =
    | 'announced'
    | 'book-closure-upcoming'
    | 'book-closed-pending-open'
    | 'open-now'
    | 'closed-pending-allotment'
    | 'allotted';

export interface PortfolioRightShare {
    issueId: string;
    symbol: string;
    companyName: string;
    ratioRaw: string;
    ratio: number;
    issuePrice: number;
    totalUnits: number;
    bookClosureDateAD: string | null;
    openingDateAD: string | null;
    closingDateAD: string | null;
    listingDateAD: string | null;
    issueManager: string | null;
    announcementLink: string | null;
    rightEligibilityLink: string | null;
    eligibleQty: number;
    entitledShares: number;
    entitledSharesExact: number;
    fractionalRemainder: number;
    costToApply: number;
    status: RightShareStatus;
    allotted: boolean;
    allottedQty: number;
    allottedDate: string | null;
    source: string;
    notes: string | null;
}

export interface PortfolioRightSharesResponse {
    totals: {
        activeIssues: number;
        entitledShares: number;
        totalCostToApply: number;
        pendingAllotmentShares: number;
        pendingCostToApply: number;
    };
    issues: PortfolioRightShare[];
}

export interface ManualRightShareEntry {
    id: string;
    symbol: string;
    companyName?: string;
    ratioRaw: string;
    issuePrice: number;
    bookClosureDateAD: string;
    openingDateAD?: string;
    closingDateAD?: string;
    eligibleQtyOverride?: number | null;
    notes?: string;
    disabled?: boolean;
}

function unwrapManualEntries(data: unknown): ManualRightShareEntry[] {
    if (Array.isArray(data)) {
        return data as ManualRightShareEntry[];
    }
    if (data && typeof data === 'object' && 'entries' in data) {
        const entries = (data as { entries?: unknown }).entries;
        if (Array.isArray(entries)) {
            return entries as ManualRightShareEntry[];
        }
    }
    return [];
}

export async function fetchPortfolioRightShares(): Promise<PortfolioRightSharesResponse> {
    const response = await fetch(`${API_BASE}/right-shares/portfolio`, {
        signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) {
        throw new Error(`Failed to fetch portfolio right shares: ${response.status}`);
    }
    return response.json();
}

export async function refreshRightShares(): Promise<{ message: string; partial?: boolean; log?: string }> {
    const response = await fetch(`${API_BASE}/right-shares/refresh`, {
        method: 'POST',
        signal: AbortSignal.timeout(180000),
    });
    if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.error || `Right shares refresh failed: ${response.status}`);
    }
    return response.json();
}

export async function getManualRightShares(): Promise<ManualRightShareEntry[]> {
    const response = await fetch(`${API_BASE}/manual-right-shares`, {
        signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) {
        throw new Error(`Failed to fetch manual right shares: ${response.status}`);
    }
    const data = await response.json();
    return unwrapManualEntries(data);
}

export async function addManualRightShare(
    entry: Omit<ManualRightShareEntry, 'id'> & { id?: string }
): Promise<ManualRightShareEntry[]> {
    const payload: ManualRightShareEntry = {
        ...entry,
        id: entry.id || `manual-rs-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        symbol: entry.symbol.trim().toUpperCase(),
    };

    let response = await fetch(`${API_BASE}/manual-right-shares/add`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    });

    if (response.status === 404 || response.status === 405) {
        response = await fetch(`${API_BASE}/manual-right-shares`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
    }

    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || 'Failed to add manual right share');
    }

    const data = await response.json();
    return unwrapManualEntries(data);
}

export async function updateManualRightShare(
    id: string,
    patch: Partial<ManualRightShareEntry>
): Promise<ManualRightShareEntry[]> {
    const response = await fetch(`${API_BASE}/manual-right-shares/${encodeURIComponent(id)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
    });
    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || 'Failed to update manual right share');
    }
    const data = await response.json();
    return unwrapManualEntries(data);
}

export async function deleteManualRightShare(id: string): Promise<ManualRightShareEntry[]> {
    const response = await fetch(`${API_BASE}/manual-right-shares/${encodeURIComponent(id)}`, {
        method: 'DELETE',
    });
    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || 'Failed to delete manual right share');
    }
    const data = await response.json();
    return unwrapManualEntries(data);
}
