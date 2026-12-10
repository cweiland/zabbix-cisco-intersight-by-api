# Zabbix 7.0 import / export schema (copy)

Unmodified copies of three files of Zabbix, used to write and check the template in the form of the
Zabbix 7.0 export.

- Repository: https://github.com/zabbix/zabbix
- Branch: `release/7.0`
- Commit: `a988325fef4cbdcce4a4cc8f2a7eaa0bc6a91184`
- Downloaded from `raw.githubusercontent.com/zabbix/zabbix/<commit>/<path>`.

| File | Path in zabbix/zabbix | SHA-256 |
|---|---|---|
| `C70XmlValidator.php` | `ui/include/classes/import/validators/C70XmlValidator.php` | `897d19955e5e27c15a0561fdbfdd20f3ab20d1f554821160d7b1c62806cde7b7` |
| `CXmlConstantValue.php` | `ui/include/classes/xml/CXmlConstantValue.php` | `83229a9e43b27bc9ab2ae2ef3965f367295a4d599a88bca9e04d0e30046d6f85` |
| `CXmlConstantName.php` | `ui/include/classes/xml/CXmlConstantName.php` | `67b5c97ba1ae51adb7a918bcef1b74f0c4783c22e1469df840f30ea2751139ae` |

## License

Copyright (C) 2001-2026 Zabbix SIA, GNU Affero General Public License version 3 (header of each
file, kept as is). This repository is under the same license (`LICENSE`, AGPL-3.0-only).

## Role

- `C70XmlValidator.php`, `getSchema()`: the rules of each field (order, `XML_REQUIRED`, `default`,
  `export_default`, `export_always`, `XML_IGNORE_TAG`, `XML_MULTIPLE` conditions). The Zabbix 7.0
  export writes fields in this order and leaves out a field equal to its default
  (`ui/include/classes/export/CConfigurationExportBuilder.php`, `build()` and `buildArrayRow()`).
- `CXmlConstantValue.php`: the defaults and the keys of the `in` maps of the schema are written
  `CXmlConstantValue::...`. Most of their values are Zabbix constants defined in other files, not
  copied here, so the tools compare them by constant name.
- `CXmlConstantName.php`: the names written in the exported file (`CXmlConstantName::...`, values
  of the `in` maps).

These files are **read as text** by `tools/generate_templates.py` and, with a separate reader, by
`tools/validate_template.py`. No PHP code is run (not by the tools, not by the CI). A construct the
readers do not evaluate (closure, callback, `ex_rules`, `ex_default`) stops them when a field of the
template needs it.

`tools/validate_template.py` and `tests/export_form.test.js` fail if a SHA-256 differs. To move to
another Zabbix commit: copy the three files from that commit, unmodified, and update the commit and
the SHA-256 here, in `tools/validate_template.py` (`SCHEMA_FILES_SHA256`) and in
`tests/export_form.test.js`.
