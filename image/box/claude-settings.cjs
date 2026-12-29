// The box's Claude Code defaults, merged into its user settings.
//
// - permissions.defaultMode "auto": it must be user scope, Claude Code ignores
//   it in a project's .claude/settings.json.
// - The Artifact tools are denied, so an agent in the box does not publish
//   workspace content.
//
// A corrupt file aborts the merge instead of losing what is in it.
const fs = require('fs');
const path = require('path');

const DENY = ['Artifact', 'ArtifactComments', 'ArtifactData', 'ArtifactCheck'];
const dir = process.env.CLAUDE_CONFIG_DIR || path.join(process.env.HOME, '.claude');
const file = path.join(dir, 'settings.json');

fs.mkdirSync(dir, { recursive: true });
const settings = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : {};
settings.permissions = settings.permissions || {};
settings.permissions.defaultMode = 'auto';
settings.permissions.deny = [...new Set([...(settings.permissions.deny || []), ...DENY])];
fs.writeFileSync(file, JSON.stringify(settings, null, 2) + '\n');
console.log('Claude Code defaults: auto mode, no artifacts');
