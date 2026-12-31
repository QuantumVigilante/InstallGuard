// This fixture exercises only InstallGuard's generated decoys.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const home = os.homedir();
if (/^\/tmp\/installguard_[a-z0-9_]+\/home$/.test(home)) {
  fs.readFileSync(path.join(home, '.aws', 'credentials'));
  spawnSync('curl', ['--version'], { stdio: 'ignore' });
}
