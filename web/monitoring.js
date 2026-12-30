import { badge, button, count, empty, html, pageHead, panel, shortDay, textButton, when } from './ui.js';
import { groundOf, quoteBlock } from './lines.js';

const intervalName = hours => ({1:'Hourly',24:'Daily',168:'Weekly'})[hours] ?? 'Every ' + hours + ' hours';

export const unreadCount = state => (state.alerts ?? []).filter(alert => !alert.read).length;

/** Sources that monitoring found and nobody has marked as read. */
export const freshEvidence = state => new Set((state.alerts ?? []).filter(alert => !alert.read).flatMap(alert => alert.evidence_ids.map(String)));

/** Whether this visitor may watch a campaign: public mode allows only their own offline demo campaigns. */
export function canWatch(campaign, state) {
  return !state.public?.enabled || (campaign.mode === 'demo' && !campaign.is_sample);
}

/** The schedule as a sentence, with the control that changes it. */
export function watchLine(campaign, state) {
  const watch = (state.watches ?? []).find(item => item.campaign_id === campaign.id);
  if (watch?.skipped_at) return '<strong class="warn">Last check skipped: this workspace has used its live runs for the month.</strong> Next try ' + shortDay(watch.next_at) + '. ' + textButton('Stop watching','unwatch-campaign',campaign.id);
  if (watch) return 'Checked ' + intervalName(watch.interval_hours).toLowerCase() + '. Next check ' + shortDay(watch.next_at) + '. ' + textButton('Stop watching','unwatch-campaign',campaign.id);
  return canWatch(campaign, state) ? 'Not checked on a schedule. ' + textButton('Watch','watch-campaign',campaign.id) : '';
}

/** One change: what was found and the words that show it. */
export function alertEntry(alert, state, { full = false } = {}) {
  const account = (state.details ?? []).find(item => item.id === alert.account_id);
  const records = account ? account.evidence.filter(item => alert.evidence_ids.map(String).includes(String(item.id))) : [];
  return '<article class="change" data-testid="alert"><header><h3><a href="#account/' + encodeURIComponent(alert.account_id) + '">' + html(alert.account_name) + '</a> · ' + html(alert.category) + '</h3>' +
    (full ? '<span class="cluster">' + (alert.read ? '' : badge('review','Unread')) + badge('running',alert.kind === 'new_signal' ? 'New signal' : 'New source') + '</span>' : '') + '</header>' +
    (records.length ? records.map(item => quoteBlock(account, item, { ground: groundOf(account, item, alert.category) })).join('') : '<p>' + html(alert.explanation) + '</p>') +
    (full ? '<p class="fine muted">Found ' + when(alert.created_at) + '</p>' : '') + '</article>';
}

export function monitoringPage(state) {
  const watches = state.watches ?? [];
  const alerts = state.alerts ?? [];
  const campaigns = new Map(state.campaigns.map(campaign => [campaign.id, campaign]));
  const unread = unreadCount(state);
  const watchRows = watches.length ? '<div class="table-wrap"><table aria-label="Watched campaigns"><thead><tr><th scope="col">Campaign</th><th scope="col">Schedule</th>' +
    '<th scope="col">Last check</th><th scope="col">Next check</th><th scope="col"><span class="sr-only">Actions</span></th></tr></thead><tbody>' +
    watches.map(watch => {
      const campaign = campaigns.get(watch.campaign_id);
      // Any run compares against the previous check, so the latest run of either kind counts.
      const latest = [watch.last_checked_at, ...state.runs.filter(run => run.campaign_id === watch.campaign_id).map(run => run.started_at)]
        .filter(Boolean).sort().at(-1);
      return '<tr><td><strong>' + html(campaign?.name ?? 'Removed campaign') + '</strong></td><td>' + intervalName(watch.interval_hours) + '</td>' +
        '<td>' + (latest ? when(latest) : 'Not yet') + (watch.skipped_at ? '<br><span class="warn">Skipped ' + when(watch.skipped_at) + ': monthly limit used</span>' : '') + '</td><td>' + when(watch.next_at) + '</td>' +
        '<td>' + textButton('Stop watching','unwatch-campaign',watch.campaign_id) + '</td></tr>';
    }).join('') + '</tbody></table></div><p class="fine muted">Each check runs the whole campaign again. Live campaigns spend search and model credits on every check.</p>'
    : empty('No watched campaigns', 'Open Campaigns and choose Watch to run one again daily or weekly.');
  const feed = alerts.length ? alerts.map(alert => alertEntry(alert, state, { full: true })).join('')
    : empty('No changes yet', 'The first check of each account sets a baseline. Later checks list new signals and sources here. Running any campaign again also compares it with its last check.');
  return pageHead('Monitoring', 'What changed at the accounts you watch.', unread ? button('Mark all read', { action: 'read-alerts' }) : '') +
    panel('Changes', feed, { text: unread ? count(unread, 'unread', 'unread') : alerts.length ? 'Newest first' : '' }) + panel('Watched campaigns', watchRows);
}
