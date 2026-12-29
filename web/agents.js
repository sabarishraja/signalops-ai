// The agents: who works on a campaign, what each bases a result on, how it has done here, and the ones a company makes.
import { alert, badge, button, count, duration, empty, html, icon, isReadOnly, pageHead, panel, safeLink, when } from './ui.js';

const link = (key, query = '') => '#agents/' + encodeURIComponent(key) + query;
const anchor = (text, href, style = 'secondary') => '<a class="button ' + style + '" href="' + html(href) + '">' + html(text) + '</a>';
const kinds = [['company','Company pages'],['news','News'],['jobs','Job posts']];

/** What an agent has done, in counts. Small numbers stay visible, so nobody reads 1 of 1 as a perfect record. */
function work({ stats }) {
  if (!stats.turns) return ['Has not worked here yet'];
  return [count(stats.turns,'turn') + (stats.failed ? ', ' + stats.failed + ' failed' : ''),
    stats.found !== null && 'Found something in ' + stats.found + ' of ' + stats.turns,
    stats.fell_back && 'Rules finished ' + count(stats.fell_back,'turn') + ' after the model failed'].filter(Boolean);
}

function judged({ stats }) {
  if (stats.right !== null) return stats.right + stats.wrong ? stats.right + ' marked right, ' + stats.wrong + ' wrong' : 'No marks yet';
  if (stats.approved !== null) return stats.approved ? stats.unedited + ' of ' + count(stats.approved,'approved draft') + ' left unedited' : 'No approved drafts yet';
  return '';
}

function roster(agents, name) {
  return '<table class="agents" aria-label="' + html(name) + '"><thead><tr><th scope="col">Agent</th><th scope="col">Work in this workspace</th><th scope="col">What people decided</th><th scope="col">Typical time</th></tr></thead><tbody>' +
    agents.map(agent => {
      const [first, ...rest] = work(agent);
      return '<tr data-testid="agent-row"><td><a href="' + link(agent.key) + '">' + html(agent.name) + '</a>' + (agent.scout && !agent.scout.enabled ? ' ' + badge('paused','Paused') : '') + '<small>' + html(agent.job) + '</small></td>' +
        '<td>' + html(first) + rest.map(line => '<small>' + html(line) + '</small>').join('') + '</td><td>' + (html(judged(agent)) || '<span class="sr-only">Not judged by people</span>') + '</td><td>' +
        (agent.stats.median_ms === null ? '<span class="sr-only">Unknown</span>' : '<span class="phone-label">Typical time </span>' + duration(agent.stats.median_ms)) + '</td></tr>';
    }).join('') + '</tbody></table>';
}

const statusOf = { on:['ready','On'], off:['pending','Off'], never:['pending','Never read'] };

function sourcesPanel(sources) {
  return panel('Where agents look','<table class="places" aria-label="Where agents look"><thead><tr><th scope="col">Place</th><th scope="col">What they read</th><th scope="col">How</th><th scope="col">Now</th></tr></thead><tbody>' + sources.map(item =>
    '<tr data-testid="source-row"><td><strong>' + html(item.name) + '</strong></td><td>' + html(item.reads) + '</td><td>' + html(item.how) + '<small>' + html(item.note) + '</small></td><td>' + badge(...(statusOf[item.status] ?? ['pending',item.status])) + '</td></tr>').join('') +
    '</tbody></table>',{text:'Each account page lists the places read for that company.'});
}

export function agentsPage(state) {
  const agents = state.agents ?? [];
  const own = agents.filter(agent => agent.scout);
  return pageHead('Agents','Who works on a campaign, what each one bases a result on, and how it has done here.',isReadOnly() ? '' : '<a class="button primary" href="' + link('new') + '">' + icon('plus',16) + 'New agent</a>') +
    '<div class="sections">' + panel('Your agents',own.length ? roster(own,'Your agents') : empty('You have not made an agent yet','An agent of yours looks for one thing that matters to you, such as a pricing change or a new partner, in the pages the Research agent stored.',
      isReadOnly() ? '' : anchor('Make an agent',link('new')))) +
    panel('Built-in agents',roster(agents.filter(agent => !agent.scout),'Built-in agents'),{text:'In the order they work'}) +
    '<p class="fine muted">These are counts from this workspace, over its latest 2,000 agent turns. Marks show whether people here agreed with an agent. They are not a measured accuracy.</p>' +
    (state.sources?.length ? sourcesPanel(state.sources) : '') + '</div>';
}

function turnRow(turn) {
  const title = turn.account || turn.campaign || 'Deleted campaign';
  return '<details class="run-row" data-testid="agent-turn"><summary><span class="run-marker">' + icon('expand',14) + '</span><span class="run-label"><span>' + html(title) + '</span>' +
    (turn.error || turn.summary ? '<small>' + html(turn.error || turn.summary) + '</small>' : '') + '</span><span class="run-duration" aria-label="Duration">' + duration(turn.duration_ms) + '</span>' + badge(turn.status) + '</summary><dl><dt>When</dt><dd>' + when(turn.at) + '</dd>' +
    (turn.account && turn.campaign ? '<dt>Campaign</dt><dd>' + html(turn.campaign) + '</dd>' : '') +
    (turn.account_id ? '<dt>Account</dt><dd><a class="link" href="#account/' + encodeURIComponent(turn.account_id) + '">Open ' + html(turn.account) + '</a></dd>' : '') +
    (turn.trace.length ? '<dt>What was said</dt><dd><ol class="agent-trace">' + turn.trace.map(item => '<li><strong>' + html(item.agent) + '</strong> ' + html(item.detail) + '</li>').join('') + '</ol></dd>' : '') + '</dl></details>';
}

function rulesPanel(rules) {
  return panel('What counts as a signal','<div class="table-wrap"><table class="rules" aria-label="Signal rules"><thead><tr><th scope="col">Signal</th><th scope="col">Points</th><th scope="col">What it may mean</th></tr></thead><tbody>' + rules.map(rule =>
    '<tr><td><strong>' + html(rule.label) + '</strong>' + (rule.timing ? '<small>A reason to write now</small>' : '') + '</td><td>' + html(rule.points) + '</td><td>' + html(rule.implication) + '</td></tr>').join('') + '</tbody></table></div>',
    {text:'Points add to the signal part of the score'});
}

export function agentPage(state, query) {
  const agent = state.agent;
  if (!agent) return empty('Agent not found','It may have been deleted.',anchor('All agents','#agents'));
  const { scout, stats } = agent;
  if (scout && query.get('edit') && !isReadOnly()) return scoutPage(state,scout);
  const facts = [['Job',agent.job],['Reads',agent.reads],['Bases a result on',agent.grounds],['Limits',agent.limits],['Uses a model',agent.uses_model ? 'Yes, when one is connected' : 'No']];
  if (scout) facts.push(['Phrases',scout.phrases.join(', ')],['In a draft','“… your ' + scout.topic + '”'],['What it may mean',scout.why_it_matters],['Counts as',scout.timing ? 'A reason to write now' : 'A hint of what they need'],['Version',scout.version + ', changed ' + when(scout.updated_at)]);
  const use = [stats.model_calls && count(stats.model_calls,'model call'),stats.tokens && stats.tokens.toLocaleString() + ' tokens',stats.searches && count(stats.searches,'search','searches')].filter(Boolean);
  const numbers = [...work(agent),judged(agent),stats.median_ms !== null && duration(stats.median_ms) + ' for a typical turn',use.length && 'Used ' + use.join(', '),stats.last_at && 'Last worked ' + when(stats.last_at)].filter(Boolean);
  const actions = scout && !isReadOnly() ? button(scout.enabled ? 'Pause' : 'Resume',{action:'pause-agent',value:scout.id}) + anchor('Edit',link(scout.id,'?edit=1')) + button('Delete',{action:'delete-agent',value:scout.id,style:'danger'}) : '';
  return '<a class="link back-link" href="#agents">All agents</a><div class="page-head account-head"><div><h1>' + html(agent.name) + '</h1><p>' + (scout ? 'Made by your team' + (scout.enabled ? '' : '. Paused, so it is left out of runs.') : 'Built in') + '</p></div><div class="page-actions">' + actions + '</div></div>' +
    '<div class="split wide-gap"><div>' + panel('How it works','<dl class="facts-grid panel-body">' + facts.map(([name,text]) => '<dt>' + name + '</dt><dd>' + html(text) + '</dd>').join('') + '</dl>') +
    (agent.rules.length ? rulesPanel(agent.rules) : '') +
    panel('Recent turns',agent.turns.length ? agent.turns.map(turnRow).join('') : '<p class="section-text muted">It has not worked in this workspace yet.</p>',{text:agent.turns.length ? 'Latest ' + agent.turns.length : ''}) + '</div><div>' +
    panel('In this workspace','<ul class="plain-list">' + numbers.map(text => '<li>' + html(text) + '</li>').join('') + '</ul>') +
    (scout ? panel('Campaigns',agent.campaigns.length ? '<ul class="plain-list">' + agent.campaigns.map(name => '<li>' + html(name) + '</li>').join('') + '</ul>'
      : '<p class="section-text">It is in no campaign yet, so it does nothing. Choose it on a campaign.</p><p class="section-text"><a class="link" href="#campaigns">Campaigns</a></p>') : '') + '</div></div>';
}

/** The form for a new agent or an existing one. */
export function scoutPage(state, scout = null) {
  if (isReadOnly()) return empty('Viewers cannot make agents','Ask an owner of this workspace.',anchor('All agents','#agents'));
  const value = scout ?? { name:'', looks_for:'', phrases:[], sources:['company','news','jobs'], topic:'', why_it_matters:'', points:7, timing:false, search:false };
  const text = (title, name, hint, attributes) => '<div class="field"><label for="scout-' + name + '">' + title + '</label><input id="scout-' + name + '" name="' + name + '" value="' + html(value[name]) + '" required ' + attributes + ' aria-describedby="scout-' + name + '-hint"><small id="scout-' + name + '-hint">' + hint + '</small></div>';
  return '<a class="link back-link" href="' + (scout ? link(scout.id) : '#agents') + '">' + (scout ? 'Back to ' + html(scout.name) : 'All agents') + '</a><div class="narrow">' +
    pageHead(scout ? 'Edit ' + scout.name : 'New agent',scout ? 'Changes apply from the next run.' : 'It looks for one thing in the pages the Research agent stored, and quotes the sentence it found.') +
    (scout || !state.templates?.length ? '' : '<div class="templates"><p>Start from an example</p><div class="cluster">' + state.templates.map((item,index) => button(item.name,{action:'agent-template',value:index,small:true})).join('') + '</div></div>') +
    '<form id="scout-form" class="stack"' + (scout ? ' data-id="' + html(scout.id) + '"' : '') + '>' +
    text('Name','name','Shown as the name of the signal.','minlength="2" maxlength="60" autocomplete="off"') +
    text('What to look for','looks_for','One sentence. A model reads it when one is connected.','minlength="5" maxlength="300" autocomplete="off"') +
    '<div class="field"><label for="scout-phrases">Phrases</label><textarea id="scout-phrases" name="phrases" rows="5" required maxlength="700" aria-describedby="scout-phrases-hint">' + html(value.phrases.join('\n')) + '</textarea><small id="scout-phrases-hint">One on each line, up to 10. Put * at the end of a word to match any ending: “partner*” finds “partnered”.</small></div>' +
    '<fieldset class="check-group"><legend>Where to look</legend><div class="checks">' + kinds.map(([key,name]) => '<label class="check"><input type="checkbox" name="sources" value="' + key + '"' + (value.sources.includes(key) ? ' checked' : '') + '> ' + name + '</label>').join('') + '</div></fieldset>' +
    text('How a draft names it','topic','Completes “I saw a public update about your …”','minlength="3" maxlength="60" autocomplete="off"') +
    text('What it may mean for them','why_it_matters','Shown beside the signal as a guess, never as a fact.','minlength="5" maxlength="300" autocomplete="off"') +
    '<div class="field short"><label for="scout-points">Points</label><input id="scout-points" name="points" type="number" min="1" max="10" value="' + html(value.points) + '" required aria-describedby="scout-points-hint"><small id="scout-points-hint">1 to 10, added to the signal part of the score.</small></div>' +
    '<div class="checks column"><label class="check"><input type="checkbox" name="timing"' + (value.timing ? ' checked' : '') + '> It is a reason to write now</label>' +
    '<label class="check"><input type="checkbox" name="search"' + (value.search ? ' checked' : '') + '> Let it make one news search of its own for each account. This uses search credits.</label></div>' +
    '<p class="form-error" id="scout-error" role="alert"></p><div class="cluster">' + button(scout ? 'Save changes' : 'Save agent',{type:'submit',name:'then',value:'save',style:'primary'}) + button('Try it on stored pages',{type:'submit',name:'then',value:'try'}) + '</div>' +
    '<p class="fine muted">Trying it is free. It checks only the phrases, on pages already stored here' + (scout ? ' and on the signals your team marked' : '') + '.</p></form><div id="scout-trial" aria-live="polite"></div></div>';
}

export function readScout(form) {
  const fields = new FormData(form);
  const line = name => String(fields.get(name) ?? '').trim();
  return { name:line('name'), looks_for:line('looks_for'), phrases:[...new Set(line('phrases').split(/\r?\n/).map(item => item.trim()).filter(Boolean))], sources:fields.getAll('sources'),
    topic:line('topic'), why_it_matters:line('why_it_matters'), points:Number(fields.get('points')), timing:fields.has('timing'), search:fields.has('search') };
}

/** What stops a scout from being saved, in words that name the phrase to change. "" when nothing does. */
export function scoutProblem({ sources, phrases }) {
  if (!sources.length) return 'Choose at least one place to look.';
  if (!phrases.length) return 'Enter at least one phrase.';
  if (phrases.length > 10) return 'Use up to 10 phrases. Remove ' + (phrases.length - 10) + '.';
  const short = phrases.find(phrase => phrase.length < 3);
  if (short) return '“' + short + '” is too short. A phrase needs at least 3 characters.';
  const long = phrases.find(phrase => phrase.length > 60);
  return long ? '“' + long.slice(0,30) + '…” is too long. Shorten it to 60 characters.' : '';
}

export function fillScout(form, template) {
  for (const name of ['name','looks_for','topic','why_it_matters','points']) form.elements[name].value = template[name];
  form.elements.phrases.value = template.phrases.join('\n');
  for (const box of form.querySelectorAll('[name="sources"]')) box.checked = template.sources.includes(box.value);
  form.elements.timing.checked = template.timing;
  form.elements.search.checked = template.search;
}

function matches(items, refused) {
  return '<ul class="matches">' + items.map(item => '<li data-testid="' + (refused ? 'trial-refused' : 'trial-match') + '"><p>' + (refused ? '“' + html(item.quote) + '”' : '“<mark class="mark-src">' + html(item.quote) + '</mark>”') + '</p><p class="fine muted">' +
    html(item.account) + ' · ' + html(item.title) + (refused ? ' · ' + html(item.reason) : '') + '</p></li>').join('') + '</ul>';
}

export function trialResult(trial) {
  if (!trial.accounts) return alert('No pages are stored in this workspace yet. Run a campaign first, then try the agent on what it read.');
  return panel(trial.matches.length ? 'It would find ' + count(trial.matches.length,'sentence') : 'It would find nothing here',(trial.matches.length ? matches(trial.matches,false) : '<p class="section-text">No stored sentence has these phrases. Try a shorter phrase, or a * at the end of a word.</p>') +
    (trial.turned_down.length ? '<h3 class="turned-down">Matched, but turned down</h3>' + matches(trial.turned_down,true) : ''),
    {text:'Checked ' + count(trial.sources,'stored page') + ' from ' + count(trial.accounts,'account')});
}

/** What an edit does with the sentences people marked, next to the saved version. */
export function markResult({ results, unchecked }) {
  const old = unchecked ? '<p class="section-text muted">' + count(unchecked,'mark') + ' from before SignalOps kept the sentence ' + (unchecked === 1 ? 'is' : 'are') + ' not checked.</p>' : '';
  if (!results.length) return panel('Against your marks','<p class="section-text">Nobody has marked a sentence this agent found. Mark its signals Right or Wrong on an account, and changes are checked against them here.</p>' + old);
  const right = results.filter(item => item.verdict === 'right');
  const wrong = results.filter(item => item.verdict === 'wrong');
  const score = key => [right.length && 'finds ' + right.filter(item => item[key]).length + ' of ' + right.length + ' marked right',
    wrong.length && 'leaves out ' + wrong.filter(item => !item[key]).length + ' of ' + wrong.length + ' marked wrong'].filter(Boolean).join(' and ');
  const list = (title, items, note) => items.length ? '<h3 class="turned-down">' + title + '</h3><ul class="matches">' + items.map(item => '<li data-testid="mark-problem"><p>“' + html(item.quote) + '”</p><p class="fine muted">' +
    html(item.account) + ' · ' + html(item.title) + ' · ' + html(note(item)) + '</p></li>').join('') + '</ul>' : '';
  const lost = right.filter(item => !item.finds);
  const kept = wrong.filter(item => item.finds);
  return panel('Against your marks','<p class="section-text" data-testid="mark-score"><strong>With these words it ' + score('finds') + '.</strong> The saved version ' + score('found_before') + '.</p>' +
    list('Marked right, but not found',lost,item => item.reason + (item.found_before ? ' The saved version finds it.' : '')) +
    list('Marked wrong, but still found',kept,item => item.found_before ? 'The saved version finds it too.' : 'The saved version leaves it out.') + old +
    '<p class="section-text muted">This checks only the phrases, on sentences your team has already judged. It does not show how the agent does on new pages.</p>');
}

const scoutsOf = state => (state.agents ?? []).filter(agent => agent.scout);

export const MOST_AGENTS = 5;

/** A campaign takes five agents, so the other boxes rest once five are ticked. */
export function limitAgents(group) {
  const boxes = [...group.querySelectorAll('[name="agents"]')];
  const full = boxes.filter(box => box.checked).length >= MOST_AGENTS;
  for (const box of boxes) box.disabled = full && !box.checked;
}

/** Tick boxes for a campaign's agents. */
export function agentChecks(state, chosen = []) {
  const full = scoutsOf(state).filter(agent => chosen.includes(agent.key)).length >= MOST_AGENTS;
  return '<div class="agent-checks">' + scoutsOf(state).map(agent => '<label class="check"><input type="checkbox" name="agents" value="' + html(agent.key) + '"' + (chosen.includes(agent.key) ? ' checked' : full ? ' disabled' : '') + '><span>' + html(agent.name) + (agent.scout.enabled ? '' : ' <span class="muted">(paused)</span>') + '<small>' + html(agent.job) + '</small></span></label>').join('') + '</div>';
}

export function agentsField(state) {
  return scoutsOf(state).length ? '<fieldset class="check-group"><legend>Your agents</legend><p class="fine muted">Up to 5. Each looks for one more thing on the pages this campaign stores.</p>' + agentChecks(state) + '</fieldset>' : '';
}

/** Which agents of the company's own work in a campaign, with the control that changes it. */
export function agentLine(state, campaign, fixed) {
  const made = scoutsOf(state);
  const names = made.filter(agent => campaign.agents?.includes(agent.key)).map(agent => agent.name + (agent.scout.enabled ? '' : ' (paused)'));
  const change = fixed || !made.length ? '' : button(names.length ? 'Change' : 'Choose agents',{action:'choose-agents',value:campaign.id,style:'text'});
  if (!names.length && !change) return '';
  return (names.length ? 'Your agents: ' + html(names.join(', ')) + '. ' : 'Only the built-in agents work here. ') + change;
}

export function chooseAgentsForm(state, campaign) {
  return agentChecks(state,campaign.agents ?? []) + '<p class="form-error" id="campaign-agents-error" role="alert"></p><div class="dialog-actions">' + button('Cancel',{action:'close-dialog'}) + button('Save agents',{type:'submit',style:'primary'}) + '</div>';
}

// ---- On an account: what a signal rests on, whether it is right, and where the agents looked ------------------

const foundBy = { rule:'A built-in rule matched this sentence', model:'A model quoted this sentence, and it stands word for word in the source', 'rule and model':'A built-in rule matched this sentence and a model agreed',
  'sample label':'Labelled in the sample data', agent:'Your agent found this sentence' };

export const groundNote = ground => ground ? foundBy[ground.found_by] ?? '' : '';

/** The mark people leave on a signal. `fixed`: the shared sample, which nobody may mark. */
export function verdictLine(account, signal, verdicts, fixed) {
  const last = verdicts.find(item => item.signal_id === signal.id);
  const back = last?.verdict === 'wrong' && signal.evidence_ids.some(id => !last.rejected.includes(id));  // It returned with a source nobody has judged.
  const mark = back ? '' : last?.verdict;
  const value = verdict => account.id + '~' + signal.id + '~' + verdict;
  const said = mark === 'wrong' ? 'Marked wrong. From the next run it is left out, until a source it has not cited turns up.' : mark === 'right' ? 'Marked right.' : back ? 'It was marked wrong before, and is back with a new source.' : '';
  if (fixed || isReadOnly()) return said ? '<p class="fine muted">' + said + '</p>' : '';
  return '<div class="verdict" data-testid="verdict">' + (mark ? '<span>' + said + '</span>' + button('Take the mark back',{action:'judge-signal',value:value(''),style:'text'})
    : '<span>' + (back ? said + ' ' : '') + 'Is this signal right?</span>' + button('Right',{action:'judge-signal',value:value('right'),small:true}) + button('Wrong',{action:'judge-signal',value:value('wrong'),small:true})) + '</div>';
}

/** Signals a person marked wrong that the last run left out. */
export function leftOut(account, verdicts, fixed) {
  const gone = verdicts.filter(item => item.verdict === 'wrong' && !account.signals.some(signal => signal.id === item.signal_id));
  if (!gone.length) return '';
  return '<div class="left-out"><p class="fine muted">' + count(gone.length,'signal') + ' left out because someone marked ' + (gone.length === 1 ? 'it' : 'them') + ' wrong.</p>' + (fixed || isReadOnly() ? '' : gone.map((item,index) =>
    button('Allow ' + (item.signal ? '“' + item.signal + '”' : gone.length === 1 ? 'it' : 'signal ' + (index + 1)) + ' again',{action:'judge-signal',value:account.id + '~' + item.signal_id + '~',style:'text'})).join(' ')) + '</div>';
}

export function nearMissPanel(account, sourceButton) {
  const items = account.near_misses ?? [];
  if (!items.length) return '';
  return panel('Turned down','<ul class="matches">' + items.map(item => {
    const record = account.evidence.find(source => source.id === item.evidence_id);
    return '<li data-testid="near-miss"><p>“' + html(item.quote) + '”</p><p class="fine muted"><strong>' + html(item.category) + '.</strong> ' + html(item.reason) + (record ? ' · ' + sourceButton(account,record) : '') + '</p></li>';
  }).join('') + '</ul>',{text:'These read like a signal, but do not state one'});
}

const outcomes = { read:['ok','Read'], nothing:['plain','Nothing found'], refused:['warn','Not allowed'], failed:['bad','Failed'] };
const places = { company:'Company page', news:'News', jobs:'Job board' };

function placeName(value) {
  try {
    const url = new URL(value);
    return url.hostname.replace(/^www\./,'') + (url.pathname === '/' ? '' : url.pathname);
  } catch {
    return value;
  }
}

export function visitsPanel(account) {
  const visits = account.visits ?? [];
  if (!visits.length) return '';
  return panel('Where the agents looked','<ul class="visits">' + visits.map(item => {
    const url = account.mode === 'demo' ? '' : safeLink(item.url);  // Simulated addresses lead nowhere.
    const [tone, word] = outcomes[item.outcome] ?? ['plain',item.outcome];
    return '<li data-testid="source-visit"><span class="status ' + tone + '">' + html(word) + '</span><div><p>' + html(places[item.kind] ?? item.kind) + ' · ' + (url ? '<a class="link plain break" href="' + html(url) + '" target="_blank" rel="noopener noreferrer">' + html(placeName(url)) + '</a>' : '<span class="break">' + html(placeName(item.url)) + '</span>') + '</p>' +
      (item.detail ? '<p class="fine muted">' + html(item.detail) + '</p>' : '') + '</div></li>';
  }).join('') + '</ul>',{text:visits.filter(item => item.outcome === 'read').length + ' of ' + count(visits.length,'place') + ' read, in the latest research'});
}
