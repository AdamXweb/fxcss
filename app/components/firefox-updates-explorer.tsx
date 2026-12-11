'use client';

import {
  Suspense,
  useCallback,
  useDeferredValue,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import {
  ArrowLeftRight,
  ArrowRight,
  ArrowUpRight,
  Check,
  Copy,
  FileCheck2,
  ListFilter,
  Search,
  X,
} from 'lucide-react';
import {
  SCOPE_META,
  compatibilitySnippet,
  formatKindLabel,
  formatReleaseDate,
  formatSelector,
  releaseLabel,
  renameConfidenceLabel,
  searchFirefoxUpdates,
  type FirefoxChangeItem,
  type FirefoxReleaseDiff,
  type FirefoxRename,
  type FirefoxUpdatesDataset,
  type ScopeKey,
  type SelectorKind,
} from '../../lib/firefox-updates';
import { ThemeCssChecker } from './theme-css-checker';

const KIND_OPTIONS: { value: SelectorKind | 'all'; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'class', label: 'Classes' },
  { value: 'id', label: 'IDs' },
  { value: 'property', label: 'Custom properties' },
];

const INITIAL_LIMIT = 40;
const SEARCH_GROUP_INITIAL = 40;

function kindClassName(kind: SelectorKind): string {
  if (kind === 'class') return 'sel-class';
  if (kind === 'id') return 'sel-id';
  return 'sel-prop';
}

function CopyButton({
  value,
  label,
  compact = true,
  onAnnounce,
}: {
  value: string;
  label: string;
  compact?: boolean;
  onAnnounce: (msg: string) => void;
}) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      onAnnounce(`Copied ${value}`);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      onAnnounce('Could not copy automatically — select the text to copy.');
    }
  }

  return (
    <button
      type="button"
      className={compact ? 'updates-copy-btn' : 'updates-compat-btn'}
      onClick={handleCopy}
      title={label}
      aria-label={label}
    >
      {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
      {!compact && <span>{label}</span>}
    </button>
  );
}

function RenameRow({
  item,
  onAnnounce,
}: {
  item: FirefoxRename;
  onAnnounce: (msg: string) => void;
}) {
  const before = formatSelector(item.fromKind, item.from);
  const after = formatSelector(item.toKind, item.to);
  const compat = compatibilitySnippet(item.fromKind, item.from, item.toKind, item.to);
  return (
    <li className="updates-row updates-row-rename">
      <div className="updates-rename-pair">
        <span className="sr-only">Renamed: </span>
        <code className={`updates-token ${kindClassName(item.fromKind)}`}>{before}</code>
        <ArrowRight size={14} className="updates-arrow" aria-hidden="true" />
        <span className="sr-only"> renamed to </span>
        <code className={`updates-token ${kindClassName(item.toKind)}`}>{after}</code>
      </div>
      <div className="updates-row-meta">
        <span className={`updates-confidence updates-confidence-${item.confidence}`}>
          {renameConfidenceLabel(item)}
        </span>
        <span className="updates-area-tag">{item.area}</span>
        <span className="updates-file mono">{item.file}</span>
        <CopyButton
          value={compat}
          label="Copy compat fix"
          compact={false}
          onAnnounce={onAnnounce}
        />
        <CopyButton
          value={after}
          label={`Copy ${after}`}
          onAnnounce={onAnnounce}
        />
      </div>
    </li>
  );
}

function ChangeRow({
  item,
  change,
  onAnnounce,
}: {
  item: FirefoxChangeItem;
  change: 'removed' | 'added';
  onAnnounce: (msg: string) => void;
}) {
  const selector = formatSelector(item.kind, item.name);
  return (
    <li className={`updates-row updates-row-${change}`}>
      <div className="updates-selector-cell">
        <span className={`updates-sign updates-sign-${change}`} aria-hidden="true">
          {change === 'removed' ? '−' : '+'}
        </span>
        <span className="sr-only">{change === 'removed' ? 'Removed: ' : 'Added: '}</span>
        <code className={`updates-token ${kindClassName(item.kind)}`}>{selector}</code>
      </div>
      <div className="updates-row-meta">
        <span className="updates-area-tag">{item.area}</span>
        <span className="updates-file mono">{item.file}</span>
        <CopyButton
          value={selector}
          label={`Copy ${selector}`}
          onAnnounce={onAnnounce}
        />
      </div>
    </li>
  );
}

// The page is statically exported with no request address, so the browser reads
// ?mode=, ?release=, ?scope=, and ?q= once hydrated (same pattern as /docs).
function ExplorerParamsSync({
  validReleaseIds,
  onSync,
}: {
  validReleaseIds: Set<string>;
  onSync: (params: {
    mode?: 'browse' | 'check';
    release?: string;
    scope?: ScopeKey;
    q?: string;
  }) => void;
}) {
  const searchParams = useSearchParams();
  const modeParam = searchParams.get('mode');
  const releaseParam = searchParams.get('release');
  const scopeParam = searchParams.get('scope');
  const qParam = searchParams.get('q');

  useEffect(() => {
    const parsed: {
      mode?: 'browse' | 'check';
      release?: string;
      scope?: ScopeKey;
      q?: string;
    } = {};
    if (modeParam === 'check') parsed.mode = 'check';
    if (releaseParam && validReleaseIds.has(releaseParam)) {
      parsed.release = releaseParam;
    }
    if (scopeParam === 'chrome' || scopeParam === 'in-content' || scopeParam === 'devtools') {
      parsed.scope = scopeParam;
    }
    if (qParam) parsed.q = qParam;
    onSync(parsed);
  }, [modeParam, releaseParam, scopeParam, qParam, validReleaseIds, onSync]);

  return null;
}

export function FirefoxUpdatesExplorer({
  data: initialData,
}: {
  data: FirefoxUpdatesDataset;
}) {
  const searchId = useId();
  const areaSelectId = useId();
  const searchInputRef = useRef<HTMLInputElement>(null);
  const detailHeadingRef = useRef<HTMLHeadingElement>(null);

  const [dataset, setDataset] = useState<FirefoxUpdatesDataset>(initialData);
  const [fullLoaded, setFullLoaded] = useState<boolean>(
    !initialData.dataUrl || !initialData.releases.some((r) => r.summaryOnly),
  );
  const [loadingFull, setLoadingFull] = useState(false);
  const [loadError, setLoadError] = useState('');
  const fetchPromiseRef = useRef<Promise<void> | null>(null);

  const defaultRelease =
    dataset.releases.find((r) => r.channel === 'stable') ?? dataset.releases[0];
  const validReleaseIds = useMemo(
    () => new Set(initialData.releases.map((r) => r.id)),
    [initialData.releases],
  );
  const [mode, setMode] = useState<'browse' | 'check'>('browse');
  const [selectedId, setSelectedId] = useState<string>(defaultRelease?.id ?? '');
  const [scope, setScope] = useState<ScopeKey>('chrome');
  const [kind, setKind] = useState<SelectorKind | 'all'>('all');
  const [area, setArea] = useState<string>('all');
  const [query, setQuery] = useState<string>('');
  const [searchScope, setSearchScope] = useState<ScopeKey | 'all'>('all');
  const [showAllRemoved, setShowAllRemoved] = useState(false);
  const [showAllAdded, setShowAllAdded] = useState(false);
  const [expandedSearchGroups, setExpandedSearchGroups] = useState<Record<string, boolean>>({});
  const [copyAnnouncement, setCopyAnnouncement] = useState('');
  const hydratedRef = useRef(false);

  const deferredQuery = useDeferredValue(query);

  const ensureFullData = useCallback(() => {
    if (fullLoaded || !initialData.dataUrl) return;
    if (fetchPromiseRef.current) return;
    setLoadingFull(true);
    setLoadError('');
    const url = initialData.dataUrl;
    const req = fetch(url)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<FirefoxUpdatesDataset>;
      })
      .then((full) => {
        setDataset({ ...full, dataUrl: url });
        setFullLoaded(true);
      })
      .catch((err: unknown) => {
        setLoadError(err instanceof Error ? err.message : 'network error');
      })
      .finally(() => {
        setLoadingFull(false);
        fetchPromiseRef.current = null;
      });
    fetchPromiseRef.current = req;
  }, [fullLoaded, initialData.dataUrl]);

  const handleParamsSync = useCallback(
    (parsed: {
      mode?: 'browse' | 'check';
      release?: string;
      scope?: ScopeKey;
      q?: string;
    }) => {
      if (hydratedRef.current) return;
      hydratedRef.current = true;
      if (parsed.mode === 'check') {
        setMode('check');
        ensureFullData();
      }
      if (parsed.release) {
        setSelectedId(parsed.release);
        const target = initialData.releases.find((r) => r.id === parsed.release);
        if (target?.summaryOnly) ensureFullData();
      }
      if (parsed.scope) setScope(parsed.scope);
      if (parsed.q) {
        setQuery(parsed.q);
        ensureFullData();
      }
    },
    [ensureFullData, initialData.releases],
  );

  // Keep the URL in sync without adding browser history noise on every click.
  useEffect(() => {
    if (!hydratedRef.current) return;
    const params = new URLSearchParams();
    if (mode === 'check') params.set('mode', 'check');
    if (selectedId && selectedId !== defaultRelease?.id) {
      params.set('release', selectedId);
    }
    if (scope !== 'chrome') params.set('scope', scope);
    if (deferredQuery.trim()) params.set('q', deferredQuery.trim());
    const qs = params.toString();
    const nextUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
    if (nextUrl !== window.location.pathname + window.location.search) {
      window.history.replaceState(null, '', nextUrl);
    }
  }, [mode, selectedId, scope, deferredQuery, defaultRelease?.id]);

  const selectedRelease: FirefoxReleaseDiff | undefined =
    dataset.releases.find((r) => r.id === selectedId) ?? defaultRelease;
  const activeScopeDiff = selectedRelease?.scopes[scope];

  const availableAreas = useMemo(() => {
    if (!activeScopeDiff) return [];
    const counts = new Map<string, number>();
    for (const item of activeScopeDiff.renames) {
      counts.set(item.area, (counts.get(item.area) ?? 0) + 1);
    }
    for (const item of activeScopeDiff.removed) {
      counts.set(item.area, (counts.get(item.area) ?? 0) + 1);
    }
    for (const item of activeScopeDiff.added) {
      counts.set(item.area, (counts.get(item.area) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [activeScopeDiff]);

  const effectiveArea =
    area === 'all' || availableAreas.some(([name]) => name === area)
      ? area
      : 'all';

  const filteredRenames = useMemo(() => {
    if (!activeScopeDiff) return [];
    return activeScopeDiff.renames.filter((item) => {
      if (kind !== 'all' && item.fromKind !== kind && item.toKind !== kind) {
        return false;
      }
      if (effectiveArea !== 'all' && item.area !== effectiveArea) return false;
      return true;
    });
  }, [activeScopeDiff, kind, effectiveArea]);

  const filteredRemoved = useMemo(() => {
    if (!activeScopeDiff) return [];
    return activeScopeDiff.removed.filter((item) => {
      if (kind !== 'all' && item.kind !== kind) return false;
      if (effectiveArea !== 'all' && item.area !== effectiveArea) return false;
      return true;
    });
  }, [activeScopeDiff, kind, effectiveArea]);

  const filteredAdded = useMemo(() => {
    if (!activeScopeDiff) return [];
    return activeScopeDiff.added.filter((item) => {
      if (kind !== 'all' && item.kind !== kind) return false;
      if (effectiveArea !== 'all' && item.area !== effectiveArea) return false;
      return true;
    });
  }, [activeScopeDiff, kind, effectiveArea]);

  const trimmedQuery = deferredQuery.trim();
  const searchResults = useMemo(() => {
    if (!trimmedQuery) return [];
    return searchFirefoxUpdates(dataset.releases, trimmedQuery, {
      scope: searchScope,
      kind,
    });
  }, [dataset.releases, trimmedQuery, searchScope, kind]);

  const groupedSearchResults = useMemo(() => {
    const groups: {
      releaseId: string;
      version: string;
      major: number;
      channel: FirefoxReleaseDiff['channel'];
      primaryScope: ScopeKey;
      items: typeof searchResults;
    }[] = [];
    const byRelease = new Map<string, (typeof groups)[number]>();
    for (const match of searchResults) {
      let group = byRelease.get(match.releaseId);
      if (!group) {
        group = {
          releaseId: match.releaseId,
          version: match.version,
          major: match.major,
          channel: match.channel,
          primaryScope: match.scope,
          items: [],
        };
        byRelease.set(match.releaseId, group);
        groups.push(group);
      }
      group.items.push(match);
    }
    return groups;
  }, [searchResults]);

  function openMode(next: 'browse' | 'check') {
    setMode(next);
    if (next === 'check') ensureFullData();
  }

  function selectRelease(id: string, targetScope?: ScopeKey) {
    setSelectedId(id);
    if (targetScope) setScope(targetScope);
    setArea('all');
    setShowAllRemoved(false);
    setShowAllAdded(false);
    const target = dataset.releases.find((r) => r.id === id);
    if (target?.summaryOnly) ensureFullData();
  }

  function selectScope(next: ScopeKey) {
    setScope(next);
    setArea('all');
    setShowAllRemoved(false);
    setShowAllAdded(false);
  }

  function clearSearchAndFocus() {
    setQuery('');
    searchInputRef.current?.focus();
  }

  const visibleRemoved = showAllRemoved
    ? filteredRemoved
    : filteredRemoved.slice(0, INITIAL_LIMIT);
  const visibleAdded = showAllAdded
    ? filteredAdded
    : filteredAdded.slice(0, INITIAL_LIMIT);

  return (
    <div className="updates-explorer">
      <Suspense fallback={null}>
        <ExplorerParamsSync
          validReleaseIds={validReleaseIds}
          onSync={handleParamsSync}
        />
      </Suspense>
      <div className="updates-mode-bar">
        <fieldset className="updates-mode-switch">
          <legend className="sr-only">Choose how to explore Firefox CSS updates</legend>
          <button
            type="button"
            aria-pressed={mode === 'browse'}
            onClick={() => openMode('browse')}
          >
            <ListFilter size={15} aria-hidden="true" />
            Browse releases
          </button>
          <button
            type="button"
            aria-pressed={mode === 'check'}
            onClick={() => openMode('check')}
          >
            <FileCheck2 size={15} aria-hidden="true" />
            Check your CSS
          </button>
        </fieldset>
        <p className="updates-mode-hint">
          {mode === 'browse'
            ? 'Inspect every release or search a single selector.'
            : 'Paste or drop your theme’s CSS to get a tailored update checklist.'}
        </p>
      </div>

      <output className="sr-only" aria-live="polite">
        {copyAnnouncement}
      </output>

      {/* Kept mounted with `hidden` so switching back to Browse never erases pasted CSS. */}
      <div hidden={mode !== 'check'}>
        <ThemeCssChecker
          data={dataset}
          loadingFull={loadingFull}
          loadError={loadError}
          onRetryLoad={ensureFullData}
        />
      </div>

      <div hidden={mode !== 'browse'} className="updates-browse-wrap">
        <section className="updates-search-panel" aria-label="Search Firefox selector changes">
          <div className="updates-search-row">
            <div className="updates-search-field">
              <label htmlFor={searchId}>Search across all Firefox releases</label>
              <div className="updates-search-input-wrap">
                <Search size={17} className="updates-search-icon" aria-hidden="true" />
                <input
                  ref={searchInputRef}
                  id={searchId}
                  type="search"
                  value={query}
                  onFocus={ensureFullData}
                  onChange={(e) => {
                    ensureFullData();
                    setQuery(e.target.value);
                  }}
                  placeholder="Try urlbar, tab, sidebar, --toolbar, or a filename…"
                  autoComplete="off"
                  spellCheck={false}
                />
                {query.trim() && (
                  <button
                    type="button"
                    className="updates-search-clear"
                    onClick={clearSearchAndFocus}
                    aria-label="Clear search"
                  >
                    <X size={15} aria-hidden="true" />
                  </button>
                )}
              </div>
            </div>
          </div>
          <output className="updates-search-status">
            {loadingFull && trimmedQuery
              ? 'Loading full release history…'
              : trimmedQuery
                ? searchResults.length === 0
                  ? `No selector changes matching “${trimmedQuery}” between Firefox ${dataset.baseline.major} and ${dataset.releases[0]?.major}.`
                  : `${searchResults.length} matching change${searchResults.length === 1 ? '' : 's'} across ${groupedSearchResults.length} release${groupedSearchResults.length === 1 ? '' : 's'}.`
                : ''}
          </output>
        </section>

        {loadError && (
          <div className="updates-load-banner" role="alert">
            <span>Could not load full release history ({loadError}).</span>
            <button type="button" onClick={ensureFullData}>
              Retry
            </button>
          </div>
        )}

        {trimmedQuery ? (
          <section className="updates-search-results" aria-label="Search results">
            <div className="updates-search-scope-bar">
              <div className="updates-search-filters">
                <fieldset className="updates-scope-pills">
                  <legend className="sr-only">Filter search by scope</legend>
                  {(
                    [
                      ['all', 'All scopes'],
                      ['chrome', 'Browser UI'],
                      ['in-content', 'In-content'],
                      ['devtools', 'DevTools'],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      aria-pressed={searchScope === key}
                      onClick={() => setSearchScope(key)}
                    >
                      {label}
                    </button>
                  ))}
                </fieldset>
                <fieldset className="updates-kind-switch">
                  <legend className="sr-only">Filter search by selector kind</legend>
                  {KIND_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={kind === opt.value}
                      onClick={() => setKind(opt.value)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </fieldset>
              </div>
              <button
                type="button"
                className="text-link updates-back-btn"
                onClick={clearSearchAndFocus}
              >
                Back to release timeline
              </button>
            </div>

            {groupedSearchResults.length === 0 ? (
              <div className="updates-empty">
                <p>
                  Nothing in the tracked Firefox releases ({dataset.baseline.major} →{' '}
                  {dataset.releases[0]?.version}) renamed, removed, or added a selector
                  matching <code>{trimmedQuery}</code>.
                </p>
                <p>
                  That usually means the selector stayed unchanged across these versions — or
                  try switching the scope or kind filter above.
                </p>
              </div>
            ) : (
              <div className="updates-search-groups">
                {groupedSearchResults.map((group) => {
                  const expanded = Boolean(expandedSearchGroups[group.releaseId]);
                  const shownItems = expanded
                    ? group.items
                    : group.items.slice(0, SEARCH_GROUP_INITIAL);
                  return (
                    <article key={group.releaseId} className="updates-search-group">
                      <header className="updates-search-group-head">
                        <div>
                          <h2>
                            Firefox {releaseLabel(group)}{' '}
                            <span className="updates-version-exact">({group.version})</span>
                          </h2>
                          <span className="updates-group-count">
                            {group.items.length} match{group.items.length === 1 ? '' : 'es'}
                          </span>
                        </div>
                        <button
                          type="button"
                          className="text-link"
                          onClick={() => {
                            selectRelease(group.releaseId, group.primaryScope);
                            setQuery('');
                            window.requestAnimationFrame(() => {
                              detailHeadingRef.current?.focus();
                            });
                          }}
                        >
                          Open release <ArrowUpRight size={14} aria-hidden="true" />
                        </button>
                      </header>
                      <ul className="updates-list">
                        {shownItems.map((match, idx) => (
                          <li
                            key={`${match.releaseId}-${match.scope}-${match.change}-${match.from ?? match.name}-${idx}`}
                            className={`updates-row updates-row-${match.change}`}
                          >
                            {match.change === 'rename' &&
                            match.fromKind &&
                            match.toKind &&
                            match.from &&
                            match.to ? (
                              <div className="updates-rename-pair">
                                <span className="updates-change-tag updates-change-tag-rename">
                                  Renamed
                                </span>
                                <code className={`updates-token ${kindClassName(match.fromKind)}`}>
                                  {formatSelector(match.fromKind, match.from)}
                                </code>
                                <ArrowRight size={14} className="updates-arrow" aria-hidden="true" />
                                <span className="sr-only"> to </span>
                                <code className={`updates-token ${kindClassName(match.toKind)}`}>
                                  {formatSelector(match.toKind, match.to)}
                                </code>
                              </div>
                            ) : (
                              <div className="updates-selector-cell">
                                <span
                                  className={`updates-change-tag updates-change-tag-${match.change}`}
                                >
                                  {match.change === 'removed' ? 'Removed' : 'Added'}
                                </span>
                                <code
                                  className={`updates-token ${kindClassName(match.kind ?? 'class')}`}
                                >
                                  {formatSelector(match.kind ?? 'class', match.name ?? '')}
                                </code>
                              </div>
                            )}
                            <div className="updates-row-meta">
                              <span className="updates-scope-badge">
                                {SCOPE_META[match.scope].label}
                              </span>
                              <span className="updates-area-tag">{match.area}</span>
                              <span className="updates-file mono">{match.file}</span>
                              <CopyButton
                                value={
                                  match.change === 'rename' && match.toKind && match.to
                                    ? formatSelector(match.toKind, match.to)
                                    : formatSelector(match.kind ?? 'class', match.name ?? '')
                                }
                                label={`Copy ${
                                  match.change === 'rename' && match.toKind && match.to
                                    ? formatSelector(match.toKind, match.to)
                                    : formatSelector(match.kind ?? 'class', match.name ?? '')
                                }`}
                                onAnnounce={setCopyAnnouncement}
                              />
                            </div>
                          </li>
                        ))}
                      </ul>
                      {group.items.length > SEARCH_GROUP_INITIAL && (
                        <button
                          type="button"
                          className="updates-expand-btn"
                          onClick={() =>
                            setExpandedSearchGroups((prev) => ({
                              ...prev,
                              [group.releaseId]: !expanded,
                            }))
                          }
                        >
                          {expanded
                            ? 'Show fewer matches'
                            : `Show all ${group.items.length} matches in Firefox ${releaseLabel(group)}`}
                        </button>
                      )}
                    </article>
                  );
                })}
              </div>
            )}
          </section>
        ) : (
          selectedRelease &&
          activeScopeDiff && (
            <>
              <section className="updates-timeline-section" aria-label="Choose a Firefox release">
                <div className="updates-timeline-header">
                  <h2>Releases</h2>
                  <p>
                    Browser UI counts per major release from {dataset.baseline.version} (ESR{' '}
                    {dataset.baseline.major} base)
                    {dataset.beta ? ` through ${dataset.beta} Beta` : ` through ${dataset.latestStable}`}.
                  </p>
                </div>
                <fieldset className="updates-timeline">
                  <legend className="sr-only">Firefox release</legend>
                  {dataset.releases.map((rel) => {
                    const chromeCounts = rel.scopes.chrome.counts;
                    const active = rel.id === selectedRelease.id;
                    return (
                      <button
                        key={rel.id}
                        type="button"
                        className={`updates-release-card updates-channel-${rel.channel}`}
                        aria-pressed={active}
                        onClick={() => selectRelease(rel.id)}
                      >
                        <span className="updates-release-top">
                          <strong>v{rel.major}</strong>
                          {rel.channel === 'beta' && (
                            <span className="updates-pill updates-pill-beta">Beta</span>
                          )}
                          {rel.channel === 'stable' && (
                            <span className="updates-pill updates-pill-stable">Latest</span>
                          )}
                        </span>
                        <span className="updates-release-date">
                          {rel.releaseDate
                            ? rel.channel === 'beta'
                              ? `Due ${formatReleaseDate(rel.releaseDate)}`
                              : formatReleaseDate(rel.releaseDate)
                            : rel.version}
                        </span>
                        <span className="updates-release-stats">
                          {chromeCounts.renames > 0 && (
                            <span className="stat-rename">
                              <span aria-hidden="true">{chromeCounts.renames}↔</span>
                              <span className="sr-only">
                                {chromeCounts.renames} renamed,{' '}
                              </span>
                            </span>
                          )}
                          <span className="stat-rem">
                            <span aria-hidden="true">−{chromeCounts.removed}</span>
                            <span className="sr-only">
                              {chromeCounts.removed} removed,{' '}
                            </span>
                          </span>
                          <span className="stat-add">
                            <span aria-hidden="true">+{chromeCounts.added}</span>
                            <span className="sr-only">
                              {chromeCounts.added} added in Browser UI
                            </span>
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </fieldset>
              </section>

              <section
                className="updates-detail"
                aria-label={`Firefox ${selectedRelease.version} CSS changes`}
              >
                <header className="updates-detail-head">
                  <div>
                    <div className="updates-detail-kicker">
                      {selectedRelease.channel !== 'release' && (
                        <span
                          className={`updates-channel-badge updates-channel-badge-${selectedRelease.channel}`}
                        >
                          {selectedRelease.channel === 'beta'
                            ? 'Upcoming Beta'
                            : 'Latest stable'}
                        </span>
                      )}
                      {selectedRelease.releaseDate && (
                        <span className="updates-detail-date">
                          {selectedRelease.channel === 'beta'
                            ? `Scheduled ${formatReleaseDate(selectedRelease.releaseDate)}`
                            : `Released ${formatReleaseDate(selectedRelease.releaseDate)}`}
                        </span>
                      )}
                    </div>
                    <h2 ref={detailHeadingRef} tabIndex={-1}>
                      Firefox {selectedRelease.fromVersion}{' '}
                      <ArrowRight size={20} className="updates-heading-arrow" aria-hidden="true" />
                      <span className="sr-only">to </span>
                      {selectedRelease.version}
                    </h2>
                  </div>
                  <dl className="updates-summary-stats">
                    <div>
                      <dt>Renames</dt>
                      <dd className="stat-rename">{activeScopeDiff.counts.renames}</dd>
                    </div>
                    <div>
                      <dt>Removed</dt>
                      <dd className="stat-rem">
                        <span aria-hidden="true">−</span>
                        {activeScopeDiff.counts.removed}
                      </dd>
                    </div>
                    <div>
                      <dt>Added</dt>
                      <dd className="stat-add">
                        <span aria-hidden="true">+</span>
                        {activeScopeDiff.counts.added}
                      </dd>
                    </div>
                  </dl>
                </header>

                <div className="updates-controls-bar">
                  <fieldset className="updates-scope-tabs">
                    <legend className="sr-only">Firefox surface scope</legend>
                    {(['chrome', 'in-content', 'devtools'] as ScopeKey[]).map((key) => {
                      const c = selectedRelease.scopes[key].counts;
                      const total = c.renames + c.removed + c.added;
                      return (
                        <button
                          key={key}
                          type="button"
                          aria-pressed={scope === key}
                          onClick={() => selectScope(key)}
                        >
                          <span>{SCOPE_META[key].label}</span>
                          <span className="updates-tab-count">{total}</span>
                        </button>
                      );
                    })}
                  </fieldset>

                  <div className="updates-detail-filters">
                    <fieldset className="updates-kind-switch">
                      <legend className="sr-only">Filter release by selector kind</legend>
                      {KIND_OPTIONS.map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          aria-pressed={kind === opt.value}
                          onClick={() => setKind(opt.value)}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </fieldset>

                    {availableAreas.length > 1 && (
                      <div className="updates-area-filter">
                        <label htmlFor={areaSelectId}>Area</label>
                        <select
                          id={areaSelectId}
                          value={effectiveArea}
                          onChange={(e) => {
                            setArea(e.target.value);
                            setShowAllRemoved(false);
                            setShowAllAdded(false);
                          }}
                        >
                          <option value="all">All areas</option>
                          {availableAreas.map(([name, count]) => (
                            <option key={name} value={name}>
                              {name} ({count})
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                  </div>
                </div>

                <p className="updates-scope-hint">
                  <strong>{SCOPE_META[scope].label}</strong> (
                  <code>{SCOPE_META[scope].short}</code>): {SCOPE_META[scope].hint}
                </p>

                {selectedRelease.summaryOnly ? (
                  <div className="updates-empty">
                    <p>
                      {loadingFull
                        ? `Loading Firefox ${selectedRelease.version} selector changes…`
                        : 'Select retry above to load the full list for this release.'}
                    </p>
                  </div>
                ) : filteredRenames.length === 0 &&
                  filteredRemoved.length === 0 &&
                  filteredAdded.length === 0 ? (
                  <div className="updates-empty">
                    <p>
                      No {kind === 'all' ? 'selector' : formatKindLabel(kind)} changes recorded
                      in <strong>{SCOPE_META[scope].label}</strong>
                      {effectiveArea !== 'all' ? ` (${effectiveArea})` : ''} for Firefox{' '}
                      {selectedRelease.version}.
                    </p>
                  </div>
                ) : (
                  <div className="updates-sections">
                    {filteredRenames.length > 0 && (
                      <section className="updates-group updates-group-renames">
                        <div className="updates-group-head">
                          <h3>
                            <ArrowLeftRight size={16} aria-hidden="true" />
                            Renames ({filteredRenames.length})
                          </h3>
                          <p>
                            Case changes, numbered suffix bumps, kind switches, and reworded
                            custom properties.
                          </p>
                        </div>
                        <ul className="updates-list">
                          {filteredRenames.map((item) => (
                            <RenameRow
                              key={`${item.fromKind}:${item.from}->${item.toKind}:${item.to}`}
                              item={item}
                              onAnnounce={setCopyAnnouncement}
                            />
                          ))}
                        </ul>
                      </section>
                    )}

                    {filteredRemoved.length > 0 && (
                      <section className="updates-group updates-group-removed">
                        <div className="updates-group-head">
                          <h3>Removed ({filteredRemoved.length})</h3>
                          <p>
                            Present in Firefox {selectedRelease.fromVersion} and no longer found
                            in {selectedRelease.version}’s shipped{' '}
                            {SCOPE_META[scope].label.toLowerCase()}.
                          </p>
                        </div>
                        <ul className="updates-list">
                          {visibleRemoved.map((item) => (
                            <ChangeRow
                              key={`rem-${item.kind}-${item.name}`}
                              item={item}
                              change="removed"
                              onAnnounce={setCopyAnnouncement}
                            />
                          ))}
                        </ul>
                        {filteredRemoved.length > INITIAL_LIMIT && (
                          <button
                            type="button"
                            className="updates-expand-btn"
                            onClick={() => setShowAllRemoved((prev) => !prev)}
                          >
                            {showAllRemoved
                              ? 'Show fewer removed selectors'
                              : `Show all ${filteredRemoved.length} removed selectors`}
                          </button>
                        )}
                      </section>
                    )}

                    {filteredAdded.length > 0 && (
                      <section className="updates-group updates-group-added">
                        <div className="updates-group-head">
                          <h3>Added ({filteredAdded.length})</h3>
                          <p>
                            New selectors and custom properties introduced in Firefox{' '}
                            {selectedRelease.version}.
                          </p>
                        </div>
                        <ul className="updates-list">
                          {visibleAdded.map((item) => (
                            <ChangeRow
                              key={`add-${item.kind}-${item.name}`}
                              item={item}
                              change="added"
                              onAnnounce={setCopyAnnouncement}
                            />
                          ))}
                        </ul>
                        {filteredAdded.length > INITIAL_LIMIT && (
                          <button
                            type="button"
                            className="updates-expand-btn"
                            onClick={() => setShowAllAdded((prev) => !prev)}
                          >
                            {showAllAdded
                              ? 'Show fewer added selectors'
                              : `Show all ${filteredAdded.length} added selectors`}
                          </button>
                        )}
                      </section>
                    )}
                  </div>
                )}

                <footer className="updates-audit-callout">
                  <div>
                    <h3>Check your theme against Firefox {selectedRelease.major}</h3>
                    <p>
                      Paste your CSS into the <strong>Check your CSS</strong> tab above, or run{' '}
                      <code>fxcss audit</code> locally to verify against your installed Firefox.
                    </p>
                  </div>
                  <div className="updates-audit-links">
                    <Link className="text-link" href="/docs/audit">
                      fxcss audit <ArrowUpRight size={15} aria-hidden="true" />
                    </Link>
                    <Link className="text-link" href="/docs/changelog">
                      fxcss changelog <ArrowUpRight size={15} aria-hidden="true" />
                    </Link>
                    <Link className="text-link" href="/docs/support">
                      fxcss support <ArrowUpRight size={15} aria-hidden="true" />
                    </Link>
                  </div>
                </footer>
              </section>
            </>
          )
        )}
      </div>
    </div>
  );
}
