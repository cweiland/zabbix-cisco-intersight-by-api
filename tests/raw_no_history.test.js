// intersight.raw keeps no history ("Do not store", history 0) in the three device templates.
// Zabbix 7.0 manual, "History and trends": "If history is set to '0', the item will update only
// dependent items and inventory. No trigger functions will be evaluated because trigger
// evaluation is based on history data only." So the "no data pushed" trigger moved to the
// numeric dependent item intersight.raw.length (value.length of each pushed JSON), with the
// UUID it had on intersight.raw. Plain text search in the generated YAML, no RegExp.
const fs = require('fs'), path = require('path');
const check = (label, condition) => {
  console.log((condition ? 'PASS ' : 'FAIL ') + label);
  if (!condition) process.exitCode = 1;
};

const yaml = fs.readFileSync(path.join(__dirname, '..', 'templates', 'zbx_intersight_templates_7.0.yaml'), 'utf8');

// UUIDs of the trigger "Intersight: no data pushed for {$INTERSIGHT.NODATA}" when it was on
// intersight.raw, read from templates/zbx_intersight_templates_7.0.yaml on main (commit ec475a8).
const DEVICE_TEMPLATES = [
  { name: 'Cisco Intersight Server by push', nodataTriggerUuid: 'b2dfda9c420e4cce811118eddcee1565' },
  { name: 'Cisco Intersight Chassis by push', nodataTriggerUuid: '415d3288b33e4908bb127829d7eb17a1' },
  { name: 'Cisco Intersight FI by push', nodataTriggerUuid: 'febafb6a10c34442875ee2f38f6be5e7' },
];

// Text of one template: from its "template:" line to the next template ("  - uuid:" at column 2).
const templateBlock = templateName => {
  const start = yaml.indexOf('\n    template: ' + templateName + '\n');
  if (start < 0) return '';
  const end = yaml.indexOf('\n  - uuid: ', start + 1);
  return end < 0 ? yaml.slice(start) : yaml.slice(start, end);
};
// Items of a template (before its discovery rules), one text block per item.
const itemBlocks = templateText => {
  const itemsStart = templateText.indexOf('\n    items:\n');
  const itemsEnd = templateText.indexOf('\n    discovery_rules:\n');
  if (itemsStart < 0 || itemsEnd < 0) return [];
  return templateText.slice(itemsStart, itemsEnd).split('\n    - uuid: ').slice(1);
};
const itemByKey = (items, key) => items.find(item => item.includes('\n      key: ' + key + '\n')) || '';

for (const template of DEVICE_TEMPLATES) {
  const items = itemBlocks(templateBlock(template.name));
  const rawItem = itemByKey(items, 'intersight.raw');
  const lengthItem = itemByKey(items, 'intersight.raw.length');

  check(`${template.name}: intersight.raw is a TRAP Text item with history '0' and no trigger`,
    rawItem.includes('\n      type: TRAP\n') && rawItem.includes("\n      history: '0'\n") &&
    rawItem.includes('\n      value_type: TEXT\n') && !rawItem.includes('triggers:'));

  check(`${template.name}: intersight.raw.length is DEPENDENT on intersight.raw, UNSIGNED, JavaScript "return value.length;"`,
    // UNSIGNED is the default value_type (C70XmlValidator.php): not written, as in the export.
    lengthItem.includes('\n      type: DEPENDENT\n') && !lengthItem.includes('\n      value_type: ') &&
    lengthItem.includes('\n      master_item:\n        key: intersight.raw\n') &&
    lengthItem.includes('\n      - type: JAVASCRIPT\n        parameters:\n        - return value.length;\n') &&
    !lengthItem.includes('DISCARD_UNCHANGED') && !lengthItem.includes('\n      history:') &&
    !lengthItem.includes('\n      units:'));

  check(`${template.name}: nodata trigger on intersight.raw.length, same UUID as on intersight.raw (${template.nodataTriggerUuid})`,
    lengthItem.includes('\n      triggers:\n      - uuid: ' + template.nodataTriggerUuid + '\n' +
      '        expression: nodata(/' + template.name + '/intersight.raw.length,{$INTERSIGHT.NODATA})=1\n' +
      "        name: 'Intersight: no data pushed for {$INTERSIGHT.NODATA}'\n" +
      '        priority: WARNING\n'));
}

check('no trigger expression reads intersight.raw anywhere in the YAML',
  !yaml.includes('/intersight.raw,') && !yaml.includes('/intersight.raw)'));
