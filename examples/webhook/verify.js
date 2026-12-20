// Verify a SignalOps webhook signature. Works in Node.js 18+ and in an n8n Code node
// (n8n needs NODE_FUNCTION_ALLOW_BUILTIN=crypto to allow require('crypto')).
//
// rawBody: the request body exactly as received (string or Buffer). Do not re-encode parsed JSON.
// header:  the X-SignalOps-Signature header, "sha256=<hex>".
// secret:  the same value as SIGNALOPS_WEBHOOK_SECRET.
const crypto = require('crypto');

function verifySignalOps(rawBody, header, secret) {
  if (typeof header !== 'string' || !header.startsWith('sha256=') || !secret) return false;
  const expected = crypto.createHmac('sha256', secret).update(rawBody).digest('hex');
  const given = header.slice('sha256='.length);
  if (given.length !== expected.length) return false;
  return crypto.timingSafeEqual(Buffer.from(given, 'utf8'), Buffer.from(expected, 'utf8'));
}

module.exports = { verifySignalOps };

// Command-line check, used by the test suite: node verify.js <body-file> <header> <secret>
if (require.main === module) {
  const [file, header, secret] = process.argv.slice(2);
  const body = require('fs').readFileSync(file);
  process.stdout.write(verifySignalOps(body, header, secret) ? 'valid' : 'invalid');
}
