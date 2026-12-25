import { alert, button, html, isReadOnly, pageHead, panel } from './ui.js';
import { signalChecks } from './company.js';
import { currentWorkspace } from './workspaces.js';

/** The company this workspace belongs to, on a server where companies register. */
export const companyOf = state => currentWorkspace(state)?.company ?? null;
const ownProfiles = state => state.settings.sellers ?? [];

/** Where setup stands follows from what exists, so leaving half way loses nothing. */
export const setupStep = state => !companyOf(state) || isReadOnly() ? '' : !ownProfiles(state).length ? 'product' : !state.campaigns.length ? 'targets' : '';

const steps = [['product', 'Your product'], ['targets', 'Who to research'], ['run', 'Agents start']];

function progress(current) {
  const at = steps.findIndex(([key]) => key === current);
  return '<ol class="setup-steps" aria-label="Setup">' + steps.map(([, title], index) =>
    '<li class="' + (index < at ? 'done' : index === at ? 'now' : '') + '"' + (index === at ? ' aria-current="step"' : '') + '><span>' + (index < at ? 'Done' : 'Step ' + (index + 1)) + '</span>' + title + '</li>').join('') + '</ol>';
}

const field = (title, name, value, max, hint = '', area = false) => {
  const id = 'product-' + name;
  const common = ' id="' + id + '" name="' + name + '" required maxlength="' + max + '"' + (hint ? ' aria-describedby="' + id + '-hint"' : '');
  return '<div class="field"><label for="' + id + '">' + title + '</label>' +
    (area ? '<textarea rows="2"' + common + '>' + html(value) + '</textarea>' : '<input value="' + html(value) + '"' + common + '>') +
    (hint ? '<p class="fine muted" id="' + id + '-hint">' + html(hint) + '</p>' : '') + '</div>';
};

/** Describe one product by hand. Setup and Your company share it. */
export function productForm(state, submit) {
  const company = companyOf(state);
  return '<form id="product-form" class="stack">' +
    '<div class="form-grid">' + field('Company name','company',company?.name ?? '',80) + field('Product name','product','',80) + '</div>' +
    field('Product page','url',company?.website ?? '',500,'Shown beside your claims, so people can check them.') +
    field('What it does','description','',400,'',true) +
    field('The problem it solves','problem','',300,'One full sentence. Drafts use it as written, for example: Teams lose track of who can call which API.',true) +
    field('How it helps','value','',300,'',true) +
    field('Who usually buys it','buyer','',80,'A job title, for example Head of Platform.') +
    '<fieldset class="check-group"><legend>Signs that a company may need it</legend><p class="fine muted">The agents look for these on public pages. Choose the few that matter most.</p>' + signalChecks('categories') + '</fieldset>' +
    '<p class="form-error" id="product-error" role="alert"></p><div>' + button(submit,{type:'submit',style:'primary'}) + '</div></form>';
}

export function readProduct(form) {
  const fields = new FormData(form);
  return { ...Object.fromEntries(['company','product','url','description','problem','value','buyer'].map(key => [key,String(fields.get(key) ?? '')])), categories:fields.getAll('categories').map(String) };
}

function productStep(state) {
  return pageHead('Tell the agents what you sell','Drafts use your words and mark them as your claims. You can edit everything later.') + progress('product') +
    (state.settings.model_configured ? panel('Draft it from your website','<form id="company-form" class="panel-body stack"><div class="inline-form"><label class="field"><span>Website</span><input name="website" required minlength="3" maxlength="200" value="' + html(companyOf(state).website) + '"></label>' +
      button('Draft it',{type:'submit'}) + '</div><p class="fine muted">Reads your home page and up to three product pages. It uses one live run.</p><p class="form-error" id="company-error" role="alert"></p></form>') + '<h2 class="setup-or">Or describe it yourself</h2>' : '') +
    productForm(state,'Save and continue');
}

function targetsStep(state) {
  const profile = ownProfiles(state)[0];
  const search = state.settings.search_configured;
  const company = companyOf(state);
  const left = Math.max(0,company.run_limit - company.runs_used);
  return pageHead('Who should the agents research?','They read each company’s public pages, look for your signals and draft outreach for you to review.') + progress('targets') +
    (left ? '' : alert('Your company has no live runs left this month. Contact SignalOps to add more.','warning')) +
    '<form id="targets-form" class="stack" data-profile="' + html(profile.id) + '" data-name="' + html(profile.products[0]?.name ?? profile.name) + '"><div class="field"><label for="campaign-companies">Companies to research</label>' +
    '<textarea id="campaign-companies" name="companies" rows="6" maxlength="4000" placeholder="One company website per line"' + (search ? '' : ' required') + ' aria-describedby="targets-hint"></textarea>' +
    '<div class="field-foot"><p id="targets-hint">Up to 12. Page links work best, such as a newsroom, a careers page or an engineering blog.</p>' +
    '<label class="button secondary small file-button">Import a CSV<input type="file" id="campaign-csv" accept=".csv,text/csv,text/plain" aria-label="Import a CSV"></label></div>' +
    '<p class="fine muted" id="campaign-csv-status" role="status"></p></div>' +
    (search ? '<div class="form-grid"><label class="field"><span>Industry</span><input name="industry" maxlength="80" placeholder="Any industry"></label><label class="field"><span>Geography</span><input name="geography" maxlength="80" placeholder="Any geography"></label></div><p class="fine muted">Leave the list empty to have the agents find companies that match.</p>' : '') +
    '<label class="confirm"><input type="checkbox" name="weekly" checked> Check them again every week and show me what changed</label>' +
    '<p class="form-error" id="targets-error" role="alert"></p><div class="cluster">' + button('Start research',{type:'submit',style:'primary'}) +
    '<span class="fine muted">Uses 1 of your ' + left + ' live runs left this month. Nothing is sent to these companies.</span></div></form>';
}

export const setupPage = state => '<div class="narrow setup">' + (setupStep(state) === 'product' ? productStep(state) : targetsStep(state)) + '</div>';
