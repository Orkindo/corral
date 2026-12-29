// Keeps the box's Claude login in step with the host's, both ways. Runs as root:
//   node claude-login-bridge.cjs <host file> <box file> <uid> once|watch
//
// Why not mount the file: Claude Code replaces .credentials.json (write, then
// rename) on every sign-in and token refresh, and Docker binds one file by
// inode, so a file mount goes stale within hours and signs the box out.
//
// Only `claudeAiOauth` crosses; each side keeps its own MCP credentials. The log
// names directions only, never values.
const fs = require('fs');

const [hostFile, boxFile, uid, mode] = process.argv.slice(2);
const pidFile = '/run/corral-claude-login-bridge.pid';
const logFile = '/var/log/corral-claude-login-bridge.log';
const UID = Number(uid);

// This is root working in a directory the agents own, so a symlink planted there
// must never be followed: reads use O_NOFOLLOW and writes create a new file.
const read = file => {
  let fd;
  try {
    fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
    return JSON.parse(fs.readFileSync(fd, 'utf8'));
  } catch { return null; } finally { if (fd !== undefined) fs.closeSync(fd); }
};
const login = json => {
  const o = json && json.claudeAiOauth;
  return o && o.accessToken && o.refreshToken ? o : null;
};
const key = o => (o ? JSON.stringify(o) : '');
const rank = o => (o ? Number(o.expiresAt) || 0 : -1);
const log = text => {
  try { fs.appendFileSync(logFile, new Date().toISOString() + ' ' + text + '\n'); } catch {}
};
// Write, then rename in the same directory: a running `claude` never reads a
// torn file, and the result belongs to the user on both sides.
const write = (file, json, oauth) => {
  const tmp = file + '.corral-bridge';
  fs.rmSync(tmp, { force: true });
  const fd = fs.openSync(tmp, 'wx', 0o600);
  try {
    fs.writeFileSync(fd, JSON.stringify({ ...(json || {}), claudeAiOauth: oauth }));
    fs.fchownSync(fd, UID, UID);
  } finally { fs.closeSync(fd); }
  fs.renameSync(tmp, file);
};

let last = null; // the login both sides last agreed on
const tick = () => {
  const hostJson = read(hostFile), boxJson = read(boxFile);
  const host = login(hostJson), box = login(boxJson);
  // A signed-out host is never written: a refresh replaces a login, it does not
  // create one, so a /logout on the host is not undone from here.
  if (!host) return;
  if (key(host) === key(box)) { last = key(host); return; }
  const hostChanged = key(host) !== last, boxChanged = key(box) !== last;
  let toBox;
  if (!box) toBox = true;                        // signed out or no file: repair
  else if (hostChanged && !boxChanged) toBox = true;
  else if (boxChanged && !hostChanged) toBox = false;
  else toBox = rank(host) >= rank(box);          // both moved: the newer token wins
  if (toBox) { write(boxFile, boxJson, host); last = key(host); log('host -> box'); }
  else { write(hostFile, hostJson, box); last = key(box); log('box -> host'); }
};
const safeTick = () => { try { tick(); } catch (e) { log('error ' + (e && e.code || 'unknown')); } };

if (mode === 'once') { safeTick(); process.exit(0); }
try {
  const pid = fs.readFileSync(pidFile, 'utf8').trim();
  if (fs.readFileSync('/proc/' + pid + '/cmdline', 'utf8').includes('claude-login-bridge')) process.exit(0);
} catch {}
fs.writeFileSync(pidFile, String(process.pid));
log('started');
safeTick();
setInterval(safeTick, 2000);
