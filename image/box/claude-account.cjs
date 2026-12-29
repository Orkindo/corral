// Replaces `oauthAccount` in the box's .claude.json with the one on stdin.
//
// The account a token belongs to (email, organization) is cached apart from the
// token. Without this, a /login with another account on the host leaves the box
// on the new token while it still reports the old account's organization.
const fs = require('fs');

const file = (process.env.CLAUDE_CONFIG_DIR || process.env.HOME) + '/.claude.json';
const account = JSON.parse(fs.readFileSync(0, 'utf8'));
let box = {};
if (fs.existsSync(file)) {
  try { box = JSON.parse(fs.readFileSync(file, 'utf8')); } catch { process.exit(0); }
}
if (JSON.stringify(box.oauthAccount) === JSON.stringify(account)) process.exit(0);
const before = box.oauthAccount && box.oauthAccount.emailAddress;
box.oauthAccount = account;
// Write, then rename: a running `claude` never reads a torn file.
const mode = fs.existsSync(file) ? fs.statSync(file).mode & 0o777 : 0o600;
const tmp = file + '.account-sync';
fs.writeFileSync(tmp, JSON.stringify(box, null, 2) + '\n', { mode });
fs.renameSync(tmp, file);
console.log(`Claude account in the box: ${before || '(none)'} -> ${account.emailAddress}`);
