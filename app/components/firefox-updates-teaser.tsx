import Link from 'next/link';
import { ArrowLeftRight, ArrowRight, ArrowUpRight, FileCheck2 } from 'lucide-react';
import firefoxUpdates from '../../content/firefox-updates.json';
import {
  pickTeaserHighlights,
  releaseLabel,
  type FirefoxUpdatesDataset,
} from '../../lib/firefox-updates';

const data = firefoxUpdates as FirefoxUpdatesDataset;

export function FirefoxUpdatesTeaser() {
  const stable = data.releases.find((r) => r.channel === 'stable') ?? data.releases[0];
  const beta = data.releases.find((r) => r.channel === 'beta');
  const highlights = pickTeaserHighlights(data, 4);
  if (!stable) return null;

  const stableCounts = stable.scopes.chrome.counts;
  const betaCounts = beta?.scopes.chrome.counts;

  return (
    <section className="updates-teaser content-width" aria-labelledby="updates-teaser-heading">
      <div className="updates-teaser-grid">
        <div className="updates-teaser-copy">
          <span className="eyebrow">FIREFOX CSS UPDATES</span>
          <h2 id="updates-teaser-heading">See which Firefox classes changed each release.</h2>
          <p>
            Every Firefox update can rename, move, or retire browser UI classes, IDs, and
            custom properties. Browse every change from ESR {data.baseline.major} through
            Firefox {stable.major}
            {beta ? ` and ${beta.major} Beta` : ''}, or paste your theme’s CSS to check what
            needs updating.
          </p>
          <div className="updates-teaser-pills">
            <Link href={`/cssupdate?release=${stable.id}`} className="updates-teaser-stat">
              <span className="updates-teaser-ver">
                Firefox {stable.major} <span className="updates-pill updates-pill-stable">Latest</span>
              </span>
              <span className="updates-teaser-nums">
                {stableCounts.renames > 0 && (
                  <span className="stat-rename">{stableCounts.renames} renamed</span>
                )}
                <span className="stat-rem">
                  <span aria-hidden="true">−{stableCounts.removed}</span>
                  <span className="sr-only">{stableCounts.removed} removed</span>
                </span>
                <span className="stat-add">
                  <span aria-hidden="true">+{stableCounts.added}</span>
                  <span className="sr-only">{stableCounts.added} added</span>
                </span>
              </span>
            </Link>
            {beta && betaCounts && (
              <Link href={`/cssupdate?release=${beta.id}`} className="updates-teaser-stat">
                <span className="updates-teaser-ver">
                  Firefox {beta.major} <span className="updates-pill updates-pill-beta">Beta</span>
                </span>
                <span className="updates-teaser-nums">
                  {betaCounts.renames > 0 && (
                    <span className="stat-rename">{betaCounts.renames} renamed</span>
                  )}
                  <span className="stat-rem">
                    <span aria-hidden="true">−{betaCounts.removed}</span>
                    <span className="sr-only">{betaCounts.removed} removed</span>
                  </span>
                  <span className="stat-add">
                    <span aria-hidden="true">+{betaCounts.added}</span>
                    <span className="sr-only">{betaCounts.added} added</span>
                  </span>
                </span>
              </Link>
            )}
          </div>
          <div className="updates-teaser-actions">
            <Link className="text-link updates-teaser-link" href="/cssupdate?mode=check">
              <FileCheck2 size={15} aria-hidden="true" />
              Check your CSS <ArrowUpRight size={15} aria-hidden="true" />
            </Link>
            <Link className="text-link updates-teaser-link" href="/cssupdate">
              Browse all {data.releases.length} updates <ArrowUpRight size={15} aria-hidden="true" />
            </Link>
          </div>
        </div>

        <div className="updates-teaser-card">
          <div className="updates-teaser-card-head">
            <span className="updates-teaser-card-title">
              <ArrowLeftRight size={15} aria-hidden="true" />
              Recent Browser UI changes
            </span>
            <span className="updates-teaser-card-meta">
              Firefox {stable.major}
              {beta ? ` & ${beta.major} Beta` : ''}
            </span>
          </div>
          <ul className="updates-teaser-list">
            {highlights.map((item) => (
              <li key={`${item.releaseId}-${item.before}-${item.after ?? ''}`}>
                <Link
                  href={`/cssupdate?release=${item.releaseId}`}
                  className="updates-teaser-row-link"
                >
                  <div className="updates-teaser-item-top">
                    <span
                      className={`updates-pill updates-pill-${item.channel === 'beta' ? 'beta' : 'stable'}`}
                    >
                      {releaseLabel({
                        major: item.major,
                        version: item.version,
                        channel: item.channel,
                      })}
                    </span>
                    <span className="updates-area-tag">{item.area}</span>
                  </div>
                  <div className="updates-teaser-item-code">
                    {item.type === 'rename' && item.after ? (
                      <>
                        <code>{item.before}</code>
                        <ArrowRight size={13} className="updates-arrow" aria-hidden="true" />
                        <span className="sr-only"> renamed to </span>
                        <code>{item.after}</code>
                      </>
                    ) : (
                      <>
                        <span className="updates-sign updates-sign-removed" aria-hidden="true">
                          −
                        </span>
                        <code>{item.before}</code>
                        <span className="updates-teaser-removed-note">removed</span>
                      </>
                    )}
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          <div className="updates-teaser-card-foot">
            <span>Measured from Mozilla’s shipped omni.ja archives</span>
            <Link href="/cssupdate?mode=check">
              Check your theme <ArrowUpRight size={14} aria-hidden="true" />
            </Link>
          </div>
        </div>
      </div>
    </section>
  );
}
