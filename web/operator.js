import { alert, badge, button, count, empty, html, pageHead, panel, safeLink, shortDay, when } from './ui.js';
import { domainsPanel } from './sso.js';
import { closingPanel, contractPanel, longDay } from './closing.js';
import { companyFacts } from './team.js';

const stages = { registered: 'Registered', product_added: 'Product added', researching: 'Researching' };
const status = company => company.closes_at ? badge('failed','Closes ' + shortDay(company.closes_at)) : company.status === 'suspended' ? badge('failed','Suspended') : badge('approved','Active');
const usage = company => company.runs_used + ' of ' + company.run_limit;

function site(company) {
  const href = safeLink(company.website);
  const shown = company.website.replace(/^https?:\/\//,'').replace(/\/$/,'');
  return href ? '<a class="link" href="' + html(href) + '" target="_blank" rel="noopener noreferrer">' + html(shown) + '</a>' : html(shown);
}

/** True when the person's address is at the website they gave. A quick check of who really registered. */
export function sameDomain(company) {
  const host = company.website.replace(/^https?:\/\//,'').replace(/\/.*$/,'').toLowerCase();
  const domain = company.registered_by.split('@')[1]?.toLowerCase() ?? '';
  return Boolean(domain) && (domain === host || domain.endsWith('.' + host) || host.endsWith('.' + domain));
}

const dollars = amount => '$' + amount.toLocaleString('en-US',{ minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** What research cost this month. An estimate, so it is never shown as a bill. */
function money(service) {
  const full = service.month_budget !== null && service.month_cost + 1 > service.month_budget;  // A run needs $1 of room.
  return '<p class="console-total" data-testid="service-cost">This month: about <strong>' + dollars(service.month_cost) + (service.month_budget === null ? '' : ' of ' + dollars(service.month_budget)) + '</strong> for search and AI. ' +
    (service.month_budget === null ? 'No limit is set.' : full ? 'New live runs wait until next month.' : 'New live runs stop near the limit.') + '</p>';
}

const measured = {
  page: ['Pages, when nothing is being researched','request','requests'], page_busy: ['Pages, while research is running','request','requests'], write_wait: ['Waiting to write to the database','write','writes'],
  queue_wait: ['Runs waiting for their turn','run','runs'], run: ['Runs, start to finish','run','runs'],
  error: ['Requests that failed on our side'], cut: ['Runs cut off by a restart'],
};
const span = ms => ms < 1000 ? ms + ' ms' : ms < 60000 ? ms / 1000 + ' s' : ms < 3600000 ? ms / 60000 + ' min' : ms / 3600000 + ' h';

/** The last seven days. The numbers decide when the architecture has to change: see the enterprise plan. */
function healthPanel(health) {
  if (!health) return '';
  return panel('How the service is doing','<div class="panel-body stack" data-testid="service-health"><dl class="facts-grid health">' + health.map(item => {
    const [title,one,many] = measured[item.name];
    const value = !one ? String(item.count) : !item.count ? 'Nothing measured' : (item.most_within_ms === null ? 'More than 5% took over an hour' : '95% within ' + span(item.most_within_ms)) + ', of ' + count(item.count,one,many);
    return '<dt>' + title + '</dt><dd>' + value + '</dd>';
  }).join('') + '</dl><p class="muted fine">The last 7 days, on the whole server.</p></div>');
}

export function companiesPage(state) {
  const { companies, service } = state;
  const today = service && '<p class="console-total" data-testid="service-use">Today: <strong>' + service.runs_today + ' of ' + service.daily_limit + '</strong> live runs on the whole server. ' +
    (service.daily_limit === 0 ? 'Live research is paused.' : service.runs_today >= service.daily_limit ? 'New ones wait until 00:00 UTC.' : 'Starts again at 00:00 UTC.') + '</p>';
  const head = pageHead('Companies','Everyone who registered for SignalOps. You see their account and use, never their work.') + (today ? today + money(service) : '');
  if (!companies.length) return head + empty('No company has registered yet','You get an email when the first one does.','<a class="button secondary" href="/register">See the registration page</a>') + '<div class="below">' + healthPanel(state.health) + '</div>';
  const runs = companies.reduce((total,item) => total + item.runs_used,0);
  return head + '<p class="console-total"><strong>' + count(companies.length,'company','companies') + '</strong> · ' + companies.filter(item => item.stage === 'researching').length + ' researching · ' + count(runs,'live run') + ' this month</p>' +
    '<table class="companies"><thead><tr><th scope="col">Company</th><th scope="col">Progress</th><th scope="col">People</th><th scope="col">Live runs</th><th scope="col">Last active</th><th scope="col">Status</th></tr></thead><tbody>' +
    companies.map(item => '<tr data-testid="company-row"><td><a href="#companies/' + encodeURIComponent(item.id) + '">' + html(item.name) + '</a><small>' + site(item) + '</small></td><td>' + stages[item.stage] + '</td>' +
      '<td data-label="People">' + item.people + '</td><td data-label="Live runs">' + usage(item) + '</td><td data-label="Last active">' + shortDay(item.active_at) + '</td><td>' + status(item) + (item.plan ? '<small>' + html(item.plan) + ', to ' + longDay(item.ends_on) + '</small>' : '') + '</td></tr>').join('') + '</tbody></table>' + '<div class="below">' + healthPanel(state.health) + '</div>';
}

const changes = { 'company.suspended': 'Suspended', 'company.reactivated': 'Reactivated', 'company.limit_changed': 'Changed the monthly limit',
  'company.domain_approved': 'Approved a domain', 'company.domain_proven': 'Proved a domain by DNS', 'company.domain_removed': 'Removed a domain', 'company.sso_optional': 'Stopped requiring single sign-on',
  'company.contract_changed': 'Saved the contract', 'company.closing_scheduled': 'Scheduled closing', 'company.closing_cancelled': 'Kept the company' };

export function companyDetailPage(state) {
  const company = state.companyDetail;
  if (!company) return empty('Company not found','It may have closed its account.','<a class="button secondary" href="#companies">All companies</a>');
  const suspended = company.status === 'suspended';
  const facts = [['Status',status(company)],['Website',site(company)],['Registered',when(company.created_at)],
    ['Registered by',company.registered_by ? html(company.registered_by) : 'Someone who has since left'],
    ['Progress',stages[company.stage]],['Last active',when(company.active_at)],['Workspaces',company.workspaces],['Campaigns',company.campaigns],['Accounts researched',company.accounts]];
  return pageHead(company.name,'',suspended ? button('Reactivate company',{action:'reactivate-company',value:company.id,style:'primary'}) : button('Suspend company',{action:'suspend-company',value:company.id,style:'danger'})) +
    (company.registered_by && !sameDomain(company) ? alert('The person who registered uses an email address at another domain. Check who they are before you raise the limit.','warning') : '') +
    '<div class="split even"><div>' + panel('Account','<div class="panel-body"><dl class="facts-grid">' + facts.map(([name,value]) => '<dt>' + name + '</dt><dd>' + value + '</dd>').join('') + '</dl></div>') +
    panel('Company details','<div class="panel-body">' + (company.details ? companyFacts({ ...company.details, terms_version: company.terms_version, terms_accepted_at: company.terms_accepted_at }) : '<p class="muted fine">This company registered before these were asked for. An owner can add them in Settings.</p>') + '</div>') +
    panel('Live runs','<form id="company-limit-form" class="panel-body stack" data-company="' + html(company.id) + '"><p><strong>' + usage(company) + '</strong> used this month, in all its workspaces. They cost about ' + dollars(company.month_cost) + '.</p><div class="inline-form"><label class="field"><span>Live runs a month</span>' +
      '<input name="run_limit" type="number" min="0" max="100000" step="1" inputmode="numeric" required value="' + company.run_limit + '"></label>' + button('Save limit',{type:'submit'}) + '</div><p class="form-error" id="company-limit-error" role="alert"></p></form>') + domainsPanel(company) +
    contractPanel(company) + '</div><div>' + panel('People','<ul class="people">' + company.members.map(item => '<li><div><strong>' + html(item.name || item.email) + '</strong><small class="muted">' + (item.name ? html(item.email) + ' · ' : '') +
      (item.seen_at ? 'Last seen ' + shortDay(item.seen_at) : 'Signed out') + '</small></div>' + badge('plain',item.role.replace(/^./,letter => letter.toUpperCase())) + '</li>').join('') + '</ul>') +
    panel('History',company.history.length ? '<ul class="people">' + company.history.map(item => '<li><div><strong>' + (changes[item.action] ?? html(item.action)) + '</strong><small class="muted">' + (['company.limit_changed','company.contract_changed','company.closing_scheduled'].includes(item.action) || item.action.startsWith('company.domain_') ? html(item.summary) + ' · ' : '') + html(item.actor) + ' · ' + when(item.at) + '</small></div></li>').join('') + '</ul>'
      : '<p class="panel-body muted fine">None yet. The company sees your changes in its audit log, as SignalOps.</p>') + closingPanel(company) + '</div></div>';
}
