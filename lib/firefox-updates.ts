export type SelectorKind = 'class' | 'id' | 'property';
export type ScopeKey = 'chrome' | 'in-content' | 'devtools';
export type ReleaseChannel = 'beta' | 'stable' | 'release';

export interface FirefoxRename {
  fromKind: SelectorKind;
  toKind: SelectorKind;
  from: string;
  to: string;
  confidence: 'exact' | 'likely';
  area: string;
  file: string;
}

export interface FirefoxChangeItem {
  kind: SelectorKind;
  name: string;
  area: string;
  file: string;
  stillIn?: ScopeKey[];
}

export interface KindCounts {
  renames: number;
  removed: number;
  added: number;
}

export interface FirefoxScopeDiff {
  counts: {
    renames: number;
    removed: number;
    added: number;
    byKind: Record<SelectorKind, KindCounts>;
  };
  renames: FirefoxRename[];
  removed: FirefoxChangeItem[];
  added: FirefoxChangeItem[];
}

export interface FirefoxReleaseDiff {
  id: string;
  version: string;
  major: number;
  fromVersion: string;
  fromMajor: number;
  channel: ReleaseChannel;
  releaseDate: string;
  summaryOnly?: boolean;
  scopes: Record<ScopeKey, FirefoxScopeDiff>;
}

export interface FirefoxUpdatesDataset {
  schemaVersion: number;
  dataUrl?: string;
  source: {
    platform: string;
    archive: string;
    productDetails: string;
  };
  baseline: {
    version: string;
    major: number;
    esr: string;
    releaseDate: string;
  };
  latestStable: string;
  beta: string | null;
  releases: FirefoxReleaseDiff[];
}

export interface SearchMatch {
  releaseId: string;
  version: string;
  major: number;
  channel: ReleaseChannel;
  scope: ScopeKey;
  change: 'rename' | 'removed' | 'added';
  fromKind?: SelectorKind;
  toKind?: SelectorKind;
  from?: string;
  to?: string;
  kind?: SelectorKind;
  name?: string;
  confidence?: 'exact' | 'likely';
  area: string;
  file: string;
}

export interface TeaserHighlight {
  releaseId: string;
  version: string;
  major: number;
  channel: ReleaseChannel;
  type: 'rename' | 'removed';
  before: string;
  after?: string;
  area: string;
  file: string;
}

export const SCOPE_META: Record<
  ScopeKey,
  { label: string; short: string; hint: string }
> = {
  chrome: {
    label: 'Browser UI',
    short: 'userChrome.css',
    hint: 'Tabs, toolbars, address bar, sidebar, panels, and toolkit widgets.',
  },
  'in-content': {
    label: 'In-content pages',
    short: 'userContent.css',
    hint: 'Settings, Firefox View, New Tab, Add-ons, error pages, and media controls.',
  },
  devtools: {
    label: 'DevTools',
    short: 'chrome://devtools/',
    hint: 'Developer Tools panels, inspector, and highlighters.',
  },
};

export function formatSelector(kind: SelectorKind, name: string): string {
  if (kind === 'class') return `.${name}`;
  if (kind === 'id') return `#${name}`;
  return name;
}

export function formatKindLabel(kind: SelectorKind): string {
  if (kind === 'class') return 'class';
  if (kind === 'id') return 'ID';
  return 'custom property';
}

export function renameConfidenceLabel(item: Pick<FirefoxRename, 'from' | 'to' | 'fromKind' | 'toKind' | 'confidence'>): string {
  if (item.confidence === 'exact') {
    if (item.fromKind !== item.toKind && item.from === item.to) return 'same name';
    if (item.from.toLowerCase() === item.to.toLowerCase()) return 'case change';
    return 'exact suffix';
  }
  return 'likely — verify';
}

export function compatibilitySnippet(
  fromKind: SelectorKind,
  from: string,
  toKind: SelectorKind,
  to: string,
): string {
  const oldSel = formatSelector(fromKind, from);
  const newSel = formatSelector(toKind, to);
  if (fromKind === 'property' || toKind === 'property') {
    return `var(${newSel}, var(${oldSel}))`;
  }
  return `:is(${oldSel}, ${newSel})`;
}

const MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

export function formatReleaseDate(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim());
  if (!match) return iso;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const label = MONTHS[month - 1];
  if (!label) return iso;
  return `${day} ${label} ${year}`;
}

export function releaseLabel(
  release: Pick<FirefoxReleaseDiff, 'major' | 'version' | 'channel'>,
): string {
  if (release.channel === 'beta') return `v${release.major} Beta`;
  return `v${release.major}`;
}

function normaliseQuery(raw: string): string[] {
  return raw
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);
}

function matchesTerms(haystacks: string[], terms: string[]): boolean {
  const combined = haystacks.join(' ').toLowerCase();
  return terms.every((term) => combined.includes(term));
}

export function searchFirefoxUpdates(
  releases: FirefoxReleaseDiff[],
  query: string,
  options: {
    scope?: ScopeKey | 'all';
    kind?: SelectorKind | 'all';
  } = {},
): SearchMatch[] {
  const terms = normaliseQuery(query);
  if (terms.length === 0) return [];
  const scopes: ScopeKey[] =
    options.scope && options.scope !== 'all'
      ? [options.scope]
      : ['chrome', 'in-content', 'devtools'];
  const kindFilter = options.kind ?? 'all';
  const results: SearchMatch[] = [];

  for (const release of releases) {
    for (const scope of scopes) {
      const diff = release.scopes[scope];
      for (const item of diff.renames) {
        if (
          kindFilter !== 'all' &&
          item.fromKind !== kindFilter &&
          item.toKind !== kindFilter
        ) {
          continue;
        }
        const fromSel = formatSelector(item.fromKind, item.from);
        const toSel = formatSelector(item.toKind, item.to);
        if (matchesTerms([fromSel, toSel, item.from, item.to, item.area, item.file], terms)) {
          results.push({
            releaseId: release.id,
            version: release.version,
            major: release.major,
            channel: release.channel,
            scope,
            change: 'rename',
            fromKind: item.fromKind,
            toKind: item.toKind,
            from: item.from,
            to: item.to,
            confidence: item.confidence,
            area: item.area,
            file: item.file,
          });
        }
      }
      for (const change of ['removed', 'added'] as const) {
        for (const item of diff[change]) {
          if (kindFilter !== 'all' && item.kind !== kindFilter) continue;
          const sel = formatSelector(item.kind, item.name);
          if (matchesTerms([sel, item.name, item.area, item.file], terms)) {
            results.push({
              releaseId: release.id,
              version: release.version,
              major: release.major,
              channel: release.channel,
              scope,
              change,
              kind: item.kind,
              name: item.name,
              area: item.area,
              file: item.file,
            });
          }
        }
      }
    }
  }
  return results;
}

const PREFERRED_TEASER_AREAS = new Set([
  'Tabs',
  'Address bar',
  'Toolbars & window',
  'Panels & menus',
  'Downloads',
  'Sidebar & AI',
]);

function pickFromRelease(
  release: FirefoxReleaseDiff,
  quota: number,
  seenKeys: Set<string>,
  seenAreas: Set<string>,
): TeaserHighlight[] {
  const picked: TeaserHighlight[] = [];
  const chrome = release.scopes.chrome;

  // Prefer renames across distinct core UI areas first, then notable removals.
  const renameCandidates = [...chrome.renames].sort((a, b) => {
    const aPref = PREFERRED_TEASER_AREAS.has(a.area) ? 0 : 1;
    const bPref = PREFERRED_TEASER_AREAS.has(b.area) ? 0 : 1;
    return aPref - bPref;
  });
  for (const pass of [0, 1]) {
    for (const rename of renameCandidates) {
      if (picked.length >= quota) return picked;
      if (pass === 0 && seenAreas.has(rename.area)) continue;
      const before = formatSelector(rename.fromKind, rename.from);
      const after = formatSelector(rename.toKind, rename.to);
      const key = `${before}->${after}`;
      if (seenKeys.has(key)) continue;
      seenKeys.add(key);
      seenAreas.add(rename.area);
      picked.push({
        releaseId: release.id,
        version: release.version,
        major: release.major,
        channel: release.channel,
        type: 'rename',
        before,
        after,
        area: rename.area,
        file: rename.file,
      });
    }
  }

  const removedCandidates = [...chrome.removed].sort((a, b) => {
    const aPref = PREFERRED_TEASER_AREAS.has(a.area) ? 0 : 1;
    const bPref = PREFERRED_TEASER_AREAS.has(b.area) ? 0 : 1;
    return aPref - bPref;
  });
  for (const pass of [0, 1]) {
    for (const item of removedCandidates) {
      if (picked.length >= quota) return picked;
      if (pass === 0 && seenAreas.has(item.area)) continue;
      const before = formatSelector(item.kind, item.name);
      if (seenKeys.has(before)) continue;
      seenKeys.add(before);
      seenAreas.add(item.area);
      picked.push({
        releaseId: release.id,
        version: release.version,
        major: release.major,
        channel: release.channel,
        type: 'removed',
        before,
        area: item.area,
        file: item.file,
      });
    }
  }

  return picked;
}

export function pickTeaserHighlights(
  dataset: FirefoxUpdatesDataset,
  limit = 4,
): TeaserHighlight[] {
  const picked: TeaserHighlight[] = [];
  const seenKeys = new Set<string>();
  const seenAreas = new Set<string>();

  const stable = dataset.releases.find((r) => r.channel === 'stable');
  const beta = dataset.releases.find((r) => r.channel === 'beta');

  // Show a balanced mix: up to half from latest Stable and half from upcoming Beta.
  if (stable && beta) {
    const half = Math.ceil(limit / 2);
    picked.push(...pickFromRelease(stable, half, seenKeys, seenAreas));
    picked.push(...pickFromRelease(beta, limit - picked.length, seenKeys, seenAreas));
  }

  if (picked.length < limit) {
    for (const rel of dataset.releases) {
      if (picked.length >= limit) break;
      picked.push(...pickFromRelease(rel, limit - picked.length, seenKeys, seenAreas));
    }
  }

  return picked.slice(0, limit);
}

export interface CssInputFile {
  name: string;
  content: string;
}

export interface CssOccurrence {
  file: string;
  line: number;
}

export interface ExtractedToken {
  kind: SelectorKind;
  name: string;
  selector: string;
  occurrences: CssOccurrence[];
}

export interface ThemeFinding {
  change: 'rename' | 'removed';
  channel: 'stable' | 'beta';
  version: string;
  major: number;
  scope: ScopeKey;
  fromKind: SelectorKind;
  from: string;
  toKind?: SelectorKind;
  to?: string;
  confidence?: 'exact' | 'likely';
  area: string;
  firefoxFile: string;
  occurrences: CssOccurrence[];
}

export interface ThemeCheckResult {
  fromMajor: number;
  targetStableMajor: number;
  targetStableVersion: string;
  betaVersion: string | null;
  betaMajor: number | null;
  scopes: ScopeKey[];
  stats: {
    filesChecked: number;
    uniqueClasses: number;
    uniqueIds: number;
    uniqueProperties: number;
    totalUnique: number;
  };
  stableRenames: ThemeFinding[];
  stableRemoved: ThemeFinding[];
  betaWarnings: ThemeFinding[];
  alreadyHandled: ThemeFinding[];
}

function maskPreservingNewlines(text: string): string {
  return text.replace(/[^\n]/g, ' ');
}

function lineAt(lineStarts: number[], offset: number): number {
  let lo = 0;
  let hi = lineStarts.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (lineStarts[mid] <= offset) lo = mid;
    else hi = mid - 1;
  }
  return lo + 1;
}

// Single-pass lexical regex masking comments, quoted strings, and unquoted url(...)
// together so `content: "/*"` or `)` inside SVG data URIs never corrupt subsequent rules.
const CSS_LEXICAL_MASK =
  /\/\*[\s\S]*?\*\/|url\(\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^)]*)\s*\)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/gi;

/**
 * Extracts unique .classes, #IDs, and --custom-properties from one or more CSS files,
 * keeping exact line numbers while handling compound selectors (`toolbarbutton.tab-close-button`,
 * `.a.b#c`, `[id="urlbar"]`) and ignoring comments, strings, urls, and hex colour values.
 */
export function extractCssTokens(files: CssInputFile[]): ExtractedToken[] {
  const byKey = new Map<string, ExtractedToken>();

  function addToken(kind: SelectorKind, name: string, file: string, line: number) {
    if (name.length < 2 || name.length > 80 || name.endsWith('-')) return;
    if (kind === 'property' && name.length < 4) return;
    const key = `${kind}:${name}`;
    let entry = byKey.get(key);
    if (!entry) {
      entry = {
        kind,
        name,
        selector: formatSelector(kind, name),
        occurrences: [],
      };
      byKey.set(key, entry);
    }
    if (
      entry.occurrences.length < 12 &&
      !entry.occurrences.some((occ) => occ.file === file && occ.line === line)
    ) {
      entry.occurrences.push({ file, line });
    }
  }

  for (const file of files) {
    const raw = file.content;
    if (!raw.trim()) continue;

    const lineStarts = [0];
    for (let i = 0; i < raw.length; i++) {
      if (raw.charCodeAt(i) === 10) lineStarts.push(i + 1);
    }

    const cleaned = raw.replace(CSS_LEXICAL_MASK, maskPreservingNewlines);

    // 1. Custom properties anywhere in the stylesheet (both definitions and var(...) reads).
    for (const match of cleaned.matchAll(
      /(?<![\w-])(--[A-Za-z_][\w-]*[A-Za-z0-9])(?![\w-])/g,
    )) {
      const idx = match.index ?? 0;
      addToken('property', match[1], file.name, lineAt(lineStarts, idx));
    }

    // 2. Classes and IDs in CSS selector preludes (outside declaration blocks).
    let chunkStart = 0;
    for (let i = 0; i < cleaned.length; i++) {
      const ch = cleaned[i];
      if (ch === '{') {
        let preludeStart = chunkStart;
        const rawPrelude = cleaned.slice(chunkStart, i);
        const lastSemi = rawPrelude.lastIndexOf(';');
        if (lastSemi >= 0) {
          preludeStart = chunkStart + lastSemi + 1;
        }
        const prelude = cleaned.slice(preludeStart, i);
        const trimmed = prelude.trimStart();
        if (trimmed && !trimmed.startsWith('@')) {
          // Extract `[id="foo"]` from raw source prelude before stripping attributes.
          const rawSlice = raw.slice(preludeStart, i);
          for (const attrMatch of rawSlice.matchAll(
            /\[\s*id\s*=\s*["']?([A-Za-z_][\w-]*)["']?\s*\]/g,
          )) {
            const offset = preludeStart + (attrMatch.index ?? 0);
            addToken('id', attrMatch[1], file.name, lineAt(lineStarts, offset));
          }
          const noAttrs = prelude.replace(/\[[^\]]*\]/g, maskPreservingNewlines);
          for (const match of noAttrs.matchAll(/(?<!\d)([#.])([A-Za-z_][\w-]*)/g)) {
            const sigil = match[1];
            const ident = match[2];
            const offset = preludeStart + (match.index ?? 0);
            addToken(
              sigil === '.' ? 'class' : 'id',
              ident,
              file.name,
              lineAt(lineStarts, offset),
            );
          }
        }
        chunkStart = i + 1;
      } else if (ch === '}') {
        chunkStart = i + 1;
      }
    }
  }

  return [...byKey.values()];
}

interface IndexedScopeStep {
  release: FirefoxReleaseDiff;
  renames: Map<string, FirefoxRename>;
  removed: Map<string, FirefoxChangeItem>;
  added: Set<string>;
}

const stepCache = new WeakMap<FirefoxReleaseDiff, Record<ScopeKey, IndexedScopeStep>>();

function indexRelease(release: FirefoxReleaseDiff): Record<ScopeKey, IndexedScopeStep> {
  const cached = stepCache.get(release);
  if (cached) return cached;
  const built = {} as Record<ScopeKey, IndexedScopeStep>;
  for (const scope of ['chrome', 'in-content', 'devtools'] as ScopeKey[]) {
    const diff = release.scopes[scope];
    const renames = new Map<string, FirefoxRename>();
    for (const r of diff.renames) renames.set(`${r.fromKind}:${r.from}`, r);
    const removed = new Map<string, FirefoxChangeItem>();
    for (const item of diff.removed) removed.set(`${item.kind}:${item.name}`, item);
    const added = new Set<string>();
    for (const item of diff.added) added.add(`${item.kind}:${item.name}`);
    built[scope] = { release, renames, removed, added };
  }
  stepCache.set(release, built);
  return built;
}

export function checkThemeCss(
  files: CssInputFile[],
  dataset: FirefoxUpdatesDataset,
  options: {
    fromMajor: number;
    includeBeta?: boolean;
    scopes?: ScopeKey[];
  },
): ThemeCheckResult {
  const scopes: ScopeKey[] =
    options.scopes && options.scopes.length > 0 ? options.scopes : ['chrome'];
  const includeBeta = options.includeBeta ?? true;
  const tokens = extractCssTokens(files);
  const tokenKeys = new Set(tokens.map((t) => `${t.kind}:${t.name}`));

  const stableRelease =
    dataset.releases.find((r) => r.channel === 'stable') ?? dataset.releases[0];
  const betaRelease = dataset.releases.find((r) => r.channel === 'beta') ?? null;

  const chronological = [...dataset.releases]
    .reverse()
    .filter((r) => r.major > options.fromMajor);

  const stableSteps = chronological
    .filter((r) => r.channel !== 'beta')
    .map(indexRelease);
  const betaSteps = includeBeta
    ? chronological.filter((r) => r.channel === 'beta').map(indexRelease)
    : [];

  const stableRenames: ThemeFinding[] = [];
  const stableRemoved: ThemeFinding[] = [];
  const betaWarnings: ThemeFinding[] = [];
  const alreadyHandled: ThemeFinding[] = [];

  function evaluateScope(
    startKind: SelectorKind,
    startName: string,
    occurrences: CssOccurrence[],
    steps: Record<ScopeKey, IndexedScopeStep>[],
    scope: ScopeKey,
    channel: 'stable' | 'beta',
  ): ThemeFinding | null {
    let curKind: SelectorKind = startKind;
    let curName: string = startName;
    let firstRenameVersion = '';
    let firstRenameMajor = 0;
    let lastConfidence: 'exact' | 'likely' = 'likely';
    let lastArea = '';
    let lastFile = '';
    let wasRenamed = false;
    let removedStep: { version: string; major: number; area: string; file: string } | null =
      null;

    for (const indexed of steps) {
      const step = indexed[scope];
      const key = `${curKind}:${curName}`;
      if (removedStep) {
        if (step.added.has(key)) removedStep = null;
        continue;
      }

      const renamed = step.renames.get(key);
      if (renamed) {
        if (!wasRenamed) {
          firstRenameVersion = step.release.version;
          firstRenameMajor = step.release.major;
        }
        curKind = renamed.toKind;
        curName = renamed.to;
        lastConfidence = renamed.confidence;
        lastArea = renamed.area;
        lastFile = renamed.file;
        wasRenamed = true;
        continue;
      }

      const removed = step.removed.get(key);
      if (removed) {
        // Ignore cross-scope removals if the selector still exists in another selected scope.
        if (
          removed.stillIn &&
          removed.stillIn.some((other) => scopes.includes(other))
        ) {
          continue;
        }
        removedStep = {
          version: step.release.version,
          major: step.release.major,
          area: removed.area,
          file: removed.file,
        };
      }
    }

    if (removedStep) {
      return {
        change: 'removed',
        channel,
        version: removedStep.version,
        major: removedStep.major,
        scope,
        fromKind: startKind,
        from: startName,
        area: removedStep.area,
        firefoxFile: removedStep.file,
        occurrences,
      };
    }
    if (wasRenamed && (curKind !== startKind || curName !== startName)) {
      return {
        change: 'rename',
        channel,
        version: firstRenameVersion,
        major: firstRenameMajor,
        scope,
        fromKind: startKind,
        from: startName,
        toKind: curKind,
        to: curName,
        confidence: lastConfidence,
        area: lastArea,
        firefoxFile: lastFile,
        occurrences,
      };
    }
    return null;
  }

  for (const token of tokens) {
    let stableFinding: ThemeFinding | null = null;
    for (const scope of scopes) {
      stableFinding = evaluateScope(
        token.kind,
        token.name,
        token.occurrences,
        stableSteps,
        scope,
        'stable',
      );
      if (stableFinding) break;
    }

    if (stableFinding) {
      const targetKey =
        stableFinding.change === 'rename' && stableFinding.to
          ? `${stableFinding.toKind ?? stableFinding.fromKind}:${stableFinding.to}`
          : null;
      const handled = targetKey !== null && tokenKeys.has(targetKey);
      if (handled) {
        alreadyHandled.push(stableFinding);
      } else if (stableFinding.change === 'rename') {
        stableRenames.push(stableFinding);
      } else {
        stableRemoved.push(stableFinding);
      }

      // Also carry a Stable rename forward into Beta so we warn if the replacement itself changes in Beta!
      if (
        stableFinding.change === 'rename' &&
        stableFinding.to &&
        betaSteps.length > 0
      ) {
        const nextKind = stableFinding.toKind ?? stableFinding.fromKind;
        const betaFollowup = evaluateScope(
          nextKind,
          stableFinding.to,
          token.occurrences,
          betaSteps,
          stableFinding.scope,
          'beta',
        );
        if (betaFollowup) {
          const betaTargetKey =
            betaFollowup.change === 'rename' && betaFollowup.to
              ? `${betaFollowup.toKind ?? betaFollowup.fromKind}:${betaFollowup.to}`
              : null;
          if (!betaTargetKey || !tokenKeys.has(betaTargetKey)) {
            betaWarnings.push(betaFollowup);
          }
        }
      }
      continue;
    }

    if (betaSteps.length > 0) {
      for (const scope of scopes) {
        const betaFinding = evaluateScope(
          token.kind,
          token.name,
          token.occurrences,
          betaSteps,
          scope,
          'beta',
        );
        if (betaFinding) {
          const targetKey =
            betaFinding.change === 'rename' && betaFinding.to
              ? `${betaFinding.toKind ?? betaFinding.fromKind}:${betaFinding.to}`
              : null;
          if (targetKey && tokenKeys.has(targetKey)) {
            alreadyHandled.push(betaFinding);
          } else {
            betaWarnings.push(betaFinding);
          }
          break;
        }
      }
    }
  }

  const sortFindings = (a: ThemeFinding, b: ThemeFinding) =>
    b.major - a.major ||
    (a.confidence === 'exact' ? 0 : 1) - (b.confidence === 'exact' ? 0 : 1) ||
    a.from.localeCompare(b.from);

  stableRenames.sort(sortFindings);
  stableRemoved.sort(sortFindings);
  betaWarnings.sort(sortFindings);
  alreadyHandled.sort(sortFindings);

  return {
    fromMajor: options.fromMajor,
    targetStableMajor: stableRelease?.major ?? options.fromMajor,
    targetStableVersion: stableRelease?.version ?? '',
    betaVersion: betaRelease?.version ?? null,
    betaMajor: betaRelease?.major ?? null,
    scopes,
    stats: {
      filesChecked: files.filter((f) => f.content.trim().length > 0).length,
      uniqueClasses: tokens.filter((t) => t.kind === 'class').length,
      uniqueIds: tokens.filter((t) => t.kind === 'id').length,
      uniqueProperties: tokens.filter((t) => t.kind === 'property').length,
      totalUnique: tokens.length,
    },
    stableRenames,
    stableRemoved,
    betaWarnings,
    alreadyHandled,
  };
}

export function formatThemeChecklistMarkdown(result: ThemeCheckResult): string {
  const lines: string[] = [
    `# Firefox CSS update checklist (v${result.fromMajor} → v${result.targetStableMajor})`,
    '',
  ];
  const loc = (f: ThemeFinding) =>
    f.occurrences
      .slice(0, 3)
      .map((o) => `${o.file}:${o.line}`)
      .join(', ');
  const confNote = (f: ThemeFinding) =>
    f.confidence === 'likely' ? ' (likely — verify)' : '';

  if (result.stableRenames.length > 0) {
    lines.push('## Renamed selectors & custom properties', '');
    for (const item of result.stableRenames) {
      const from = formatSelector(item.fromKind, item.from);
      const to = formatSelector(item.toKind ?? item.fromKind, item.to ?? item.from);
      const compat = compatibilitySnippet(
        item.fromKind,
        item.from,
        item.toKind ?? item.fromKind,
        item.to ?? item.from,
      );
      lines.push(
        `- [ ] \`${from}\` → \`${to}\`${confNote(item)} (Firefox ${item.major}, ${item.area}; in \`${loc(item)}\`; compat: \`${compat}\`)`,
      );
    }
    lines.push('');
  }

  if (result.stableRemoved.length > 0) {
    lines.push('## Removed selectors & custom properties', '');
    for (const item of result.stableRemoved) {
      const from = formatSelector(item.fromKind, item.from);
      lines.push(
        `- [ ] Review \`${from}\` — removed in Firefox ${item.major} (${item.area}, was in \`${item.firefoxFile}\`; used at \`${loc(item)}\`)`,
      );
    }
    lines.push('');
  }

  if (result.betaWarnings.length > 0 && result.betaVersion) {
    lines.push(`## Upcoming in Firefox ${result.betaMajor} Beta (${result.betaVersion})`, '');
    for (const item of result.betaWarnings) {
      const from = formatSelector(item.fromKind, item.from);
      if (item.change === 'rename' && item.to) {
        const to = formatSelector(item.toKind ?? item.fromKind, item.to);
        lines.push(
          `- [ ] \`${from}\` → \`${to}\`${confNote(item)} (${item.area}; in \`${loc(item)}\`)`,
        );
      } else {
        lines.push(`- [ ] Review \`${from}\` — removed in Beta (${item.area}; in \`${loc(item)}\`)`);
      }
    }
    lines.push('');
  }

  if (
    result.stableRenames.length === 0 &&
    result.stableRemoved.length === 0 &&
    result.betaWarnings.length === 0
  ) {
    lines.push(
      `No renamed or removed selectors found between Firefox ${result.fromMajor} and ${result.targetStableMajor}.`,
    );
  }
  return lines.join('\n').trim() + '\n';
}

export function buildSampleThemeCss(dataset: FirefoxUpdatesDataset): string {
  const lines: string[] = [
    '/* Example userChrome.css targeting older Firefox selectors & tokens */',
    ':root {',
  ];
  const propExamples: string[] = [];
  const selectorExamples: string[] = [];

  for (const rel of dataset.releases) {
    for (const r of rel.scopes.chrome.renames) {
      if (r.fromKind === 'property' && propExamples.length < 3) {
        propExamples.push(`  ${r.from}: 8px; /* changed in Firefox ${rel.major} */`);
      } else if (r.fromKind !== 'property' && selectorExamples.length < 3) {
        const sel = formatSelector(r.fromKind, r.from);
        selectorExamples.push(`${sel} {\n  border-radius: 6px;\n}`);
      }
    }
  }

  for (const rel of dataset.releases) {
    if (selectorExamples.length >= 4) break;
    const rem = rel.scopes.chrome.removed.find(
      (item) => item.kind === 'class' && !item.stillIn?.length,
    );
    if (rem) {
      selectorExamples.push(`.${rem.name} {\n  opacity: 0.9;\n}`);
    }
  }

  lines.push(...propExamples, '}', '', ...selectorExamples);
  return lines.join('\n') + '\n';
}
