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
import hashlib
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


# ------------------------------------------------------------------ Zabbix 7.0 export form
# Reader of the Zabbix 7.0 schema written separately from the one of tools/generate_templates.py
# on purpose (this check must not validate the generator with its own code). The PHP files of
# tools/zabbix_schema/ are read as text, never run. Values of CXmlConstantValue are PHP constants
# defined elsewhere in Zabbix: they are kept as ('value', NAME) and compared by name; the template
# holds the names of CXmlConstantName given by the "in" maps of the schema. Unknown constructs
# (closures, callbacks, other classes) are kept as ('unknown', text) and reported as a problem
# only when a field of the template needs them.
SCHEMA_DIR = os.path.join(ROOT, 'tools', 'zabbix_schema')
SCHEMA_FILES_SHA256 = {
    'C70XmlValidator.php': '897d19955e5e27c15a0561fdbfdd20f3ab20d1f554821160d7b1c62806cde7b7',
    'CXmlConstantValue.php': '83229a9e43b27bc9ab2ae2ef3965f367295a4d599a88bca9e04d0e30046d6f85',
    'CXmlConstantName.php': '67b5c97ba1ae51adb7a918bcef1b74f0c4783c22e1469df840f30ea2751139ae',
}
# Groups: string, number, word ($this included), other symbol. Words before \W, so that "$this"
# stays one token.
PHP_TOKENS = re.compile(r"\s+|//[^\n]*|/\*.*?\*/|('(?:\\.|[^\\'])*')|(\d+)|(\$?[A-Za-z_]\w*)|(=>|::|->|!=|==|\W)",
                        re.S)


def schema_file_problems(file_contents):
    """SHA-256 of the copied Zabbix files (file name -> bytes) against tools/zabbix_schema/SOURCE.md."""
    problems = []
    for name, expected in sorted(SCHEMA_FILES_SHA256.items()):
        if name not in file_contents:
            problems.append('tools/zabbix_schema/%s: missing' % name)
        elif hashlib.sha256(file_contents[name]).hexdigest() != expected:
            problems.append('tools/zabbix_schema/%s: SHA-256 differs from the copied Zabbix file' % name)
    return problems


def _php_token_list(text):
    tokens = []
    for match in PHP_TOKENS.finditer(text):
        string, number, word, symbol = match.groups()
        if string is not None:
            tokens.append(('str', string[1:-1].replace("\\'", "'").replace('\\\\', '\\')))
        elif number is not None:
            tokens.append(('int', int(number)))
        elif symbol is not None:
            tokens.append(('sym', symbol))
        elif word is not None:
            tokens.append(('word', word))
    return tokens


def _is_unknown(value):
    return isinstance(value, tuple) and value[0] == 'unknown'


class ZabbixSchema:
    """getSchema() of C70XmlValidator.php as Python values (dict per PHP array, set of XML_* flags)."""

    def __init__(self, directory=SCHEMA_DIR):
        def text(name):
            with open(os.path.join(directory, name), encoding='utf-8') as handle:
                return handle.read()
        self.constant_names = {}
        for line in text('CXmlConstantName.php').splitlines():
            found = re.match(r"\s*const (\w+) = '([^']*)';", line)   # some lines end with a // comment
            if found:
                self.constant_names[found.group(1)] = found.group(2)
        validator = text('C70XmlValidator.php')
        self.property_sources = {}
        for found in re.finditer(r'\n\tprivate \$(\w+) = (.*?);\n', validator, re.S):
            self.property_sources[found.group(1)] = found.group(2)
        self.property_values = {}
        method = validator.split('public function getSchema() {', 1)[1].split('\n\t}\n', 1)[0]
        tokens = _php_token_list(method.split('return', 1)[1])
        self.rules, _ = self._value(tokens, 0)

    def _property(self, name):
        if name not in self.property_values:
            self.property_values[name] = self._value(_php_token_list(self.property_sources[name]), 0)[0]
        return self.property_values[name]

    def _value(self, tokens, index):
        """One expression from tokens[index]: returns (value, index after it)."""
        value, index = self._operand(tokens, index)
        while index < len(tokens) and tokens[index] in (('sym', '|'), ('sym', '+')):
            right, index_after = self._operand(tokens, index + 1)
            if tokens[index][1] == '|' and isinstance(value, set) and isinstance(right, set):
                value = value | right
            elif tokens[index][1] == '+' and isinstance(value, dict) and isinstance(right, dict):
                union = dict(value)            # PHP "+": left keys kept, right keys added after
                for key in right:
                    if key not in union:
                        union[key] = right[key]
                value = union
            else:
                value = ('unknown', tokens[index][1])
            index = index_after
        return value, index

    def _operand(self, tokens, index):
        kind, text = tokens[index]
        following = tokens[index + 1] if index + 1 < len(tokens) else (None, None)
        if (kind, text) == ('sym', '['):
            return self._array(tokens, index + 1)
        if kind in ('str', 'int'):
            return text, index + 1
        if kind == 'word' and text in ('static', 'fn'):
            depth = 0                          # closure: skipped up to the end of the value
            while not (depth == 0 and tokens[index] in (('sym', ','), ('sym', ']'))):
                depth += tokens[index] in (('sym', '('), ('sym', '['))
                depth -= tokens[index] in (('sym', ')'), ('sym', ']'))
                index += 1
            return ('unknown', 'closure'), index
        if kind == 'word' and text == '$this' and following == ('sym', '->'):
            value, index = self._property(tokens[index + 2][1]), index + 3
            while index < len(tokens) and tokens[index] == ('sym', '['):
                key, index = self._value(tokens, index + 1)
                value = value.get(key, ('unknown', 'index')) if isinstance(value, dict) else ('unknown', 'index')
                index += 1                     # closing ']'
            return value, index
        if kind == 'word' and following == ('sym', '::'):
            constant = tokens[index + 2][1]
            if text == 'CXmlConstantValue':
                return ('value', constant), index + 3
            if text == 'CXmlConstantName':
                return self.constant_names[constant], index + 3
            return ('unknown', text + '::' + constant), index + 3
        if kind == 'word' and following == ('sym', '('):
            arguments, index = [], index + 2
            while tokens[index] != ('sym', ')'):
                argument, index = self._value(tokens, index)
                arguments.append(argument)
                if tokens[index] == ('sym', ','):
                    index += 1
            index += 1
            if all(isinstance(argument, dict) for argument in arguments):
                if text == 'array_flip' and len(arguments) == 1:
                    return {element: key for key, element in arguments[0].items()}, index
                if text == 'array_diff_key' and len(arguments) == 2:
                    return {key: element for key, element in arguments[0].items() if key not in arguments[1]}, index
            return ('unknown', text + '()'), index
        if kind == 'word' and text in ('true', 'false'):
            return text == 'true', index + 1
        if kind == 'word' and text.startswith('XML_'):
            return {text}, index + 1
        return ('unknown', text), index + 1

    def _array(self, tokens, index, list_if_no_key=False):
        """PHP array literal -> dict (key -> element); a list if list_if_no_key and no key is written."""
        result, position, keyed = {}, 0, False
        while tokens[index] != ('sym', ']'):
            first, index = self._value(tokens, index)
            if tokens[index] == ('sym', '=>'):
                keyed = True
                if first == 'export_default' and tokens[index + 1] == ('sym', '['):
                    # Written as is by the export: [''] is the YAML list of one empty string
                    # (C70XmlValidator.php, "else" branch of the "parameters" rule of a step).
                    key, (element, index) = first, self._array(tokens, index + 2, list_if_no_key=True)
                    if tokens[index] in (('sym', '|'), ('sym', '+')):
                        raise ValueError('Zabbix schema: export_default array combined with ' + tokens[index][1])
                else:
                    key, (element, index) = first, self._value(tokens, index + 1)
            else:
                key, element = position, first
            if isinstance(key, int):
                position = max(position, key + 1)
            result[key] = element
            if tokens[index] == ('sym', ','):
                index += 1
        return (list(result.values()) if list_if_no_key and not keyed else result), index + 1


def _flags(rule):
    return set() if rule.get('type') == 0 else set(rule['type'])


def _php_equal_strings(first, second):
    """PHP 8 loose comparison of two strings (numeric strings are compared as numbers)."""
    number = r'\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*'
    if re.fullmatch(number, first) and re.fullmatch(number, second):
        return float(first) == float(second)
    return first == second


# Item key of a trigger function argument /host/key: name, then an optional [...] with quoted
# parameters and one level of nested arrays (Zabbix 7.0 manual, "Item key format").
TRIGGER_FUNCTION_ITEM = re.compile(
    r'\(\s*/([^/]*)/([^,)\[\s]+(?:\[(?:"(?:\\.|[^"\\])*"|\[[^\]]*\]|[^\]\["])*\])?)')


def trigger_item_keys(trigger):
    """(host, key) of every function of the expression and recovery expression of a trigger."""
    return TRIGGER_FUNCTION_ITEM.findall(trigger['expression'] + ' ' + trigger.get('recovery_expression', ''))


class ExportFormCheck:
    """Problems of one template against the form of the Zabbix 7.0 export (see the module docstring)."""

    def __init__(self, schema):
        self.template_rules = schema.rules['rules']['templates']['rules']['template']['rules']
        self.problems = []

    def problem(self, where, message):
        self.problems.append('%s: %s' % (where, message))

    def resolve(self, rule, element, sibling_rules, where, depth=0):
        """The rule that build() applies: first matching "if" of each XML_MULTIPLE level, or "else"."""
        while 'XML_MULTIPLE' in _flags(rule):
            chosen = None
            for candidate in rule['rules'].values():
                if candidate.get('else'):
                    chosen = candidate
                    break
                condition = candidate['if']
                if not isinstance(condition, dict) or not isinstance(condition.get('in'), dict):
                    raise ValueError('%s: XML_MULTIPLE condition not evaluated by this check (%s)'
                                     % (where, condition[1] if _is_unknown(condition) else 'in'))
                if self.stored_value(element, condition['tag'], sibling_rules, where, depth + 1) in condition['in']:
                    chosen = candidate
                    break
            if chosen is None:
                raise ValueError('%s: no XML_MULTIPLE rule matches' % where)
            inherited = {'default': rule['default']} if 'default' in rule and 'default' not in chosen else {}
            rule = dict(chosen, type=_flags(chosen) | (_flags(rule) & {'XML_REQUIRED'}), **inherited)
        if 'ex_rules' in rule or 'ex_default' in rule:
            raise ValueError('%s: rule with ex_rules or ex_default, not evaluated by this check' % where)
        return rule

    def stored_value(self, element, field, sibling_rules, where, depth):
        """Value stored by Zabbix for a field: CXmlConstantValue of its name, or its default when absent."""
        if depth > 10:
            raise ValueError('%s: XML_MULTIPLE conditions nested too deep' % where)
        rule = self.resolve(sibling_rules[field], element, sibling_rules, '%s.%s' % (where, field), depth)
        if field not in element:
            if 'default' not in rule:
                raise ValueError('%s: field %s absent, without default' % (where, field))
            return rule['default']
        allowed = rule.get('in')
        if allowed is None:
            return element[field]
        if not isinstance(allowed, dict):
            raise ValueError('%s: values of field %s not evaluated by this check' % (where, field))
        matches = [value for value, name in allowed.items() if name == element[field]]
        if len(matches) != 1:
            raise ValueError('%s: %r is not a value of field %s in the schema' % (where, element[field], field))
        return matches[0]

    def is_default(self, element, field, rule, sibling_rules, where):
        default = rule.get('default')
        if 'in' in rule:
            if not isinstance(rule['in'], dict) or default is None or default not in rule['in']:
                raise ValueError('%s: default of field %s not evaluated by this check' % (where, field))
            return self.stored_value(element, field, sibling_rules, where, 0) == default
        if default is None:
            return element[field] == ''        # PHP: null == '' is true
        if not isinstance(default, (str, int)):
            raise ValueError('%s: default of field %s not evaluated by this check' % (where, field))
        return _php_equal_strings(str(default), element[field])

    def check_object(self, element, rules, where):
        if not isinstance(element, dict):
            self.problem(where, 'object expected')
            return
        unknown = [field for field in element if field not in rules]
        if unknown:
            self.problem(where, 'fields not in the Zabbix 7.0 schema: ' + ', '.join(unknown))
        expected_order = [field for field in rules if field in element]
        if [field for field in element if field in rules] != expected_order:
            self.problem(where, 'fields not in the order of the schema (expected %s)' % ', '.join(expected_order))
        for field, field_rule in rules.items():
            field_where = '%s.%s' % (where, field)
            try:
                rule = self.resolve(field_rule, element, rules, field_where)
                flags = _flags(rule)
                if 'XML_IGNORE_TAG' in flags:
                    if 'export_default' in rule and element.get(field) != rule['export_default']:
                        self.problem(field_where, 'must be written as the export writes it: %r'
                                     % (rule['export_default'],))
                    elif 'export_always' in rule and field not in element:
                        self.problem(field_where, 'always written by the export, missing')
                    elif 'export_default' not in rule and 'export_always' not in rule and field in element:
                        self.problem(field_where, 'ignored by the Zabbix 7.0 import and never exported')
                    continue
                if field not in element:
                    if 'XML_REQUIRED' in flags:
                        self.problem(field_where, 'required field missing')
                    continue
                self.check_value(element, field, rule, rules, field_where)
            except ValueError as error:            # its message starts with the location
                self.problems.append(str(error))

    def check_value(self, element, field, rule, sibling_rules, where):
        value, flags = element[field], _flags(rule)
        required = 'XML_REQUIRED' in flags
        if 'XML_ARRAY' in flags or 'XML_INDEXED_ARRAY' in flags:
            if not value and not required:
                self.problem(where, 'empty, not written by the export')
            if 'XML_ARRAY' in flags:
                self.check_object(value, rule['rules'], where)
                return
            if not isinstance(value, list):
                self.problem(where, 'list expected')
                return
            element_rule = rule['rules'][rule['prefix']]
            for index, entry in enumerate(value):
                if 'XML_ARRAY' in _flags(element_rule):
                    self.check_object(entry, element_rule['rules'], '%s[%d]' % (where, index))
                elif not isinstance(entry, str):
                    self.problem('%s[%d]' % (where, index), 'string expected')
            return
        if 'XML_STRING' not in flags:
            raise ValueError('%s: rule type not handled by this check' % where)
        if not isinstance(value, str):
            self.problem(where, 'string expected')
            return
        if 'in' in rule and (not isinstance(rule['in'], dict) or value not in rule['in'].values()):
            self.problem(where, '%r is not a value allowed by the schema' % value)
            return
        if not required and 'export_always' not in rule and self.is_default(element, field, rule, sibling_rules, where):
            self.problem(where, 'equal to its default %r: not written by the export' % value)

    def check_template(self, template):
        name = template.get('template', '?')
        self.check_object(template, self.template_rules, 'template ' + name)
        # formatDiscoveryRules(): a trigger prototype on one item is exported under that item prototype.
        for rule in template.get('discovery_rules', []):
            for trigger in rule.get('trigger_prototypes', []):
                if len({key for _, key in trigger_item_keys(trigger)}) == 1:
                    self.problem('template %s, discovery rule %s' % (name, rule.get('key')),
                                 'trigger prototype %r is on one item: the export writes it under that '
                                 'item prototype' % trigger.get('name'))
        return self.problems


def export_form_problems(schema, template):
    return ExportFormCheck(schema).check_template(template)


def export_form_self_test_problems(schema):
    """Each check of the export form must accept a correct template and reject one broken case."""
    def template(**changes):
        prototype = {'uuid': 'p', 'name': 'P', 'type': 'DEPENDENT', 'key': 'p[{#X}]', 'delay': '0',
                     'master_item': {'key': 'm'},
                     'trigger_prototypes': [{'uuid': 't', 'expression': 'last(/T/p[{#X}])>0', 'name': 'T'}]}
        item = {'uuid': 'm', 'name': 'M', 'type': 'TRAP', 'key': 'm', 'delay': '0'}
        rule = {'uuid': 'r', 'name': 'R', 'type': 'DEPENDENT', 'key': 'r', 'delay': '0',
                'item_prototypes': [prototype], 'master_item': {'key': 'm'}}
        for change in changes.values():
            change(item, prototype, rule)
        return {'uuid': 'u', 'template': 'T', 'name': 'T', 'groups': [{'name': 'G'}],
                'items': [item], 'discovery_rules': [rule]}

    def move_trigger_to_rule(item, prototype, rule):
        rule['trigger_prototypes'] = prototype.pop('trigger_prototypes')

    def add_default_value_type(item, prototype, rule):
        fields = list(item.items())
        item.clear()
        item.update(fields[:5] + [('value_type', 'UNSIGNED')] + fields[5:])

    def remove_delay(item, prototype, rule):
        del item['delay']

    def name_before_uuid(item, prototype, rule):
        uuid = item.pop('uuid')
        item['uuid'] = uuid

    def zabbix_active_item(item, prototype, rule):
        item['type'], item['delay'] = 'ZABBIX_ACTIVE', '5m'   # delay rule of this type is a PHP closure

    # DISCARD_UNCHANGED is not in PREPROCESSING_STEP_TYPE_PARAMS: its "parameters" rule is the "else"
    # branch, XML_IGNORE_TAG with export_default [''] (a list of one empty string, as exported).
    def discard_unchanged_step(parameters):
        def change(item, prototype, rule):
            step = {'type': 'DISCARD_UNCHANGED'}
            if parameters is not None:
                step['parameters'] = parameters
            item['preprocessing'] = [step]
        return change

    cases = [
        ('correct template', template(), None),
        ("step without parameters rule, parameters ['']", template(c=discard_unchanged_step([''])), None),
        ("step without parameters rule, parameters {0: ''}", template(c=discard_unchanged_step({0: ''})),
         'must be written as the export writes it'),
        ('step without parameters rule, parameters missing', template(c=discard_unchanged_step(None)),
         'must be written as the export writes it'),
        ('single-item trigger prototype under its rule', template(c=move_trigger_to_rule), 'is on one item'),
        ('field equal to its default', template(c=add_default_value_type), 'equal to its default'),
        ('export_default field missing', template(c=remove_delay), 'must be written as the export writes it'),
        ('fields out of schema order', template(c=name_before_uuid), 'not in the order of the schema'),
        ('rule not evaluated (closure)', template(c=zabbix_active_item), 'not evaluated by this check'),
    ]
    problems = []
    for label, case, expected in cases:
        found = export_form_problems(schema, case)
        if expected is None and found:
            problems.append('self-test %s: unexpected problems %s' % (label, found))
        if expected is not None and not any(expected in problem for problem in found):
            problems.append('self-test %s: not detected' % label)
    changed = {name: b'' for name in SCHEMA_FILES_SHA256}
    if len(schema_file_problems(changed)) != len(SCHEMA_FILES_SHA256):
        problems.append('self-test changed schema files: not detected')
    return problems


def main():
    self_test_problems = natural_order_self_test_problems()
    if self_test_problems:
        print('Natural order comparison problems:\n  ' + '\n  '.join(self_test_problems))
        sys.exit(1)

    schema_contents = {}
    for name in SCHEMA_FILES_SHA256:
        path = os.path.join(SCHEMA_DIR, name)
        if os.path.exists(path):
            with open(path, 'rb') as handle:
                schema_contents[name] = handle.read()
    schema_problems = schema_file_problems(schema_contents)
    if schema_problems:
        print('Zabbix schema problems:\n  ' + '\n  '.join(schema_problems))
        sys.exit(1)
    schema = ZabbixSchema()
    self_test_problems = export_form_self_test_problems(schema)
    if self_test_problems:
        print('Export form check problems:\n  ' + '\n  '.join(self_test_problems))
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

        for item in template['items']:
            for trigger in item.get('triggers', []):
                for host, key in trigger_item_keys(trigger):
                    if host != name or key != item['key']:
                        problems.append('%s: trigger %r references %s' % (name, trigger['name'], key))
        for rule in template.get('discovery_rules', []):
            prototype_keys = {p['key'] for p in rule.get('item_prototypes', [])}
            for trigger in rule.get('trigger_prototypes', []):
                for host, key in trigger_item_keys(trigger):
                    if host != name or key not in prototype_keys:
                        problems.append('%s: trigger prototype %r references %s' % (name, trigger['name'], key))
            # Trigger prototypes written under their item prototype: on that item only.
            for prototype in rule.get('item_prototypes', []):
                for trigger in prototype.get('trigger_prototypes', []):
                    for host, key in trigger_item_keys(trigger):
                        if host != name or key != prototype['key']:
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
        problems += export_form_problems(schema, template)

    if problems:
        print('Template problems:\n  ' + '\n  '.join(problems))
        sys.exit(1)
    print('OK: %d templates, %d UUIDs, macros / keys / triggers / value maps consistent, lists in the '
          'Zabbix export order, entities in the Zabbix 7.0 export form, schema files unchanged.'
          % (len(export['templates']), len(uuids)))


if __name__ == '__main__':
    main()
