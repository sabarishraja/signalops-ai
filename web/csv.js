// Read a company list exported from a CRM or a spreadsheet. Runs in the browser; nothing is uploaded.

/** RFC 4180 rows: quoted fields may hold commas, quotes ("") and line breaks. */
export function parseCsv(text) {
  const rows = [];
  let row = [], field = '', quoted = false;
  const source = String(text ?? '').replace(/^\uFEFF/, '');
  for (let index = 0; index < source.length; index++) {
    const char = source[index];
    if (quoted) {
      if (char === '"' && source[index + 1] === '"') { field += '"'; index++; }
      else if (char === '"') quoted = false;
      else field += char;
    } else if (char === '"' && field === '') quoted = true;
    else if (char === ',' || char === ';' || char === '\t') { row.push(field); field = ''; }
    else if (char === '\n' || char === '\r') {
      if (char === '\r' && source[index + 1] === '\n') index++;
      row.push(field); rows.push(row); row = []; field = '';
    } else field += char;
  }
  if (field !== '' || row.length) { row.push(field); rows.push(row); }
  return rows.map(cells => cells.map(cell => cell.trim())).filter(cells => cells.some(Boolean));
}

const DOMAIN_HEADER = /^(company )?(domain|domain name|website|web site|url|site|homepage)$|^company domain name$/i;
const NAME_HEADER = /^(company|company name|account|account name|organization|organisation|name)$/i;

function hostname(value) {
  const text = value.trim();
  if (!/[.]/.test(text) || /\s/.test(text)) return text;
  try {
    return new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : 'https://' + text).hostname.replace(/^www\./, '');
  } catch {
    return text;
  }
}

/** Companies from the best column: a domain or website column, else a company-name column, else the first. */
export function companiesFromCsv(text, limit = 20) {
  const rows = parseCsv(text);
  if (!rows.length) return { values: [], total: 0, column: null };
  const header = rows[0];
  let column = header.findIndex(cell => DOMAIN_HEADER.test(cell));
  if (column < 0) column = header.findIndex(cell => NAME_HEADER.test(cell));
  const hasHeader = column >= 0;
  if (!hasHeader) column = 0;
  const values = [...new Set(rows.slice(hasHeader ? 1 : 0).map(cells => hostname(cells[column] ?? '')).filter(Boolean))];
  return { values: values.slice(0, limit), total: values.length, column: hasHeader ? header[column] : null };
}
