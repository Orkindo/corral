// macOS hosts: moves an agent's login between the host and the box over
// stdin/stdout, which the launcher captures. Runs as `node`:
//   node import-login.cjs claude|codex read|write
const fs = require('fs');

const [provider, action] = process.argv.slice(2);
const dir = (process.env.CORRAL_HOME || '/home/node') + '/.' + provider;
const auth = dir + (provider === 'claude' ? '/.credentials.json' : '/auth.json');
// Remembers which host login the box started from, so the next entry can tell a
// token the box refreshed from one the host changed.
const marker = dir + '/.corral-host-auth.json';
const read = path => (fs.existsSync(path) ? JSON.parse(fs.readFileSync(path, 'utf8')) : null);

if (action === 'read') {
  const value = read(auth);
  const login = provider === 'claude' && value ? { claudeAiOauth: value.claudeAiOauth } : value;
  process.stdout.write(JSON.stringify({ auth: login, baseline: read(marker) }));
} else {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  fs.mkdirSync(dir, { recursive: true });
  // Keep the box's own MCP credentials; only the agent's login is imported.
  const value = provider === 'claude' ? { ...(read(auth) || {}), ...input.auth } : input.auth;
  for (const [path, data] of [[auth, value], [marker, input.baseline]]) {
    fs.writeFileSync(path, JSON.stringify(data, null, 2) + '\n', { mode: 0o600 });
    fs.chmodSync(path, 0o600);
  }
}
