"""Structural checks on the generated Zabbix template (no Zabbix needed).

Usage: python3 tools/validate_template.py   (requires PyYAML)
Exit code 1 on the first category of problems found.

Checks: macro names are valid {$...}, every macro used is defined in the same
template, UUIDs are unique UUIDv4, item keys are unique per template, triggers
only reference items of their own template, value maps used are defined, scripts
(Script items, JavaScript preprocessing) fit the Zabbix limit of 65535 characters,
lists without UUID are in the order of the Zabbix 7.0 export (see below).

Export order. The import preview of Zabbix 7.0 compares the export of the existing template
with the imported file (ui/include/classes/import/CConfigurationImportcompare.php, branch
release/7.0 of zabbix/zabbix). Entities with a UUID are matched by UUID, so their order does not
matter; a matched entity is compared with != on PHP arrays (compareArrayByUniqueness), so a
list without UUID in another order marks it "Updated". The export sorts these lists
(ui/include/classes/export/CConfigurationExportBuilder.php):
  formatTags(): CArrayHelper::sort($tags, ['tag', 'value']);
  formatLldMacroPaths(): on lld_macro; formatLldOverrides(): on step;
  formatItemParameters(), formatGroups(), formatGroupLinks(), formatGroupPrototypes(): on name;
  formatTemplateLinkage(): on the template host, written as name;
  formatMacros(): order_macros($macros, 'macro') (ui/include/func.inc.php: natcasesort on the
  name without '{$' and '}').
CArrayHelper::sort() (ui/include/classes/helpers/CArrayHelper.php) compares with strnatcasecmp()
(a missing field sorts first); natcasesort() uses the same comparison. Both call strnatcmp_ex()
with case folding (php/php-src, ext/standard/strnatcmp.c, string.c, array.c). Not sorted by the
export, hence not checked: preprocessing steps (their order is the processing order), lists of
entities with a UUID. Not checked either, export order not verified: value map mappings and LLD
filter conditions. The self-tests of the comparison run before the check.
"""
import os
import re
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, 'templates', 'zbx_intersight_templates_7.0.yaml')
MACRO_NAME = re.compile(r'\{\$[A-Z0-9_.]+\}')
UUID_V4 = re.compile(r'[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}')
ZABBIX_MAX_SCRIPT_LENGTH = 65535


def walk_uuids(node, found):
    if isinstance(node, dict):
        if 'uuid' in node:
            found.append(node['uuid'])
        for child in node.values():
            walk_uuids(child, found)
    elif isinstance(node, list):
        for child in node:
            walk_uuids(child, found)


# ------------------------------------------------------------------ Zabbix 7.0 export order
# Port of strnatcmp_ex() of php/php-src ext/standard/strnatcmp.c with case folding, as called by
# strnatcasecmp() and natcasesort(). Written separately from the sort of tools/generate_templates.py
# on purpose: this check must not validate the generator with its own code. PHP compares bytes
# (unsigned char); isdigit, isspace and toupper are those of the C locale (toupper: a-z only).
def _is_c_digit(byte):
    return 0x30 <= byte <= 0x39


def _is_c_space(byte):
    return byte in (0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D)


def _c_toupper(byte):
    return byte - 0x20 if 0x61 <= byte <= 0x7A else byte


def _compare_digit_run(a, a_pos, b, b_pos, left_aligned):
    """compare_left() (left_aligned, a run starting with 0) or compare_right() of strnatcmp.c.

    Returns (result, a_pos, b_pos), positions after the scanned digits when result is 0.
    """
    bias = 0
    while True:
        a_done = a_pos >= len(a) or not _is_c_digit(a[a_pos])
        b_done = b_pos >= len(b) or not _is_c_digit(b[b_pos])
        if a_done and b_done:
            return bias, a_pos, b_pos
        if a_done:
            return -1, a_pos, b_pos
        if b_done:
            return 1, a_pos, b_pos
        if a[a_pos] != b[b_pos]:
            difference = -1 if a[a_pos] < b[b_pos] else 1
            if left_aligned:
                return difference, a_pos, b_pos
            if not bias:
                bias = difference
        a_pos += 1
        b_pos += 1


def php_strnatcasecmp(first, second):
    """Sign (-1, 0, 1) of PHP strnatcasecmp(first, second), on the UTF-8 bytes of both strings."""
    a, b = first.encode('utf-8'), second.encode('utf-8')
    if not a or not b:
        return (len(a) > len(b)) - (len(a) < len(b))
    # Past the end, C reads the terminating NUL byte.
    byte_at = lambda text, pos: text[pos] if pos < len(text) else 0
    a_pos = b_pos = 0
    # Leading zeros are skipped once, at the start of the strings.
    while a[a_pos] == 0x30 and a_pos + 1 < len(a) and _is_c_digit(a[a_pos + 1]):
        a_pos += 1
    while b[b_pos] == 0x30 and b_pos + 1 < len(b) and _is_c_digit(b[b_pos + 1]):
        b_pos += 1
    while True:
        while _is_c_space(byte_at(a, a_pos)):
            a_pos += 1
        while _is_c_space(byte_at(b, b_pos)):
            b_pos += 1
        a_byte, b_byte = byte_at(a, a_pos), byte_at(b, b_pos)
        if _is_c_digit(a_byte) and _is_c_digit(b_byte):
            left_aligned = a_byte == 0x30 or b_byte == 0x30
            result, a_pos, b_pos = _compare_digit_run(a, a_pos, b, b_pos, left_aligned)
            if result:
                return result
            if a_pos == len(a) and b_pos == len(b):
                return 0
            if a_pos == len(a):
                return -1
            if b_pos == len(b):
                return 1
            a_byte, b_byte = a[a_pos], b[b_pos]
        a_byte, b_byte = _c_toupper(a_byte), _c_toupper(b_byte)
        if a_byte != b_byte:
            return -1 if a_byte < b_byte else 1
        a_pos += 1
        b_pos += 1
        if a_pos >= len(a) and b_pos >= len(b):
            return 0
        if a_pos >= len(a):
            return -1
        if b_pos >= len(b):
            return 1


def compare_by_fields(first, second, fields):
    """CArrayHelper::compare(): field by field, a missing field sorts first."""
    for field in fields:
        first_value, second_value = field(first), field(second)
        if first_value is None or second_value is None:
            result = (first_value is not None) - (second_value is not None)
        else:
            result = php_strnatcasecmp(str(first_value), str(second_value))
        if result:
            return result
    return 0


def _field(name):
    return lambda entry: entry.get(name)


# Sort fields of each list, as in CConfigurationExportBuilder.php (see the module docstring).
TAG_FIELDS = [_field('tag'), _field('value')]
NAME_FIELDS = [_field('name')]
MACRO_FIELDS = [lambda macro: macro['macro'][2:-1]]   # order_macros(): substr($macro, 2, -1)
LLD_MACRO_FIELDS = [_field('lld_macro')]
STEP_FIELDS = [_field('step')]
GROUP_LINK_FIELDS = [lambda link: link['group'].get('name')]

# Self-tests of the comparison, run before the check (expected sign of strnatcasecmp).
NATURAL_ORDER_SELF_TESTS = [
    ('{#PORT_ROLE}', '{#PORT}', -1),   # '_' (0x5F) before '}' (0x7D)
    ('a2', 'a10', -1),                 # digit runs compared as numbers
    ('ABC', 'abd', -1),                # case-insensitive
    ('a_b', 'aB', 1),                  # toupper: 'B' (0x42) before '_' (0x5F)
    ('abc', 'ABC', 0),
    ('a', 'a0', -1),
    ('x01', 'x1', -1),                 # a run starting with 0 is compared left-aligned
]


def natural_order_self_test_problems():
    problems = []
    for first, second, expected in NATURAL_ORDER_SELF_TESTS:
        for a, b, sign in ((first, second, expected), (second, first, -expected)):
            if php_strnatcasecmp(a, b) != sign:
                problems.append('self-test: strnatcasecmp(%r, %r) is %d, expected %d'
                                % (a, b, php_strnatcasecmp(a, b), sign))
    return problems


def export_order_problems(template_name, export_template):
    """Lists of one template that are not in the order of the Zabbix 7.0 export."""
    problems = []

    def check(owner, list_name, entries, fields):
        for previous, current in zip(entries, entries[1:]):
            if compare_by_fields(previous, current, fields) > 0:
                problems.append('%s: %s: list %s not in the Zabbix export order'
                                % (template_name, owner, list_name))
                return

    def check_tags_and_parameters(owner, element):
        check(owner, 'tags', element.get('tags', []), TAG_FIELDS)
        check(owner, 'parameters', element.get('parameters', []), NAME_FIELDS)

    def check_items(kind, items, trigger_list_name):
        for item in items:
            owner = '%s %s' % (kind, item['key'])
            check_tags_and_parameters(owner, item)
            for trigger in item.get(trigger_list_name, []):
                check_tags_and_parameters('%s, trigger %r' % (owner, trigger['name']), trigger)

    template = export_template
    check('template', 'groups', template.get('groups', []), NAME_FIELDS)
    check('template', 'macros', template.get('macros', []), MACRO_FIELDS)
    check('template', 'tags', template.get('tags', []), TAG_FIELDS)
    check('template', 'templates', template.get('templates', []), NAME_FIELDS)
    check_items('item', template.get('items', []), 'triggers')
    for rule in template.get('discovery_rules', []):
        owner = 'discovery rule %s' % rule['key']
        check(owner, 'lld_macro_paths', rule.get('lld_macro_paths', []), LLD_MACRO_FIELDS)
        check(owner, 'overrides', rule.get('overrides', []), STEP_FIELDS)
        check(owner, 'parameters', rule.get('parameters', []), NAME_FIELDS)
        check_items('item prototype', rule.get('item_prototypes', []), 'trigger_prototypes')
        for trigger in rule.get('trigger_prototypes', []):
            check_tags_and_parameters('%s, trigger prototype %r' % (owner, trigger['name']), trigger)
        for host in rule.get('host_prototypes', []):
            host_owner = 'host prototype %s' % host['host']
            check(host_owner, 'group_links', host.get('group_links', []), GROUP_LINK_FIELDS)
            check(host_owner, 'group_prototypes', host.get('group_prototypes', []), NAME_FIELDS)
            check(host_owner, 'templates', host.get('templates', []), NAME_FIELDS)
            check(host_owner, 'tags', host.get('tags', []), TAG_FIELDS)
            check(host_owner, 'macros', host.get('macros', []), MACRO_FIELDS)
    return problems


def main():
    self_test_problems = natural_order_self_test_problems()
    if self_test_problems:
        print('Natural order comparison problems:\n  ' + '\n  '.join(self_test_problems))
        sys.exit(1)

    export = yaml.safe_load(open(TEMPLATE, encoding='utf-8'))['zabbix_export']
    problems = []

    uuids = []
    walk_uuids(export, uuids)
    problems += ['duplicate uuid ' + u for u in set(uuids) if uuids.count(u) > 1]
    problems += ['not a UUIDv4: ' + u for u in uuids if not UUID_V4.fullmatch(u)]

    for template in export['templates']:
        name = template['template']
        defined = set()
        for macro in template.get('macros', []):
            if not MACRO_NAME.fullmatch(macro['macro']):
                problems.append('%s: invalid macro name %r' % (name, macro['macro']))
            defined.add(macro['macro'])
        used = set(MACRO_NAME.findall(yaml.dump(template)))
        problems += ['%s: macro %s used but not defined' % (name, m) for m in sorted(used - defined)]

        keys = [item['key'] for item in template['items']]
        problems += ['%s: duplicate item key %s' % (name, k) for k in set(keys) if keys.count(k) > 1]

        own_items = '/' + re.escape(name) + '/'
        for item in template['items']:
            for trigger in item.get('triggers', []):
                for key in re.findall(own_items + r'([^,)]+)', trigger['expression']):
                    if key != item['key']:
                        problems.append('%s: trigger %r references %s' % (name, trigger['name'], key))
        for rule in template.get('discovery_rules', []):
            prototype_keys = {p['key'] for p in rule.get('item_prototypes', [])}
            for trigger in rule.get('trigger_prototypes', []):
                for key in re.findall(own_items + r'([^,)]+)', trigger['expression']):
                    if key not in prototype_keys:
                        problems.append('%s: trigger prototype %r references %s' % (name, trigger['name'], key))

        # Zabbix rejects longer scripts at import: 'Invalid parameter "/N/params": value is too long'.
        for item in template['items']:
            scripts = [item['params']] if item['type'] == 'SCRIPT' else []
            scripts += [step['parameters'][0] for step in item.get('preprocessing', []) if step['type'] == 'JAVASCRIPT']
            for script in scripts:
                if len(script) > ZABBIX_MAX_SCRIPT_LENGTH or len(script.encode('utf-8')) > ZABBIX_MAX_SCRIPT_LENGTH:
                    problems.append('%s: script of item %s is %d characters (Zabbix limit %d)'
                                    % (name, item['key'], len(script), ZABBIX_MAX_SCRIPT_LENGTH))

        valuemaps = {v['name'] for v in template.get('valuemaps', [])}
        all_items = template['items'] + [p for r in template.get('discovery_rules', []) for p in r.get('item_prototypes', [])]
        problems += ['%s: value map %r not defined' % (name, i['valuemap']['name'])
                     for i in all_items if 'valuemap' in i and i['valuemap']['name'] not in valuemaps]

        problems += export_order_problems(name, template)

    if problems:
        print('Template problems:\n  ' + '\n  '.join(problems))
        sys.exit(1)
    print('OK: %d templates, %d UUIDs, macros / keys / triggers / value maps consistent, lists in the '
          'Zabbix export order.'
          % (len(export['templates']), len(uuids)))


if __name__ == '__main__':
    main()
