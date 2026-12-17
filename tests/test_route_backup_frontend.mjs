import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = path => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const routes = read("frontend/modules/js/routes.js");
const routeImport = read("frontend/modules/js/routeImport.js");
const styles = read("frontend/modules/css/routes.css");
const router = read("frontend/common/router.js");

assert.match(routes, /id="export-route-backup-btn"/);
assert.match(routes, /id="restore-route-backup-btn"/);
assert.match(routes, /downloadRouteBackup\(\)/);
assert.match(routes, /showRouteBackupRestoreModal/);
assert.match(routeImport, /BACKUP_EXPORT\s*:\s*"\/api\/routes\/backup\/export"/);
assert.match(routeImport, /BACKUP_PREVIEW\s*:\s*"\/api\/routes\/backup\/preview"/);
assert.match(routeImport, /BACKUP_RESTORE\s*:\s*"\/api\/routes\/backup\/restore"/);
assert.match(routeImport, /Route codes, stop codes, assignments, schedules, geofences, ordered stops, and map paths/);
assert.match(styles, /\.route-import-wrapper/);
assert.match(router, /routes\.js\?v=20261217routebackup1/);

console.log("Lossless route backup frontend checks passed.");
