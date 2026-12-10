// Template written in the Zabbix 7.0 export form, so that the import preview of an unchanged
// template shows no false change (tools/generate_templates.py; checked field by field by
// tools/validate_template.py with its own reader of the Zabbix schema). Sources, branch release/7.0
// of zabbix/zabbix, commit a988325fef4cbdcce4a4cc8f2a7eaa0bc6a91184:
// - CConfigurationExportBuilder.php, formatDiscoveryRules(): a trigger prototype on one item is
//   written under that item prototype;
// - same file, build() / buildArrayRow(): a field equal to its default is not written, an
//   XML_IGNORE_TAG field with export_default is written with that value;
// - C70XmlValidator.php: defaults (value_type UNSIGNED, lifetime_type DELETE_AFTER, macro value '')
//   and export_default delay '0' for TRAP and DEPENDENT items, prototypes and rules.
// Plain text search, no RegExp built from a string (CodeQL "Incomplete string escaping").
const fs = require('fs'), path = require('path'), crypto = require('crypto');
const check = (label, condition) => {
  console.log((condition ? 'PASS ' : 'FAIL ') + label);
  if (!condition) process.exitCode = 1;
};
const root = path.join(__dirname, '..');
const read = relative => fs.readFileSync(path.join(root, relative), 'utf8');

// --- Copy of the Zabbix schema: unmodified files, listed with their SHA-256 in SOURCE.md
const SCHEMA_FILES = {
  'C70XmlValidator.php': '897d19955e5e27c15a0561fdbfdd20f3ab20d1f554821160d7b1c62806cde7b7',
  'CXmlConstantValue.php': '83229a9e43b27bc9ab2ae2ef3965f367295a4d599a88bca9e04d0e30046d6f85',
  'CXmlConstantName.php': '67b5c97ba1ae51adb7a918bcef1b74f0c4783c22e1469df840f30ea2751139ae'
};
const source = read('tools/zabbix_schema/SOURCE.md');
check('SOURCE.md names the zabbix/zabbix commit', source.includes('a988325fef4cbdcce4a4cc8f2a7eaa0bc6a91184'));
for (const [name, sha256] of Object.entries(SCHEMA_FILES)) {
  const file = path.join(root, 'tools', 'zabbix_schema', name);
  const digest = fs.existsSync(file) ? crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex') : '';
  check(`tools/zabbix_schema/${name}: SHA-256 of the copied Zabbix file`, digest === sha256);
  check(`SOURCE.md lists ${name} with its SHA-256`, source.includes(name) && source.includes(sha256));
}

// --- Independent check: the validator has its own reader of the schema; no PHP is run
const generator = read('tools/generate_templates.py'), validator = read('tools/validate_template.py');
check('tools/validate_template.py does not import the generator',
  !validator.includes('import generate_templates') && !validator.includes('from generate_templates'));
check('neither tool runs a process (the PHP files are read as text)',
  !generator.includes('subprocess') && !validator.includes('subprocess') &&
  !generator.includes('os.system') && !validator.includes('os.system'));

// --- The template
const yaml = read('templates/zbx_intersight_templates_7.0.yaml');
const templateBlocks = yaml.split(/\n  - uuid: \w+\n    template: /).slice(1);
const blockOf = name => templateBlocks.find(block => block.startsWith(name + '\n')) || '';
const lines = yaml.split('\n');

// Trigger prototypes on one item: under their item prototype (8 spaces); the three alarm trigger
// prototypes (three items each) stay under the rule (6 spaces).
const countLines = (block, line) => block.split('\n').filter(text => text === line).length;
for (const name of ['Cisco Intersight Server by push', 'Cisco Intersight Chassis by push', 'Cisco Intersight FI by push']) {
  const block = blockOf(name);
  check(`${name}: PSU and port trigger prototypes under their item prototype (4 lists)`,
    countLines(block, '        trigger_prototypes:') === 4);
  check(`${name}: only the alarm rule keeps trigger prototypes under the rule`,
    countLines(block, '      trigger_prototypes:') === 1);
}
check('Cisco Intersight by API: only the alarm rule has trigger prototypes, under the rule',
  countLines(blockOf('Cisco Intersight by API'), '      trigger_prototypes:') === 1 &&
  countLines(blockOf('Cisco Intersight by API'), '        trigger_prototypes:') === 0);
for (const name of ['PSU {#PSU} above', 'port {#PORT} has errors', 'port {#PORT} bandwidth above', 'port {#PORT} link down']) {
  check(`trigger prototype "${name}" written under an item prototype in the three device templates`,
    lines.filter(line => line.startsWith("          name: 'Intersight: " + name)).length === 3);
}

// Defaults of the schema are not written.
for (const text of ['value_type: UNSIGNED', 'lifetime_type: DELETE_AFTER', "value: ''", 'status: ENABLED']) {
  check(`no "${text}" (default of the Zabbix 7.0 schema)`, !lines.some(line => line.trim() === text));
}

// delay '0' (export_default) right after the key of every TRAP and DEPENDENT item, prototype and rule.
let trapOrDependent = 0, withDelay = 0;
lines.forEach((line, index) => {
  const type = /^( +)type: (TRAP|DEPENDENT)$/.exec(line);
  if (!type || !(lines[index + 1] || '').startsWith(type[1] + 'key: ')) return;
  trapOrDependent++;
  if (lines[index + 2] === type[1] + "delay: '0'") withDelay++;
});
check(`delay '0' on every TRAP and DEPENDENT item, prototype and rule (${withDelay}/${trapOrDependent})`,
  trapOrDependent > 0 && withDelay === trapOrDependent);
