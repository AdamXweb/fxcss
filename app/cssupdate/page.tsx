import type { Metadata } from 'next';
import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { SiteHeader, Footer } from '../components/site-chrome';
import { FirefoxUpdatesExplorer } from '../components/firefox-updates-explorer';
import { CopyCommand } from '../components/copy-command';
import { shareCard } from '../../lib/share-card';
import firefoxUpdates from '../../content/firefox-updates.json';
import type { FirefoxUpdatesDataset } from '../../lib/firefox-updates';

const data = firefoxUpdates as FirefoxUpdatesDataset;
const latestStable =
  data.releases.find((r) => r.channel === 'stable') ?? data.releases[0];
const beta = data.releases.find((r) => r.channel === 'beta');

export const metadata: Metadata = {
  title: 'Firefox CSS updates',
  description:
    'Browse the classes, IDs, and CSS custom properties that Firefox renames, removes, or adds in each major release and upcoming Beta, or check your own theme CSS.',
  alternates: { canonical: '/cssupdate' },
  ...shareCard({ url: '/cssupdate' }),
};

export default function FirefoxUpdatesPage() {
  return (
    <div className="updates-page-shell">
      <SiteHeader active="cssupdate" />
      <main id="main" className="updates-page content-width">
        <header className="updates-hero">
          <div className="updates-hero-kicker">
            <span className="eyebrow">FIREFOX CSS UPDATES</span>
            <span className="updates-hero-range">
              {data.baseline.version} → {latestStable?.version}
              {beta ? ` (+ ${beta.version})` : ''}
            </span>
          </div>
          <h1>
            What Firefox changed.
            <br />
            <span>Every update, selector by selector.</span>
          </h1>
          <p className="updates-hero-lead">
            The browser UI classes, IDs, and CSS custom properties that Firefox
            renames, removes, or introduces in each release — extracted directly
            from Mozilla’s shipped <code>omni.ja</code> archives so you can spot
            theme breakage before your users do.
          </p>
        </header>

        <FirefoxUpdatesExplorer data={data} />

        <section className="updates-method" aria-labelledby="method-heading">
          <div className="updates-method-copy">
            <h2 id="method-heading">How this is measured</h2>
            <p>
              Each release is measured by downloading Firefox’s official Linux
              major release (<code>N.0</code>, starting from{' '}
              <code>{data.baseline.version}</code> for ESR {data.baseline.major})
              from <code>{data.source.archive}</code> and scanning{' '}
              <code>omni.ja</code> and <code>browser/omni.ja</code> for class
              names, element IDs, and CSS custom properties — the same source
              extraction that powers{' '}
              <Link href="/docs/support">fxcss support</Link>. Entries are
              grouped into Browser UI (<code>userChrome.css</code>), In-content
              pages (<code>userContent.css</code>), and DevTools.
            </p>
            <p>
              Because this reads shipped source files on Linux, names built
              dynamically at runtime or markup specific to macOS or Windows will
              not appear here. To verify your own theme against the Firefox on
              your machine, run <code>fxcss audit</code>.
            </p>
          </div>
          <div className="updates-method-commands">
            <p className="updates-method-label">Check your theme locally</p>
            <CopyCommand command="fxcss audit --firefox beta" compact />
            <CopyCommand command="fxcss support --base HEAD~1 --head ." compact />
            <Link className="text-link" href="/docs/tracking-firefox-compatibility">
              Tracking Firefox compatibility <ArrowUpRight size={15} aria-hidden="true" />
            </Link>
          </div>
        </section>
      </main>
      <Footer />
    </div>
  );
}
