import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import {
  buildSampleThemeCss,
  checkThemeCss,
  compatibilitySnippet,
  extractCssTokens,
  formatReleaseDate,
  formatSelector,
  formatThemeChecklistMarkdown,
  pickTeaserHighlights,
  searchFirefoxUpdates,
} from '../lib/firefox-updates.ts';

const summary = JSON.parse(
  fs.readFileSync(new URL('../content/firefox-updates.json', import.meta.url), 'utf8'),
);
const fullAssetBytes = fs.readFileSync(
  new URL('../public' + summary.dataUrl, import.meta.url),
);
const liveDataset = JSON.parse(fullAssetBytes.toString('utf8'));

// Frozen fixture dataset so behaviour tests never break when Firefox ships or ESR rolls over.
const FIXTURE_DATASET = {
  schemaVersion: 2,
  source: {
    platform: 'linux-x86_64',
    archive: 'archive.mozilla.org',
    productDetails: 'product-details.mozilla.org',
  },
  baseline: {
    version: '150.0',
    major: 150,
    esr: '150.1.0esr',
    releaseDate: '2026-01-01',
  },
  latestStable: '152.0',
  beta: '153.0b2',
  releases: [
    {
      id: 'v153-beta',
      version: '153.0b2',
      major: 153,
      fromVersion: '152.0',
      fromMajor: 152,
      channel: 'beta',
      releaseDate: '2026-04-01',
      scopes: {
        chrome: {
          counts: {
            renames: 1,
            removed: 1,
            added: 0,
            byKind: {
              class: { renames: 1, removed: 0, added: 0 },
              id: { renames: 1, removed: 0, added: 0 },
              property: { renames: 0, removed: 1, added: 0 },
            },
          },
          renames: [
            {
              fromKind: 'id',
              toKind: 'class',
              from: 'urlbar-background',
              to: 'urlbar-background',
              confidence: 'exact',
              area: 'Address bar',
              file: 'urlbar.css',
            },
          ],
          removed: [
            {
              kind: 'property',
              name: '--urlbarview-padding',
              area: 'Address bar',
              file: 'urlbar.css',
            },
          ],
          added: [],
        },
        'in-content': {
          counts: {
            renames: 0,
            removed: 1,
            added: 0,
            byKind: {
              class: { renames: 0, removed: 1, added: 0 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 0, removed: 0, added: 0 },
            },
          },
          renames: [],
          removed: [
            {
              kind: 'class',
              name: 'shared-row',
              area: 'Settings',
              file: 'preferences.css',
              stillIn: ['chrome'],
            },
          ],
          added: [],
        },
        devtools: {
          counts: {
            renames: 0,
            removed: 0,
            added: 0,
            byKind: {
              class: { renames: 0, removed: 0, added: 0 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 0, removed: 0, added: 0 },
            },
          },
          renames: [],
          removed: [],
          added: [],
        },
      },
    },
    {
      id: 'v152',
      version: '152.0',
      major: 152,
      fromVersion: '151.0',
      fromMajor: 151,
      channel: 'stable',
      releaseDate: '2026-03-01',
      scopes: {
        chrome: {
          counts: {
            renames: 2,
            removed: 1,
            added: 1,
            byKind: {
              class: { renames: 1, removed: 1, added: 1 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 1, removed: 0, added: 0 },
            },
          },
          renames: [
            {
              fromKind: 'property',
              toKind: 'property',
              from: '--urlbarView-padding',
              to: '--urlbarview-padding',
              confidence: 'exact',
              area: 'Address bar',
              file: 'urlbar.css',
            },
            {
              fromKind: 'class',
              toKind: 'class',
              from: 'tab-old',
              to: 'tab-new',
              confidence: 'likely',
              area: 'Tabs',
              file: 'tabbrowser.css',
            },
          ],
          removed: [
            {
              kind: 'class',
              name: 'gone-widget',
              area: 'Toolbars & window',
              file: 'browser.css',
            },
          ],
          added: [
            {
              kind: 'class',
              name: 'readded-badge',
              area: 'Tabs',
              file: 'tabbrowser.css',
            },
          ],
        },
        'in-content': {
          counts: {
            renames: 0,
            removed: 0,
            added: 0,
            byKind: {
              class: { renames: 0, removed: 0, added: 0 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 0, removed: 0, added: 0 },
            },
          },
          renames: [],
          removed: [],
          added: [],
        },
        devtools: {
          counts: {
            renames: 0,
            removed: 0,
            added: 0,
            byKind: {
              class: { renames: 0, removed: 0, added: 0 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 0, removed: 0, added: 0 },
            },
          },
          renames: [],
          removed: [],
          added: [],
        },
      },
    },
    {
      id: 'v151',
      version: '151.0',
      major: 151,
      fromVersion: '150.0',
      fromMajor: 150,
      channel: 'release',
      releaseDate: '2026-02-01',
      scopes: {
        chrome: {
          counts: {
            renames: 0,
            removed: 1,
            added: 0,
            byKind: {
              class: { renames: 0, removed: 1, added: 0 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 0, removed: 0, added: 0 },
            },
          },
          renames: [],
          removed: [
            {
              kind: 'class',
              name: 'readded-badge',
              area: 'Tabs',
              file: 'tabbrowser.css',
            },
          ],
          added: [],
        },
        'in-content': {
          counts: {
            renames: 0,
            removed: 0,
            added: 0,
            byKind: {
              class: { renames: 0, removed: 0, added: 0 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 0, removed: 0, added: 0 },
            },
          },
          renames: [],
          removed: [],
          added: [],
        },
        devtools: {
          counts: {
            renames: 0,
            removed: 0,
            added: 0,
            byKind: {
              class: { renames: 0, removed: 0, added: 0 },
              id: { renames: 0, removed: 0, added: 0 },
              property: { renames: 0, removed: 0, added: 0 },
            },
          },
          renames: [],
          removed: [],
          added: [],
        },
      },
    },
  ],
};

test('recorded Firefox updates summary and hashed full asset agree and stay clean', () => {
  assert.equal(summary.schemaVersion, 2);
  assert.equal(liveDataset.schemaVersion, 2);
  const expectedHash = crypto
    .createHash('sha256')
    .update(fullAssetBytes)
    .digest('hex')
    .slice(0, 16);
  assert.equal(summary.dataUrl, `/firefox-updates/data-${expectedHash}.json`);
  assert.equal(summary.releases.length, liveDataset.releases.length);
  assert.ok(liveDataset.baseline.major >= 140);
  assert.ok(liveDataset.releases.length >= 1);

  for (let i = 0; i < liveDataset.releases.length; i++) {
    const rel = liveDataset.releases[i];
    assert.equal(rel.major, rel.fromMajor + 1, `${rel.id}: consecutive major bump`);
    if (i > 0) {
      assert.equal(
        liveDataset.releases[i - 1].fromMajor,
        rel.major,
        `releases chain continuously at ${rel.id}`,
      );
    }
    for (const scope of ['chrome', 'in-content', 'devtools']) {
      const diff = rel.scopes[scope];
      assert.equal(diff.counts.renames, diff.renames.length, `${rel.id}.${scope} renames count`);
      assert.equal(diff.counts.removed, diff.removed.length, `${rel.id}.${scope} removed count`);
      assert.equal(diff.counts.added, diff.added.length, `${rel.id}.${scope} added count`);
      for (const item of [...diff.removed, ...diff.added]) {
        assert.ok(!item.name.endsWith('-'), `${rel.id}.${scope}: trailing dash ${item.name}`);
        if (item.kind === 'id') {
          assert.doesNotMatch(
            item.name,
            /^[0-9a-fA-F]{6}$/,
            `${rel.id}.${scope}: hex colour parsed as id ${item.name}`,
          );
        }
      }
    }
  }
});

test('selector formatting, compatibility snippets, and release dates render cleanly', () => {
  assert.equal(formatSelector('class', 'tab-background'), '.tab-background');
  assert.equal(formatSelector('id', 'urlbar'), '#urlbar');
  assert.equal(formatSelector('property', '--tab-padding-inline'), '--tab-padding-inline');
  assert.equal(
    compatibilitySnippet('id', 'urlbar-background', 'class', 'urlbar-background'),
    ':is(#urlbar-background, .urlbar-background)',
  );
  assert.equal(
    compatibilitySnippet('property', '--old-prop', 'property', '--new-prop'),
    'var(--new-prop, var(--old-prop))',
  );
  assert.equal(formatReleaseDate('2026-12-08'), '8 Dec 2026');
  assert.equal(formatReleaseDate('2027-01-08'), '8 Jan 2027');
});

test('CSS extractor handles compound selectors, data URIs, quoted comment markers, and [id="..."]', () => {
  const css = [
    '/* #fake-comment-id .fake-comment-class --fake-prop */',
    ':root {',
    '  --urlbarView-padding: 6px;',
    '  color: #a57ce4;',
    '  content: "/* not a comment";',
    '  background-image: url("data:image/svg+xml,<svg fill=\'rgb(0,0,0)\'></svg>");',
    '}',
    'toolbarbutton.tab-close-button.selected#active-tab[id="urlbar-background"] {',
    '  margin: var(--tab-inline-padding);',
    '}',
  ].join('\n');

  const tokens = extractCssTokens([{ name: 'userChrome.css', content: css }]);
  const keys = new Set(tokens.map((t) => `${t.kind}:${t.name}`));
  assert.ok(keys.has('property:--urlbarView-padding'));
  assert.ok(keys.has('property:--tab-inline-padding'));
  assert.ok(keys.has('class:tab-close-button'), 'type-qualified class');
  assert.ok(keys.has('class:selected'), 'chained compound class');
  assert.ok(keys.has('id:active-tab'), 'compound id');
  assert.ok(keys.has('id:urlbar-background'), 'attribute id selector');
  assert.ok(!keys.has('id:a57ce4'));
  assert.ok(!keys.has('id:fake-comment-id'));
  assert.ok(!keys.has('class:fake-comment-class'));

  const compound = tokens.find((t) => t.name === 'tab-close-button');
  assert.deepEqual(compound.occurrences, [{ file: 'userChrome.css', line: 8 }]);
});

test('theme checker handles Stable->Beta chains, already-handled rules, re-additions, and stillIn scopes', () => {
  const css = [
    ':root { --urlbarView-padding: 8px; }',
    '.tab-old, .tab-new { border: 0; }',
    '.readded-badge { display: flex; }',
    '.gone-widget { opacity: 0.5; }',
    '.shared-row { gap: 4px; }',
    '#urlbar-background { background: red; }',
  ].join('\n');

  const res = checkThemeCss([{ name: 'userChrome.css', content: css }], FIXTURE_DATASET, {
    fromMajor: 150,
    includeBeta: true,
    scopes: ['chrome', 'in-content'],
  });

  // `--urlbarView-padding` renamed to `--urlbarview-padding` in v152 AND that target is removed in v153 Beta!
  assert.ok(
    res.stableRenames.some(
      (f) => f.from === '--urlbarView-padding' && f.to === '--urlbarview-padding' && f.major === 152,
    ),
  );
  assert.ok(
    res.betaWarnings.some(
      (f) => f.change === 'removed' && f.from === '--urlbarview-padding' && f.major === 153,
    ),
    'Stable rename carries forward into Beta check',
  );
  assert.ok(
    res.betaWarnings.some(
      (f) => f.change === 'rename' && f.from === 'urlbar-background' && f.toKind === 'class',
    ),
  );

  // `.tab-old` + `.tab-new` both present -> alreadyHandled, NOT nagged in stableRenames.
  assert.ok(res.alreadyHandled.some((f) => f.from === 'tab-old'));
  assert.ok(!res.stableRenames.some((f) => f.from === 'tab-old'));

  // `.readded-badge` removed in 151 then re-added in 152 -> no warning.
  assert.ok(!res.stableRemoved.some((f) => f.from === 'readded-badge'));

  // `.shared-row` removed in in-content but stillIn chrome -> no false positive when chrome is active.
  assert.ok(!res.betaWarnings.some((f) => f.from === 'shared-row'));

  // `.gone-widget` removed in 152 -> flagged.
  assert.ok(res.stableRemoved.some((f) => f.from === 'gone-widget'));

  // Baseline coinciding with current Stable only evaluates Beta.
  const betaOnly = checkThemeCss([{ name: 'userChrome.css', content: css }], FIXTURE_DATASET, {
    fromMajor: 152,
    includeBeta: true,
    scopes: ['chrome'],
  });
  assert.equal(betaOnly.stableRenames.length, 0);
  assert.equal(betaOnly.stableRemoved.length, 0);
  assert.ok(betaOnly.betaWarnings.some((f) => f.from === 'urlbar-background'));

  // Markdown checklist includes confidence and compat fix.
  const md = formatThemeChecklistMarkdown(res);
  assert.match(md, /`--urlbarView-padding` → `--urlbarview-padding`/);
  assert.match(md, /compat: `var\(--urlbarview-padding, var\(--urlbarView-padding\)\)`/);
});

test('cross-release search and teaser highlights work on fixture and live datasets', () => {
  const matches = searchFirefoxUpdates(FIXTURE_DATASET.releases, 'urlbarView');
  assert.ok(matches.some((m) => m.change === 'rename' && m.releaseId === 'v152'));

  const teaser = pickTeaserHighlights(FIXTURE_DATASET, 4);
  assert.ok(teaser.length >= 2);
  assert.ok(teaser.some((t) => t.channel === 'stable'));
  assert.ok(teaser.some((t) => t.channel === 'beta'));

  const liveTeaser = pickTeaserHighlights(summary, 4);
  assert.ok(liveTeaser.length >= 2);
  const sample = buildSampleThemeCss(liveDataset);
  assert.ok(sample.includes(':root'));
});

test('Python omni.ja extractor handles compound selectors, 0-byte ZIP entries, corrupt deflate, and strict kind switches', () => {
  const script = `
import io, struct, tempfile, zipfile, zlib
from pathlib import Path
import importlib.util

spec = importlib.util.spec_from_file_location("bfu", "scripts/build-firefox-updates.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# 1. Compound selectors + string/comment masking
css = '''
:root { content: "/* keep"; background: url("data:image/svg+xml,<svg fill='rgb(0,0,0)'></svg>"); }
toolbarbutton.tab-close-button.selected#active-tab { color: #abcdef; }
'''
sels = list(mod.css_selectors(css))
assert len(sels) == 2
found = []
for s in sels:
    found.extend(mod.SELECTOR_NAME.findall(mod.CSS_ATTR.sub(" ", s)))
assert (".", "tab-close-button") in found
assert (".", "selected") in found
assert ("#", "active-tab") in found
assert ("#", "abcdef") not in found

# 2. Zero-byte ZIP entry followed immediately by a stylesheet
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "test.ja"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("empty/", b"")
        zf.writestr("chrome/browser/skin/a.css", b".after-empty { color: red; }", compress_type=zipfile.ZIP_DEFLATED)
    entries = dict(mod.read_entries(p))
    assert "chrome/browser/skin/a.css" in entries
    assert b".after-empty" in entries["chrome/browser/skin/a.css"]

    # 3. Corrupted deflate must raise instead of silently returning empty bytes
    bad = Path(d) / "bad.ja"
    name = b"chrome/browser/skin/corrupt.css"
    corrupt_payload = b"\\xff\\xff\\xff\\xff"
    hdr = struct.pack("<IHHHHHIIIHH", 0x04034b50, 20, 0, 8, 0, 0, 0, len(corrupt_payload), 10, len(name), 0)
    bad.write_bytes(hdr + name + corrupt_payload)
    try:
        list(mod.read_entries(bad))
        raise AssertionError("expected corrupt deflate to fail")
    except (zlib.error, RuntimeError):
        pass

# 4. Kind switch requires newly added target (never pairs with pre-existing name)
prev = {
    "chrome": {"class": {"foo": "a.css"}, "id": {"foo": "b.css"}, "property": {}},
    "in-content": {"class": {}, "id": {}, "property": {}},
    "devtools": {"class": {}, "id": {}, "property": {}},
}
curr = {
    "chrome": {"class": {"foo": "a.css"}, "id": {}, "property": {}},
    "in-content": {"class": {}, "id": {}, "property": {}},
    "devtools": {"class": {}, "id": {}, "property": {}},
}
diff = mod.diff_scope(prev, curr, "chrome")
assert diff["renames"] == [], f"unexpected false kind-switch: {diff['renames']}"
assert [r["name"] for r in diff["removed"]] == ["foo"]
print("OK")
`;
  const out = execFileSync('python3', ['-c', script], { encoding: 'utf8' });
  assert.equal(out.trim(), 'OK');
});
