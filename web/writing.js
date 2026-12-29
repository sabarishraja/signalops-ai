// A company's writing rules: what its messages must not say, and how long they may be.
import { button, html, isReadOnly, panel } from './ui.js';

/** The rules as sentences, for people who can only read them. */
function inWords(rules) {
  return [rules.avoid.length ? 'Avoid: ' + rules.avoid.join(', ') + '.' : '', rules.email_words ? 'Emails and follow-ups have up to ' + rules.email_words + ' words.' : '',
    rules.no_exclamation ? 'No exclamation marks.' : ''].filter(Boolean);
}

export function writingRulesPanel(rules) {
  if (!rules) return '';
  const about = '<p class="muted fine">Every draft a prospect would read or hear is checked. One that breaks a rule is held until someone rewords it. Approved drafts stay approved.</p>';
  if (isReadOnly()) return panel('Writing rules', '<div class="panel-body stack">' + about + (inWords(rules).map(line => '<p class="break">' + html(line) + '</p>').join('') || '<p>No rules yet.</p>') + '</div>');
  return panel('Writing rules', '<form id="writing-rules-form" class="panel-body stack">' + about +
    '<label class="field"><span>Phrases to avoid</span><textarea name="avoid" rows="4" maxlength="2600" placeholder="circle back&#10;game changer">' + html(rules.avoid.join('\n')) + '</textarea><small>One on each line, up to 40.</small></label>' +
    '<label class="field short"><span>Most words in an email or follow-up</span><input name="email_words" type="number" min="30" max="125" inputmode="numeric" value="' + html(rules.email_words ?? '') + '"><small>30 to 125. Empty keeps the built-in limits.</small></label>' +
    '<label class="check"><input type="checkbox" name="no_exclamation"' + (rules.no_exclamation ? ' checked' : '') + '> No exclamation marks</label>' +
    '<p class="form-error" id="writing-rules-error" role="alert"></p><div>' + button('Save rules', { type: 'submit' }) + '</div></form>');
}

export function readWritingRules(form) {
  const fields = new FormData(form);
  const avoid = String(fields.get('avoid')).split('\n').map(line => line.trim()).filter(Boolean);
  if (avoid.length > 40) throw new Error('Keep up to 40 phrases. You have ' + avoid.length + '.');
  const long = avoid.find(phrase => phrase.length > 60);
  if (long) throw new Error('Keep each phrase to 60 characters. This one is longer: ' + long.slice(0, 40) + '…');
  const words = String(fields.get('email_words')).trim();
  return { avoid, email_words: words ? Number(words) : null, no_exclamation: fields.has('no_exclamation') };
}

export const savedRules = held => 'Rules saved. ' + (held ? held + (held === 1 ? ' waiting draft breaks' : ' waiting drafts break') + ' one and ' + (held === 1 ? 'is' : 'are') + ' held.' : 'No waiting draft breaks one.');
