import { badge, button, html, isReadOnly, panel, when } from './ui.js';

const onDraft = (state, id) => (state.feedback ?? []).filter(item => item.draft_id === id);

/** Requests for a change that nobody has resolved. They hold approval. */
export const openRequests = (state, id) => onDraft(state, id).filter(item => item.change && !item.resolved_at);

export const changeAsked = state => draft => openRequests(state, draft.id).length > 0;

/** What people said about a draft, and a place to say more. Only where people sign in. */
export function feedbackPanel(state, draft) {
  if (!state.session?.user) return '';
  const entries = onDraft(state, draft.id);
  return panel('Feedback', (entries.length ? '<ul class="feedback">' + entries.map(item => {
    const open = item.change && !item.resolved_at;
    const status = !item.change ? '' : open ? badge('awaiting_review', 'Change requested') : badge('approved', 'Resolved');
    return '<li data-testid="feedback"><div><p>' + html(item.body) + '</p><small class="muted">' + html(item.author) + ' · ' + when(item.created_at) +
      (item.version === draft.version ? '' : ' · about version ' + item.version) + '</small></div><div class="cluster">' + status +
      (open && !isReadOnly() ? button('Resolve', { action: 'resolve-feedback', value: item.id, small: true }) : '') + '</div></li>';
  }).join('') + '</ul>' : '') +
    '<form id="feedback-form" class="panel-body stack" data-draft-id="' + html(draft.id) + '"><label class="field"><span>Your feedback</span>' +
    '<textarea name="body" rows="2" required maxlength="1000">' + html(state.feedbackText?.[draft.id] ?? '') + '</textarea></label>' +
    '<p class="form-error" id="feedback-error" role="alert"></p><div class="cluster">' +
    button('Ask for a change', { type: 'submit', name: 'kind', value: 'change', always: true }) + button('Just comment', { type: 'submit', name: 'kind', value: 'comment', always: true }) +
    '<span class="fine muted">' + (draft.status === 'approved' ? 'A request for a change withdraws the approval.' : 'A request for a change holds approval until your team resolves it.') + '</span></div></form>', { className: 'feedback-panel' });
}
