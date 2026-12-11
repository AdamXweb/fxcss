'use client';

import {
  useDeferredValue,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from 'react';
import Link from 'next/link';
import {
  AlertTriangle,
  ArrowLeftRight,
  ArrowRight,
  ArrowUpRight,
  Check,
  CheckCircle2,
  ClipboardCopy,
  Copy,
  FileCode2,
  FolderOpen,
  Trash2,
  Upload,
  Wand2,
  X,
} from 'lucide-react';
import {
  buildSampleThemeCss,
  checkThemeCss,
  compatibilitySnippet,
  formatSelector,
  formatThemeChecklistMarkdown,
  renameConfidenceLabel,
  type CssInputFile,
  type FirefoxUpdatesDataset,
  type ScopeKey,
  type SelectorKind,
  type ThemeFinding,
} from '../../lib/firefox-updates';

const MAX_FILES = 60;
const MAX_TOTAL_BYTES = 5 * 1024 * 1024;
const MAX_PASTE_CHARS = 1_500_000;

type CheckerScopeChoice = 'chrome' | 'in-content' | 'both';

function kindClassName(kind: SelectorKind): string {
  if (kind === 'class') return 'sel-class';
  if (kind === 'id') return 'sel-id';
  return 'sel-prop';
}

function formatOccurrences(finding: ThemeFinding): string {
  const shown = finding.occurrences
    .slice(0, 2)
    .map((o) => `${o.file}:${o.line}`);
  const extra = finding.occurrences.length - shown.length;
  return extra > 0 ? `${shown.join(', ')} +${extra}` : shown.join(', ');
}

function CopySnippetButton({
  value,
  label,
  compact = false,
  onAnnounce,
}: {
  value: string;
  label: string;
  compact?: boolean;
  onAnnounce: (msg: string) => void;
}) {
  const [copied, setCopied] = useState(false);

  async function onCopy() {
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
      onClick={onCopy}
      title={label}
      aria-label={label}
    >
      {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
      {!compact && <span>{label}</span>}
    </button>
  );
}

function FindingRow({
  item,
  onAnnounce,
}: {
  item: ThemeFinding;
  onAnnounce: (msg: string) => void;
}) {
  const before = formatSelector(item.fromKind, item.from);
  const after =
    item.change === 'rename' && item.to
      ? formatSelector(item.toKind ?? item.fromKind, item.to)
      : null;
  const compat =
    item.change === 'rename' && item.to
      ? compatibilitySnippet(
          item.fromKind,
          item.from,
          item.toKind ?? item.fromKind,
          item.to,
        )
      : null;

  return (
    <li
      className={`updates-row ${
        item.channel === 'beta'
          ? 'updates-row-beta'
          : item.change === 'rename'
            ? 'updates-row-rename'
            : 'updates-row-removed'
      }`}
    >
      <div className="checker-finding-main">
        {after ? (
          <div className="updates-rename-pair">
            <span className="sr-only">Renamed: </span>
            <code className={`updates-token ${kindClassName(item.fromKind)}`}>{before}</code>
            <ArrowRight size={14} className="updates-arrow" aria-hidden="true" />
            <span className="sr-only"> renamed to </span>
            <code className={`updates-token ${kindClassName(item.toKind ?? item.fromKind)}`}>
              {after}
            </code>
          </div>
        ) : (
          <div className="updates-selector-cell">
            <span className="updates-sign updates-sign-removed" aria-hidden="true">
              −
            </span>
            <span className="sr-only">Removed: </span>
            <code className={`updates-token ${kindClassName(item.fromKind)}`}>{before}</code>
          </div>
        )}
        <span className="checker-occurrence mono">
          Found in {formatOccurrences(item)}
        </span>
      </div>
      <div className="updates-row-meta">
        <span
          className={`updates-pill ${
            item.channel === 'beta' ? 'updates-pill-beta' : 'updates-pill-stable'
          }`}
        >
          {item.channel === 'beta' ? `v${item.major} Beta` : `v${item.major}`}
        </span>
        {item.confidence && item.to && (
          <span className={`updates-confidence updates-confidence-${item.confidence}`}>
            {renameConfidenceLabel({
              from: item.from,
              to: item.to,
              fromKind: item.fromKind,
              toKind: item.toKind ?? item.fromKind,
              confidence: item.confidence,
            })}
          </span>
        )}
        <span className="updates-area-tag">{item.area}</span>
        <span className="updates-file mono">{item.firefoxFile}</span>
        {compat && (
          <CopySnippetButton
            value={compat}
            label="Copy compat fix"
            onAnnounce={onAnnounce}
          />
        )}
        <CopySnippetButton
          value={after ?? before}
          label={`Copy ${after ?? before}`}
          compact
          onAnnounce={onAnnounce}
        />
      </div>
    </li>
  );
}

export function ThemeCssChecker({
  data,
  loadingFull = false,
  loadError = '',
  onRetryLoad,
}: {
  data: FirefoxUpdatesDataset;
  loadingFull?: boolean;
  loadError?: string;
  onRetryLoad?: () => void;
}) {
  const headingId = useId();
  const textareaId = useId();
  const baselineId = useId();
  const scopeId = useId();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);

  const [pastedCss, setPastedCss] = useState('');
  const [uploadedFiles, setUploadedFiles] = useState<CssInputFile[]>([]);
  const [fromMajor, setFromMajor] = useState<number>(data.baseline.major);
  const [scopeChoice, setScopeChoice] = useState<CheckerScopeChoice>('chrome');
  const [includeBeta, setIncludeBeta] = useState<boolean>(Boolean(data.beta));
  const [isDragging, setIsDragging] = useState(false);
  const [fileError, setFileError] = useState('');
  const [copiedChecklist, setCopiedChecklist] = useState(false);
  const [copyAnnouncement, setCopyAnnouncement] = useState('');

  const deferredPaste = useDeferredValue(pastedCss);
  const hasBeta = Boolean(data.beta);

  // Guard against accidental browser file navigation when dropping just outside the dropzone.
  useEffect(() => {
    function preventFileNav(e: globalThis.DragEvent) {
      if (e.dataTransfer?.types.includes('Files')) e.preventDefault();
    }
    window.addEventListener('dragover', preventFileNav);
    window.addEventListener('drop', preventFileNav);
    return () => {
      window.removeEventListener('dragover', preventFileNav);
      window.removeEventListener('drop', preventFileNav);
    };
  }, []);

  const baselineOptions = useMemo(() => {
    const stableReleases = [...data.releases]
      .filter((r) => r.channel !== 'beta')
      .reverse();
    const list: { major: number; label: string }[] = [
      {
        major: data.baseline.major,
        label: `Firefox ${data.baseline.major} (ESR ${data.baseline.esr})`,
      },
    ];
    for (const rel of stableReleases) {
      if (rel.channel === 'stable' && !hasBeta) continue;
      list.push({
        major: rel.major,
        label:
          rel.channel === 'stable'
            ? `Firefox ${rel.major} (Current Stable — check Beta only)`
            : `Firefox ${rel.major}`,
      });
    }
    return list;
  }, [data, hasBeta]);

  const activeScopes = useMemo<ScopeKey[]>(() => {
    if (scopeChoice === 'chrome') return ['chrome'];
    if (scopeChoice === 'in-content') return ['in-content'];
    return ['chrome', 'in-content'];
  }, [scopeChoice]);

  const inputFiles = useMemo<CssInputFile[]>(() => {
    const combined: CssInputFile[] = [...uploadedFiles];
    if (deferredPaste.trim()) {
      const pasteName = uploadedFiles.some((f) => f.name === 'userChrome.css')
        ? 'pasted.css'
        : 'userChrome.css';
      combined.push({ name: pasteName, content: deferredPaste });
    }
    return combined;
  }, [uploadedFiles, deferredPaste]);

  const result = useMemo(() => {
    if (inputFiles.length === 0) return null;
    return checkThemeCss(inputFiles, data, {
      fromMajor,
      includeBeta,
      scopes: activeScopes,
    });
  }, [inputFiles, data, fromMajor, includeBeta, activeScopes]);

  async function ingestFiles(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    setFileError('');

    const incoming = Array.from(fileList);
    const cssFiles = incoming.filter(
      (f) => f.name.toLowerCase().endsWith('.css') || f.type === 'text/css',
    );
    if (cssFiles.length === 0) {
      setFileError('Please choose or drop .css files.');
      return;
    }

    // Auto-switch scope if user drops userContent.css while on chrome-only.
    const hasUserContent = cssFiles.some((f) =>
      f.name.toLowerCase().includes('usercontent'),
    );
    const hasUserChrome = cssFiles.some((f) =>
      f.name.toLowerCase().includes('userchrome'),
    );
    if (hasUserContent && hasUserChrome) setScopeChoice('both');
    else if (hasUserContent && scopeChoice === 'chrome') setScopeChoice('both');

    const loaded: CssInputFile[] = [];
    for (const file of cssFiles.slice(0, MAX_FILES)) {
      const relPath =
        (file as File & { webkitRelativePath?: string }).webkitRelativePath ||
        file.name;
      if (file.size > MAX_TOTAL_BYTES) {
        setFileError(`${relPath} exceeds the 5 MB limit and was skipped.`);
        continue;
      }
      const content = await file.text();
      loaded.push({ name: relPath, content });
    }

    setUploadedFiles((prev) => {
      const next = [...prev];
      let totalBytes = next.reduce((sum, f) => sum + f.content.length, 0);
      for (const item of loaded) {
        if (next.length >= MAX_FILES) {
          setFileError(`Stopped after ${MAX_FILES} files.`);
          break;
        }
        if (totalBytes + item.content.length > MAX_TOTAL_BYTES) {
          setFileError('Total CSS size limit (5 MB) reached.');
          break;
        }
        const existingIndex = next.findIndex((f) => f.name === item.name);
        if (existingIndex >= 0) {
          totalBytes += item.content.length - next[existingIndex].content.length;
          next[existingIndex] = item;
        } else {
          totalBytes += item.content.length;
          next.push(item);
        }
      }
      return next;
    });
  }

  function handleFileChange(e: ChangeEvent<HTMLInputElement>) {
    void ingestFiles(e.target.files);
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (folderInputRef.current) folderInputRef.current.value = '';
  }

  function handleDragOver(e: DragEvent<HTMLDivElement>) {
    if (!e.dataTransfer.types.includes('Files')) return;
    e.preventDefault();
    setIsDragging(true);
  }

  function handleDragLeave(e: DragEvent<HTMLDivElement>) {
    if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
    setIsDragging(false);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    if (!e.dataTransfer.types.includes('Files')) return;
    e.preventDefault();
    setIsDragging(false);
    void ingestFiles(e.dataTransfer.files);
  }

  function removeFile(name: string) {
    setUploadedFiles((prev) => prev.filter((f) => f.name !== name));
    textareaRef.current?.focus();
  }

  function handlePasteChange(e: ChangeEvent<HTMLTextAreaElement>) {
    const val = e.target.value;
    if (val.length > MAX_PASTE_CHARS) {
      setFileError('Pasted CSS was capped at 1.5 MB. For larger themes, run fxcss audit locally.');
      setPastedCss(val.slice(0, MAX_PASTE_CHARS));
      return;
    }
    setFileError('');
    setPastedCss(val);
  }

  function loadSample() {
    setFileError('');
    setUploadedFiles([]);
    setFromMajor(data.baseline.major);
    setScopeChoice('chrome');
    if (hasBeta) setIncludeBeta(true);
    setPastedCss(buildSampleThemeCss(data));
  }

  function clearAll() {
    setPastedCss('');
    setUploadedFiles([]);
    setFileError('');
    textareaRef.current?.focus();
  }

  async function copyChecklist() {
    if (!result) return;
    try {
      await navigator.clipboard.writeText(formatThemeChecklistMarkdown(result));
      setCopiedChecklist(true);
      setCopyAnnouncement('Copied Markdown checklist');
      window.setTimeout(() => setCopiedChecklist(false), 1800);
    } catch {
      setCopyAnnouncement('Could not copy checklist automatically.');
    }
  }

  const stableCount = result
    ? result.stableRenames.length + result.stableRemoved.length
    : 0;
  const betaCount = result ? result.betaWarnings.length : 0;
  const totalFindings = stableCount + betaCount;

  return (
    <section className="checker-panel" aria-labelledby={headingId}>
      <div className="checker-header">
        <div>
          <h2 id={headingId}>Check your theme CSS</h2>
          <p>
            Paste your <code>userChrome.css</code> or drop a theme folder to get a
            tailored list of classes, IDs, and custom properties to update. Runs
            entirely in your browser — nothing is uploaded.
          </p>
        </div>
        <div className="checker-quick-actions">
          <button type="button" className="checker-sample-btn" onClick={loadSample}>
            <Wand2 size={15} aria-hidden="true" />
            Load sample CSS
          </button>
          {(pastedCss || uploadedFiles.length > 0) && (
            <button type="button" className="checker-clear-btn" onClick={clearAll}>
              <Trash2 size={14} aria-hidden="true" />
              Clear
            </button>
          )}
        </div>
      </div>

      {loadError && (
        <div className="updates-load-banner" role="alert">
          <span>Could not load the full release history ({loadError}). Checking latest releases only.</span>
          {onRetryLoad && (
            <button type="button" onClick={onRetryLoad}>
              Retry
            </button>
          )}
        </div>
      )}

      <div className="checker-controls">
        <div className="checker-field">
          <label htmlFor={baselineId}>Theme last worked on</label>
          <select
            id={baselineId}
            value={fromMajor}
            onChange={(e) => setFromMajor(Number(e.target.value))}
          >
            {baselineOptions.map((opt) => (
              <option key={opt.major} value={opt.major}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="checker-field">
          <label htmlFor={scopeId}>Stylesheet target</label>
          <select
            id={scopeId}
            value={scopeChoice}
            onChange={(e) => setScopeChoice(e.target.value as CheckerScopeChoice)}
          >
            <option value="chrome">Browser UI (userChrome.css)</option>
            <option value="in-content">In-content pages (userContent.css)</option>
            <option value="both">Both Browser UI &amp; In-content</option>
          </select>
        </div>

        {hasBeta && (
          <label className="checker-checkbox">
            <input
              type="checkbox"
              checked={includeBeta}
              onChange={(e) => setIncludeBeta(e.target.checked)}
            />
            <span>
              Include Firefox {data.releases.find((r) => r.channel === 'beta')?.major} Beta
              warnings
            </span>
          </label>
        )}
      </div>

      <div
        className={`checker-dropzone ${isDragging ? 'is-dragging' : ''}`}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      >
        <div className="checker-input-top">
          <label htmlFor={textareaId}>Paste CSS or drop .css files here</label>
          <div className="checker-upload-wrap">
            <input
              ref={fileInputRef}
              type="file"
              accept=".css,text/css"
              multiple
              tabIndex={-1}
              aria-hidden="true"
              className="sr-only"
              onChange={handleFileChange}
            />
            <input
              ref={folderInputRef}
              type="file"
              accept=".css,text/css"
              multiple
              tabIndex={-1}
              aria-hidden="true"
              className="sr-only"
              onChange={handleFileChange}
              {...({ webkitdirectory: '' } as Record<string, string>)}
            />
            <button
              type="button"
              className="checker-upload-btn"
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload size={14} aria-hidden="true" />
              Choose .css files
            </button>
            <button
              type="button"
              className="checker-upload-btn"
              onClick={() => folderInputRef.current?.click()}
            >
              <FolderOpen size={14} aria-hidden="true" />
              Choose folder
            </button>
          </div>
        </div>

        {uploadedFiles.length > 0 && (
          <ul className="checker-file-chips" aria-label="Loaded CSS files">
            {uploadedFiles.map((file) => (
              <li key={file.name}>
                <FileCode2 size={14} aria-hidden="true" />
                <span className="mono">{file.name}</span>
                <button
                  type="button"
                  onClick={() => removeFile(file.name)}
                  aria-label={`Remove ${file.name}`}
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        )}

        <textarea
          ref={textareaRef}
          id={textareaId}
          className="checker-textarea mono"
          rows={7}
          value={pastedCss}
          onChange={handlePasteChange}
          placeholder={`:root {\n  --urlbarView-padding: 6px;\n  --tab-inline-padding: 10px;\n}\ntoolbarbutton.tab-close-button { opacity: 0.9; }`}
          spellCheck={false}
        />

        {fileError && (
          <p className="checker-error" role="alert">
            {fileError}
          </p>
        )}
      </div>

      <output className="checker-status">
        {loadingFull
          ? 'Loading full Firefox release history…'
          : result
            ? `Checked ${result.stats.totalUnique} unique CSS name${result.stats.totalUnique === 1 ? '' : 's'} (${result.stats.uniqueClasses} classes, ${result.stats.uniqueIds} IDs, ${result.stats.uniqueProperties} custom properties) across ${result.stats.filesChecked} file${result.stats.filesChecked === 1 ? '' : 's'}: ${totalFindings} update${totalFindings === 1 ? '' : 's'} to review.`
            : ''}
      </output>
      <output className="sr-only" aria-live="polite">
        {copyAnnouncement}
      </output>

      {result && (
        <div className="checker-results">
          <div className="checker-results-head">
            <div className="checker-results-summary">
              {totalFindings === 0 ? (
                <span className="checker-ok-badge">
                  <CheckCircle2 size={16} aria-hidden="true" />
                  No tracked selector changes found
                </span>
              ) : (
                <span className="checker-count-badge">
                  {totalFindings} item{totalFindings === 1 ? '' : 's'} to review
                </span>
              )}
              <span className="checker-range-note">
                Firefox {result.fromMajor} → {result.targetStableVersion}
                {includeBeta && result.betaVersion ? ` + ${result.betaVersion}` : ''}
              </span>
            </div>

            {totalFindings > 0 && (
              <button
                type="button"
                className="checker-copy-checklist"
                onClick={copyChecklist}
              >
                {copiedChecklist ? (
                  <>
                    <Check size={14} aria-hidden="true" />
                    Copied checklist
                  </>
                ) : (
                  <>
                    <ClipboardCopy size={14} aria-hidden="true" />
                    Copy Markdown checklist
                  </>
                )}
              </button>
            )}
          </div>

          {totalFindings === 0 ? (
            <div className="checker-clean">
              <p>
                None of the {result.stats.totalUnique} unique classes, IDs, or custom
                properties found in your CSS were renamed or removed in our Linux{' '}
                <code>omni.ja</code> diffs between Firefox {result.fromMajor} and{' '}
                {result.targetStableVersion}
                {includeBeta && result.betaVersion ? ` (including ${result.betaVersion})` : ''}.
              </p>
              <p>
                This static check covers shipped markup and stylesheets only — it cannot
                verify runtime-constructed DOM classes, layout changes, or macOS/Windows-only
                rules. Run <code>fxcss audit --firefox beta</code> locally to verify against
                a live browser.
              </p>
            </div>
          ) : (
            <div className="updates-sections">
              {result.stableRenames.length > 0 && (
                <section className="updates-group updates-group-renames">
                  <div className="updates-group-head">
                    <h3>
                      <ArrowLeftRight size={16} aria-hidden="true" />
                      Update these renamed selectors ({result.stableRenames.length})
                    </h3>
                    <p>
                      To keep older ESR {data.baseline.major} users styled too, use the
                      compatibility snippet (<code>:is(#old, .new)</code> or{' '}
                      <code>var(--new, var(--old))</code>).
                    </p>
                  </div>
                  <ul className="updates-list">
                    {result.stableRenames.map((item) => (
                      <FindingRow
                        key={`st-ren-${item.fromKind}:${item.from}`}
                        item={item}
                        onAnnounce={setCopyAnnouncement}
                      />
                    ))}
                  </ul>
                </section>
              )}

              {result.stableRemoved.length > 0 && (
                <section className="updates-group updates-group-removed">
                  <div className="updates-group-head">
                    <h3>Removed selectors ({result.stableRemoved.length})</h3>
                    <p>
                      No longer present in shipped Firefox {result.targetStableVersion}{' '}
                      markup or stylesheets for the selected target.
                    </p>
                  </div>
                  <ul className="updates-list">
                    {result.stableRemoved.map((item) => (
                      <FindingRow
                        key={`st-rem-${item.fromKind}:${item.from}`}
                        item={item}
                        onAnnounce={setCopyAnnouncement}
                      />
                    ))}
                  </ul>
                </section>
              )}

              {result.betaWarnings.length > 0 && result.betaVersion && (
                <section className="updates-group updates-group-beta">
                  <div className="updates-group-head">
                    <h3>
                      <AlertTriangle size={16} aria-hidden="true" />
                      Changing next in Firefox {result.betaMajor} Beta ({result.betaWarnings.length})
                    </h3>
                    <p>
                      Still works in Stable {result.targetStableVersion}, but renamed or
                      removed in {result.betaVersion}.
                    </p>
                  </div>
                  <ul className="updates-list">
                    {result.betaWarnings.map((item) => (
                      <FindingRow
                        key={`beta-${item.fromKind}:${item.from}-${item.change}`}
                        item={item}
                        onAnnounce={setCopyAnnouncement}
                      />
                    ))}
                  </ul>
                </section>
              )}
            </div>
          )}

          {result.alreadyHandled.length > 0 && (
            <details className="checker-handled">
              <summary>
                Already handled ({result.alreadyHandled.length}) — your CSS already includes
                the new name alongside the old one
              </summary>
              <ul className="updates-list">
                {result.alreadyHandled.map((item) => (
                  <FindingRow
                    key={`handled-${item.fromKind}:${item.from}`}
                    item={item}
                    onAnnounce={setCopyAnnouncement}
                  />
                ))}
              </ul>
            </details>
          )}

          <div className="checker-cli-note">
            <span>
              Want automatic <code>@import</code> walking and a ready-to-apply diff?
            </span>
            <Link className="text-link" href="/docs/audit">
              Run fxcss audit --patch <ArrowUpRight size={14} aria-hidden="true" />
            </Link>
          </div>
        </div>
      )}
    </section>
  );
}
