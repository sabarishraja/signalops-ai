// The lines of a draft: what each one is, what backs it, and how an edited line goes back into the text.
import { html, when, isReadOnly } from './ui.js';

export const unsourced = review => (review?.lines ?? []).filter(line => line.kind === 'unsupported');

/** held: the checks failed. check: a line has no source. ready: a person can approve it. */
export function draftState(draft) {
  if (draft.review?.status !== 'pass') return 'held';
  return unsourced(draft.review).length ? 'check' : 'ready';
}

/** `asked` says whether someone's request for a change holds a draft. */
export function tally(drafts, asked = () => false) {
  const totals = { ready: 0, check: 0, held: 0 };
  for (const draft of drafts) totals[asked(draft) ? 'held' : draftState(draft)] += 1;
  return totals;
}

/** Nothing worth writing about was found, so every draft is held for the same reason. */
export const needsSource = account => !account.strongest_signal && account.drafts.length > 0 && account.drafts.every(draft => draftState(draft) === 'held');

const chips = {
  evidence: ['chip-src', 'Source'], seller: ['chip-sel', 'Seller claim'], unsupported: ['chip-no', 'No source'],
  ask: ['chip-plain', 'Question'], framing: ['chip-plain', 'Framing'], edited: ['chip-plain', 'Not checked']
};
const marks = { evidence: 'mark-src', seller: 'mark-sel', unsupported: 'mark-no' };

function kindOf(part) {
  if (!part.line || part.text !== part.line.text) return 'edited';
  if (part.line.kind === 'ask') return part.text.trim().endsWith('?') ? 'ask' : 'framing';
  return chips[part.line.kind] ? part.line.kind : 'unsupported';
}

export const chip = kind => '<span class="chip ' + chips[kind][0] + '">' + chips[kind][1] + '</span>';

/** Split a draft at its checked lines, keeping the text between them so it can be put back unchanged. */
export function partsOf(body, lines) {
  const parts = [];
  let from = 0;
  for (const line of lines ?? []) {
    const at = body.indexOf(line.text, from);
    if (at < 0) {
      parts.length = 0;
      break;
    }
    parts.push({ before: body.slice(from, at), text: line.text, line });
    from = at + line.text.length;
  }
  if (parts.length) return { parts, tail: body.slice(from) };
  // The labels do not match this text: show it paragraph by paragraph, unlabelled.
  const plain = body.split(/(\n+)/);
  for (let index = 0; index < plain.length; index += 2) parts.push({ before: plain[index - 1] ?? '', text: plain[index], line: null });
  return { parts, tail: '' };
}

const LABEL = /(?:^|(?<=\n))(Subject|[A-Z][A-Za-z ]{2,30}):\s+([“"]?)$/;

/** The words before a line that name it, such as "Subject". */
export const partLabel = part => LABEL.exec(part.before)?.[1] ?? '';

/** Take one line out, with its label when nothing else shares its paragraph. */
export function withoutPart({ parts, tail }, index) {
  const { before } = parts[index];
  const after = parts[index + 1]?.before ?? tail;
  const inside = index + 1 < parts.length && !after.includes('\n');
  const quoted = LABEL.exec(before)?.[2];
  let joined = inside ? before + after.trimStart() : before.replace(LABEL, '').trimEnd() + (quoted ? after.replace(/^[”"]/, '') : after);
  if (index === 0 && !inside) joined = joined.trimStart();
  const rest = parts.filter((_, at) => at !== index);
  if (index < rest.length) {
    rest[index] = { ...rest[index], before: joined };
    return { parts: rest, tail };
  }
  return { parts: rest, tail: joined };
}

/** The whole draft again. A line cleared to nothing is left out. */
export function bodyOf(edit) {
  let current = edit;
  for (let index = current.parts.length - 1; index >= 0; index -= 1) {
    if (!current.parts[index].text.trim()) current = withoutPart(current, index);
  }
  return current.parts.map(part => part.before + part.text.trim()).join('') + current.tail;
}

export const published = record => (record.published_at ? when(record.published_at) : 'No date');
export const origin = (record, account) => (record.simulated || account.mode === 'demo' ? 'Simulated source' : 'Public source');

export function sourceButton(account, record) {
  return '<button type="button" class="source-title" data-action="show-evidence" data-value="' + html(account.id + '~' + record.id) + '">' + html(record.title || 'Source') + '</button>';
}

const LONG = 360;
const cutEnd = (text, most) => text.length <= most ? text : text.slice(0, most).replace(/\s+\S*$/, '') + '…';
const cutStart = (text, most) => text.length <= most ? text : '…' + text.slice(-most).replace(/^\S*\s+/, '');

/** A source's words. A long page is cut to `ground`, the sentence a signal rests on, or to `near`, one that only resembles
 *  the line and so is not marked. The source's title opens the whole text. */
export function quoted(record, ground = null, near = '') {
  const text = record.excerpt;
  const words = ground || near;
  const at = words ? text.indexOf(words) : -1;
  if (at < 0) return html(cutEnd(text, LONG));
  const whole = text.length <= LONG;
  const side = whole ? LONG : Math.max(24, Math.floor((LONG - words.length) / 3));
  return html(cutStart(text.slice(0, at), side)) + (ground ? '<mark class="mark-src">' : '') + html(whole ? words : cutEnd(words, LONG)) + (ground ? '</mark>' : '') +
    html(cutEnd(text.slice(at + words.length), side));
}

/** The sentence a signal of this kind rests on in a source, or null. */
export const groundOf = (account, record, category) => (account.signals ?? []).filter(signal => signal.category === category)
  .flatMap(signal => signal.grounds ?? []).find(ground => String(ground.evidence_id) === String(record.id))?.quote ?? null;

/** The sentence of a source that shares the most words with a line. */
function nearest(text, line) {
  const words = value => new Set(value.toLowerCase().match(/[\p{L}\p{N}]{4,}/gu) ?? []);
  const wanted = words(line);
  let best = '', most = 0;
  for (const sentence of text.split(/[.!?\n]+/)) {
    const shared = [...words(sentence)].filter(word => wanted.has(word)).length;
    if (shared > most) [best, most] = [sentence.trim(), shared];
  }
  return best;
}

/** A quote with where it came from. */
export function quoteBlock(account, record, { fresh = false, ground = null, note = '' } = {}) {
  return '<div class="quote"><p>“' + quoted(record, ground) + '”</p><p class="quote-source">' + sourceButton(account, record) + ' <span>· ' + published(record) + ' · ' + origin(record, account) +
    (fresh ? ' · <strong>New</strong>' : '') + '</span></p>' + (note ? '<p class="quote-source">' + html(note) + '</p>' : '') + '</div>';
}

function backing(part, kind, { account, seen, confirmed, editing }) {
  const say = (title, note) => '<strong>' + html(title) + '</strong><span>' + html(note) + '</span>';
  if (kind === 'edited') return say('Changed since the last check', 'Save to label it again.');
  if (kind === 'seller') return say('From your seller profile', 'A hypothesis, not a fact about ' + account.name);
  if (kind === 'unsupported') {
    if (confirmed.includes(part.text)) return say('Confirmed by a person', 'No stored source. It was confirmed when this draft was approved.');
    return say('Nothing backs this line', editing ? 'Reword it, cite a source or remove it.' : 'No stored source or seller claim matches it.');
  }
  if (kind !== 'evidence') return '';
  const record = account.evidence.find(item => String(item.id) === String(part.line.evidence_id));
  if (!record) return say('Source', part.line.note ?? '');
  const ground = groundOf(account, record, part.line.note);  // One page can hold several signals: show this line's own.
  const near = ground ? '' : nearest(record.excerpt, part.text);
  const shown = record.id + (record.excerpt.length > LONG ? '~' + (ground || near) : '');
  if (seen.has(shown)) return sourceButton(account, record) + '<span>Same source as above</span>';
  seen.add(shown);
  return '<p class="line-quote">“' + quoted(record, ground, near) + '”</p>' + sourceButton(account, record) + '<span>' + published(record) + ' · ' + origin(record, account) + '</span>';
}

/** The draft as a table: label, line, and what backs it. `fix` returns the controls for a line with no source. */
export function lineTable(account, draft, { heading = 'Draft', edit = null, editing = false, fix = () => '' } = {}) {
  if (isReadOnly()) editing = false;
  const { parts } = edit ?? partsOf(draft.body, draft.review?.lines);
  const context = { account, editing, seen: new Set(), confirmed: draft.confirmed_lines ?? [] };
  return '<div class="lines-head" aria-hidden="true"><span>Label</span><span>' + html(heading) + '</span><span>What backs it</span></div><ol class="lines' + (editing ? ' editing' : '') + '">' +
    parts.map((part, index) => {
      const kind = kindOf(part);
      const name = partLabel(part);
      const text = '<mark' + (marks[kind] ? ' class="' + marks[kind] + '"' : '') + '>' + html(part.text) + '</mark>';
      const controls = kind === 'unsupported' && !context.confirmed.includes(part.text) ? fix(index, name) : '';
      return '<li class="line line-' + kind + '" data-testid="draft-line"><div class="line-label">' + chip(kind) + '</div><div class="line-draft">' +
        (name ? '<small>' + html(name) + '</small>' : '') +
        (editing ? '<div class="line-text" contenteditable="plaintext-only" role="textbox" spellcheck="true" data-line="' + index + '" aria-label="Line ' + (index + 1) + ', ' + chips[kind][1] + '">' + text + '</div>'
          : '<p class="line-text">' + text + '</p>' + (controls ? '<div class="line-fix">' + controls + '</div>' : '')) +
        '</div><div class="line-backing">' + backing(part, kind, context) + (editing && controls ? '<div class="line-fix">' + controls + '</div>' : '') + '</div></li>';
    }).join('') + '</ol>';
}

export function lineSummary(review) {
  const total = kind => (review.lines ?? []).filter(line => line.kind === kind).length;
  const [sourced, seller, missing] = ['evidence', 'seller', 'unsupported'].map(total);
  return sourced + (sourced === 1 ? ' line' : ' lines') + ' from a source · ' + seller + (seller === 1 ? ' seller claim' : ' seller claims') +
    (missing ? '<strong class="bad"> · ' + missing + (missing === 1 ? ' line has' : ' lines have') + ' no source</strong>' : '');
}

