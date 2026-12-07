// Visible names and appliance tag of the discovered hosts (host prototypes of the three host
// discovery rules: servers, chassis, FI).
// Zabbix 7.0 "Configuring a host", "Visible name": "Enter a unique visible name for the host."
// A server and a chassis of the same name used to get the same visible name, and the second
// host could not be created. The visible name is now "<class>-<name> [<serial, or Moid>]",
// always with the suffix. The appliance (api_host) goes to the tag intersight.appliance through
// the LLD macro {#APPLIANCE}, set in the LLD lists only: the value pushed to intersight.raw
// (size monitored) must not grow.
// Fixture devices only (fictitious Moids, names, serial numbers and domains).
const crypto = require('crypto'), fs = require('fs'), path = require('path');
const ecKey = crypto.generateKeyPairSync('ec', { namedCurve: 'prime256v1' });
global.sha256 = text => crypto.createHash('sha256').update(text, 'utf8').digest('hex');
global.sign = () => { throw 'unused'; };
const toJson = JSON.stringify;
const check = (label, condition) => {
  console.log((condition ? 'PASS ' : 'FAIL ') + label);
  if (!condition) process.exitCode = 1;
};

let verified = [];     // one entry per Intersight request: signature valid or not
let pushedValues = [];
global.HttpRequest = function () { this.headers = []; };
HttpRequest.prototype.clearHeader = function () { this.headers = []; };
HttpRequest.prototype.addHeader = function (header) { this.headers.push(header); };
HttpRequest.prototype.getStatus = function () { return 200; };
// Checks the hs2019 signature of one request against the test key (as in tests/power_state.test.js),
// with the host of the request URL, since this test uses two api_host values.
HttpRequest.prototype.verifySignature = function (method, url) {
  const byName = {};
  this.headers.forEach(header => {
    const separator = header.indexOf(': ');
    byName[header.slice(0, separator).toLowerCase()] = header.slice(separator + 2);
  });
  const parsedUrl = new URL(url);
  const signingString = `(request-target): ${method} ${url.slice(('https://' + parsedUrl.host).length)}\n` +
    `host: ${byName.host}\ndate: ${byName.date}\ndigest: ${byName.digest}`;
  const signature = /signature="([^"]+)"/.exec(byName.authorization || '');
  verified.push(byName.host === parsedUrl.host && !!signature &&
    crypto.verify('sha256', Buffer.from(signingString), ecKey.publicKey, Buffer.from(signature[1], 'base64')));
};
HttpRequest.prototype.get = function (url) {
  this.verifySignature('get', url);
  // "shared-01" is both a server (blade of chassis c-shared) and a chassis.
  if (url.includes('PhysicalSummaries')) return toJson({ Results: [
    { Moid: 's-shared', Name: 'shared-01', Model: 'UCSX-210C-M7', Serial: 'FIXSRV0001',
      SourceObjectType: 'compute.Blade', EquipmentChassis: { Moid: 'c-shared' } },
    { Moid: 's-alone', Name: 'alone-01', Model: 'UCSC-C240-M7', Serial: 'FIXSRV0002', SourceObjectType: 'compute.RackUnit' },
    { Moid: 's-noserial', Name: 'noserial-01', Model: 'UCSC-C240-M7', SourceObjectType: 'compute.RackUnit' }]});
  if (url.includes('Chasses')) return toJson({ Results: [
    { Moid: 'c-shared', Name: 'shared-01', Model: 'UCSX-9508', Serial: 'FIXCHA0001' }]});
  if (url.includes('ElementSummaries')) return toJson({ Results: [
    { Moid: 'f-a', Name: 'fi-a', Model: 'UCS-FI-6454', Serial: 'FIXFI00001' }]});
  return toJson({ Results: [] });
};
HttpRequest.prototype.post = function (url, body) {
  if (url.includes('api_jsonrpc')) {
    pushedValues = JSON.parse(body).params;
    return toJson({ result: { data: pushedValues.map(() => ({ itemid: '1' })) } });
  }
  this.verifySignature('post', url);
  return '[]';
};

const code = fs.readFileSync(process.env.COLLECTOR_CODE_FILE || path.join(__dirname, '..', 'src', 'collector.js'), 'utf8');
// Runs the collector once; api_host is left out when undefined (default of the script).
const runCollector = apiHost => {
  verified = []; pushedValues = [];
  const parameters = { key_id: 'K', private_key: ecKey.privateKey.export({ type: 'sec1', format: 'pem' }),
    zbx_url: 'https://zabbix.example.com/api_jsonrpc.php', zbx_token: 'fixture-token' };
  if (apiHost !== undefined) parameters.api_host = apiHost;
  const output = JSON.parse(new Function('value', code)(toJson(parameters)));
  const pushedByMoid = {};
  pushedValues.forEach(entry => { pushedByMoid[entry.host.slice('intersight-'.length)] = JSON.parse(entry.value); });
  return { output, pushedByMoid, verified: verified.slice() };
};
const listed = output => [].concat(output.servers || [], output.chassis || [], output.fis || []);
const byMoid = (devices, moid) => devices.find(device => device.moid === moid) || {};
// True when any string value, at any depth (objects and arrays), is exactly equal to expected.
// Exact comparison on the parsed JSON instead of a substring search on the raw text: CodeQL
// js/incomplete-url-substring-sanitization flags substring tests on a host name.
const containsStringEqualTo = (node, expected) =>
  node === expected ||
  (node !== null && typeof node === 'object' &&
    Object.values(node).some(child => containsStringEqualTo(child, expected)));

// --- Run 1: api_host set
const run = runCollector('appliance1.example.com');
const allListed = listed(run.output);
check(`every Intersight request signature verifies (${run.verified.length} requests)`,
  run.verified.length > 0 && run.verified.every(Boolean));
check('5 devices listed and pushed, no error',
  allListed.length === 5 && Object.keys(run.pushedByMoid).length === 5 && run.output.api.errors.length === 0);

check('server and chassis of the same name: "server-shared-01 [FIXSRV0001]"',
  byMoid(run.output.servers, 's-shared').display === 'server-shared-01 [FIXSRV0001]');
check('server and chassis of the same name: "chassis-shared-01 [FIXCHA0001]"',
  byMoid(run.output.chassis, 'c-shared').display === 'chassis-shared-01 [FIXCHA0001]');
check('device with a unique name: suffix still present ("server-alone-01 [FIXSRV0002]")',
  byMoid(run.output.servers, 's-alone').display === 'server-alone-01 [FIXSRV0002]');
check('FI: "fi-fi-a [FIXFI00001]"', byMoid(run.output.fis, 'f-a').display === 'fi-fi-a [FIXFI00001]');
check('device without serial number: suffix with the Moid ("server-noserial-01 [s-noserial]")',
  byMoid(run.output.servers, 's-noserial').display === 'server-noserial-01 [s-noserial]');
check('all visible names are distinct', new Set(allListed.map(device => device.display)).size === allListed.length);
check('name unchanged (telemetry name fallback reads name, not display)',
  byMoid(run.output.chassis, 'c-shared').name === 'shared-01' && byMoid(run.output.servers, 's-shared').name === 'shared-01');
check('pushed JSON carries the same display as the LLD row',
  allListed.every(device => (run.pushedByMoid[device.moid] || {}).display === device.display));
const blades = byMoid(run.output.chassis, 'c-shared').blades || [];
check('blades of the chassis (7.4 nested mode) carry the blade visible name',
  blades.length === 1 && blades[0].moid === 's-shared' && blades[0].display === 'server-shared-01 [FIXSRV0001]');

check('appliance = api_host "appliance1.example.com" in every LLD row',
  allListed.every(device => device.appliance === 'appliance1.example.com'));
check('appliance is not in the pushed values (intersight.raw does not grow)',
  Object.keys(run.pushedByMoid).every(moid => !('appliance' in run.pushedByMoid[moid])) &&
  pushedValues.every(entry => !containsStringEqualTo(JSON.parse(entry.value), 'appliance1.example.com')));

// --- Run 2: api_host absent -> default of the script (CONFIG.apiHost)
const defaultRun = runCollector(undefined);
check(`api_host absent: every Intersight request signature verifies (${defaultRun.verified.length} requests)`,
  defaultRun.verified.length > 0 && defaultRun.verified.every(Boolean));
check('api_host absent: appliance = default "intersight.com" in every LLD row',
  listed(defaultRun.output).length === 5 && listed(defaultRun.output).every(device => device.appliance === 'intersight.com'));

// --- Template: macro path and tag in the three host discovery rules
const yaml = fs.readFileSync(path.join(__dirname, '..', 'templates', 'zbx_intersight_templates_7.0.yaml'), 'utf8');
const ruleBlock = key => {
  const start = yaml.indexOf('\n      key: ' + key + '\n');
  if (start < 0) return '';
  const end = yaml.indexOf('\n    - uuid: ', start);
  return end < 0 ? yaml.slice(start) : yaml.slice(start, end);
};
for (const key of ['intersight.servers.discovery', 'intersight.chassis.discovery', 'intersight.fi.discovery']) {
  const block = ruleBlock(key);
  check(`${key}: LLD macro {#APPLIANCE} <- $.appliance`,
    block.includes("\n      - lld_macro: '{#APPLIANCE}'\n        path: $.appliance\n"));
  check(`${key}: host prototype tag intersight.appliance = {#APPLIANCE}`,
    block.includes("\n        - tag: intersight.appliance\n          value: '{#APPLIANCE}'"));
  check(`${key}: visible name still {#NAME} <- $.display`,
    block.includes("\n      - lld_macro: '{#NAME}'\n        path: $.display\n") &&
    block.includes("\n        name: '{#NAME}'\n"));
}
