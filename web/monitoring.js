import { badge, button, empty, html, icon, pageHead, panel, when } from './ui.js';

const intervalName = hours => hours === 24 ? 'Daily' : hours === 168 ? 'Weekly' : 'Every ' + hours + ' hours';

export const unreadCount = state => (state.alerts ?? []).filter(alert => !alert.read).length;

/** Whether this visitor may watch a campaign: public mode allows only their own offline demo campaigns. */
export function canWatch(campaign, state) {
  return !state.public?.enabled || (campaign.mode === 'demo' && !campaign.is_sample);
}

/** The watch badge and button shown on a campaign card. */
export function watchControls(campaign, state) {
  const watch = (state.watches ?? []).find(item => item.campaign_id === campaign.id);
  if (watch) return { badge: badge('review', intervalName(watch.interval_hours) + ' watch'),
    button: button('Stop watching', { action: 'unwatch-campaign', value: campaign.id, style: 'ghost' }) };
  if (!canWatch(campaign, state)) return { badge: '', button: '' };
  return { badge: '', button: button('Watch', { action: 'watch-campaign', value: campaign.id, icon: 'bell' }) };
}

function evidenceButtons(alert, state) {
  const account = (state.details ?? []).find(item => item.id === alert.account_id);
  return '<div class="evidence-links">' + alert.evidence_ids.map(id => {
    const title = account?.evidence.find(item => String(item.id) === String(id))?.title || 'View evidence';
    return '<button type="button" class="evidence-link" data-action="show-evidence" data-value="' + html(alert.account_id + '~' + id) + '">' +
      icon('source', 13) + html(title) + '</button>';
  }).join('') + '</div>';
}

export function alertRecord(alert, state) {
  const kind = alert.kind === 'new_signal' ? badge('high', 'New signal') : badge('info', 'New source');
  return '<article class="record alert-record' + (alert.read ? '' : ' unread') + '" data-testid="alert">' +
    '<div class="record-head"><h3>' + html(alert.category) + ' · <a href="#account/' + encodeURIComponent(alert.account_id) + '">' + html(alert.account_name) + '</a></h3>' +
    '<span class="cluster">' + (alert.read ? '' : badge('review', 'Unread')) + kind + '</span></div>' +
    '<p>' + html(alert.explanation) + '</p>' + evidenceButtons(alert, state) +
    '<p class="fine muted">Found ' + when(alert.created_at) + '</p></article>';
}

export function monitoringPage(state) {
  const watches = state.watches ?? [];
  const alerts = state.alerts ?? [];
  const campaigns = new Map(state.campaigns.map(campaign => [campaign.id, campaign]));
  const unread = unreadCount(state);
  const head = pageHead('Monitoring', 'Watched campaigns are rerun on a schedule. Anything new since the last check shows up here.',
    unread ? button('Mark all read', { action: 'read-alerts', icon: 'check' }) : '');
  const watchRows = watches.length ? '<div class="table-wrap"><table aria-label="Watched campaigns"><thead><tr><th scope="col">Campaign</th><th scope="col">Schedule</th>' +
    '<th scope="col">Last check</th><th scope="col">Next check</th><th scope="col"><span class="sr-only">Actions</span></th></tr></thead><tbody>' +
    watches.map(watch => {
      const campaign = campaigns.get(watch.campaign_id);
      // Any run compares against the previous check, so the latest run of either kind counts.
      const latest = [watch.last_checked_at, ...state.runs.filter(run => run.campaign_id === watch.campaign_id).map(run => run.started_at)]
        .filter(Boolean).sort().at(-1);
      return '<tr><td>' + html(campaign?.name ?? 'Removed campaign') + '</td><td>' + intervalName(watch.interval_hours) + '</td>' +
        '<td>' + (latest ? when(latest) : 'Not yet') + '</td><td>' + when(watch.next_at) + '</td>' +
        '<td class="row-actions">' + button('Stop watching', { action: 'unwatch-campaign', value: watch.campaign_id, style: 'ghost' }) + '</td></tr>';
    }).join('') + '</tbody></table></div>'
    : empty('No watched campaigns', 'Open Campaigns and choose Watch to rerun a campaign daily or weekly.', 'campaigns');
  const feed = alerts.length ? '<div class="panel-body card-list">' + alerts.map(alert => alertRecord(alert, state)).join('') + '</div>'
    : empty('No changes yet', 'The first check of each account sets a baseline. Later checks list new signals and new sources here. Rerunning any campaign also compares against its last check.', 'signals');
  return head + '<div class="stack">' +
    panel('Watched campaigns', watchRows, { glyph: 'clock', text: 'Each check reruns the whole campaign. Live campaigns spend search and model credits on every check.' }) +
    panel('Changes', feed, { glyph: 'bell', text: unread ? unread + ' unread' : 'Newest first' }) + '</div>';
}
