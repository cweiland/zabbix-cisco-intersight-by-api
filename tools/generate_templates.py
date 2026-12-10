"""Generates templates/zbx_intersight_templates_7.0.yaml from src/collector.js.

Usage: python3 tools/generate_templates.py   (requires PyYAML)
UUIDs are derived from names, so regenerating gives stable UUIDs.

Zabbix rejects item scripts longer than 65535 characters (import error
'Invalid parameter "/N/params": value is too long'). The template therefore embeds a
copy of src/collector.js without its comments: see strip_comments(). The commented
file stays the source of truth.
"""
import copy, functools, hashlib, os, re, yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PARENT = 'Cisco Intersight by API'
TSRV = 'Cisco Intersight Server by push'
TCHA = 'Cisco Intersight Chassis by push'
TFI = 'Cisco Intersight FI by push'
TGROUP = 'Templates/Cisco Intersight'
ZABBIX_MAX_SCRIPT_LENGTH = 65535
EMBEDDED_SCRIPT_HEADER = (
    '// Generated from src/collector.js by tools/generate_templates.py: comments stripped\n'
    '// to fit the 65535-character limit of Zabbix scripts. Edit the source, not this copy.\n'
)


def strip_comments(script):
    """Removes the leading /* ... */ header block and every full-line // comment.

    Only whole comment lines are removed: code lines are never modified, so a "//"
    inside a string (e.g. 'https://') cannot be damaged. Consecutive blank lines are
    collapsed into one.
    """
    if script.startswith('/*'):
        script = script[script.index('*/') + 2:].lstrip('\n')
    kept_lines, previous_blank = [], False
    for line in script.split('\n'):
        if line.strip().startswith('//'):
            continue
        blank = line.strip() == ''
        if blank and previous_blank:
            continue
        kept_lines.append(line.rstrip())
        previous_blank = blank
    stripped = EMBEDDED_SCRIPT_HEADER + '\n'.join(kept_lines).strip('\n') + '\n'
    if len(stripped) > ZABBIX_MAX_SCRIPT_LENGTH:
        raise SystemExit('Embedded script is %d characters, above the Zabbix limit of %d'
                         % (len(stripped), ZABBIX_MAX_SCRIPT_LENGTH))
    return stripped


def uid(*parts):
    h = list(hashlib.md5('|'.join(parts).encode()).hexdigest())
    h[12] = '4'
    h[16] = '89ab'[int(h[16], 16) % 4]
    return ''.join(h)


class Lit(str):
    pass


yaml.add_representer(Lit, lambda d, v: d.represent_scalar('tag:yaml.org,2002:str', v, style='|'))


def jp(path, handler='DISCARD_VALUE', hb=None):
    steps = [{'type': 'JSONPATH', 'parameters': [path], 'error_handler': handler}]
    if hb:
        steps.append({'type': 'DISCARD_UNCHANGED_HEARTBEAT', 'parameters': [hb]})
    return steps


def trig(tpl, key, expr, name, prio, desc=None, manual=False, ctx='', opdata=None, tags=None):
    t = {'uuid': uid(tpl, key, name, ctx), 'expression': expr.replace('$T', tpl), 'name': name, 'priority': prio}
    if opdata:
        t['opdata'] = opdata
    if desc:
        t['description'] = desc
    if manual:
        t['manual_close'] = 'YES'
    if tags:
        t['tags'] = tags
    return t


def dep(tpl, master, name, key, path, vtype='FLOAT', units=None, tags=None, hb=None,
        inv=None, vmap=None, triggers=None, history=None):
    it = {'uuid': uid(tpl, key), 'name': name, 'type': 'DEPENDENT', 'key': key,
          'value_type': vtype, 'master_item': {'key': master}}
    if history:
        it['history'] = history
    if vtype in ('CHAR', 'TEXT'):
        it['trends'] = '0'
    if units:
        it['units'] = units
    if vmap:
        it['valuemap'] = {'name': vmap}
    if inv:
        it['inventory_link'] = inv
    it['preprocessing'] = jp(path, hb=hb)
    it['tags'] = tags or []
    if triggers:
        it['triggers'] = triggers
    return it


def calc(tpl, name, key, formula, units=None, delay='5m', tags=None, triggers=None):
    it = {'uuid': uid(tpl, key), 'name': name, 'type': 'CALCULATED', 'key': key, 'delay': delay,
          'value_type': 'FLOAT', 'params': formula}
    if units:
        it['units'] = units
    it['tags'] = tags or []
    if triggers:
        it['triggers'] = triggers
    return it


def macro(m, v, d, secret=False):
    x = {'macro': m, 'value': v, 'description': d}
    if secret:
        x['type'] = 'SECRET_TEXT'
        del x['value']
    return x


# ------------------------------------------------------------------ Intersight alarms
# Each Intersight alarm (cond.Alarm) becomes a Zabbix problem on the host of its device.
# One-way mirror: nothing is written to Intersight, actions on Zabbix problems have no effect there.
# Lifecycle (Cisco "Intersight Alarms Reference Guide", "Intersight Alarms Overview"): Active,
# Acknowledged, Suppressed, Cleared; acknowledging does not change the severity, so an
# acknowledged or suppressed alarm keeps its problem open: only Cleared (severity 0) closes it.
# User choices: Critical -> High (not Disaster); Info alarms raise problems too (the Info
# prototype can be disabled).
ALARM_TRIGGER_PRIORITY = [(3, 'HIGH'), (2, 'WARNING'), (1, 'INFO')]
ALARM_VALUE_HEARTBEAT = '1h'   # {$INTERSIGHT.ALARM.NODATA} must stay above this heartbeat
ALARM_VALUEMAPS = [
    ('Intersight alarm severity', [('0', 'Cleared'), ('1', 'Info'), ('2', 'Warning'), ('3', 'Critical')]),
    ('Intersight alarm acknowledged', [('0', 'No'), ('1', 'Yes')]),
    ('Intersight alarm suppressed', [('0', 'No'), ('1', 'Yes')]),
]


def alarm_valuemaps(T):
    return [{'uuid': uid(T, 'vm', name), 'name': name,
             'mappings': [{'value': v, 'newvalue': n} for v, n in mappings]} for name, mappings in ALARM_VALUEMAPS]


def alarm_macros():
    return [
        macro('{$INTERSIGHT.ALARM.NODATA}', '2h',
              'An alarm item without value for this long closes its problem (alarm gone from Intersight '
              'without Cleared, or collector down). Must stay above the 1h heartbeat of the alarm items.'),
        macro('{$INTERSIGHT.ALARM.LOST.DISABLE}', '1d',
              'Alarms no longer reported by Intersight: items disabled after this long. Must be shorter '
              'than {$INTERSIGHT.ALARM.LOST.DELETE} (Zabbix 7.0 "Low-level discovery").'),
        macro('{$INTERSIGHT.ALARM.LOST.DELETE}', '7d',
              'Alarms no longer reported by Intersight: items deleted after this long. Must be longer '
              'than {$INTERSIGHT.ALARM.LOST.DISABLE}.'),
    ]


def alarm_discovery(T, master, path):
    """LLD rule "Intersight alarms" on the list `path` of the master item (one entry per alarm)."""
    item = lambda field: 'intersight.alarm.%s[{#ALARM.ID}]' % field
    select = lambda field: "%s[?(@.id=='{#ALARM.ID}')].%s.first()" % (path, field)
    # A new list per object: a shared one would be written as a YAML anchor / alias.
    tags = lambda: [{'tag': 'component', 'value': 'alarm'}, {'tag': 'alarm-code', 'value': '{#ALARM.CODE}'}]
    prototypes = [
        dep(T, master, 'Alarm {#ALARM.NAME} on {#ALARM.TARGET}: ' + label, item(field), select(field), 'UNSIGNED',
            tags=tags(), vmap=vmap, hb=ALARM_VALUE_HEARTBEAT)
        for field, label, vmap in (('severity', 'severity', 'Intersight alarm severity'),
                                   ('ack', 'acknowledged', 'Intersight alarm acknowledged'),
                                   ('suppressed', 'suppressed', 'Intersight alarm suppressed'))]
    # {ITEM.LASTVALUE<N>} is the item of the Nth FUNCTION of the expression (Zabbix 7.0 source:
    # zbxeval/parse.c numbers each function, zbxdbwrap/trigger.c zbx_db_trigger_get_itemid reads
    # that number). Expression macros {?...} are not supported in operational data. Hence the
    # always-true "last(ack)>=0" (function 2) and "last(suppressed)>=0" (function 3): they only
    # make these items available as {ITEM.LASTVALUE2} and {ITEM.LASTVALUE3}; keep this order.
    # Limit: if the ack or suppressed item becomes unsupported, the trigger can become unknown.
    # nodata() (any value type, period >= 30s) closes the problem when the alarm leaves the data.
    expression = ('last(/$T/%s)=%%d and last(/$T/%s)>=0 and last(/$T/%s)>=0 '
                  'and nodata(/$T/%s,{$INTERSIGHT.ALARM.NODATA})=0'
                  % (item('severity'), item('ack'), item('suppressed'), item('severity')))
    triggers = [trig(T, 'alarm', expression % level, 'Intersight alarm: {#ALARM.NAME} on {#ALARM.TARGET}',
                     priority, ctx=str(level), tags=tags(),
                     opdata='Acknowledged in Intersight: {ITEM.LASTVALUE2}, suppressed: {ITEM.LASTVALUE3}',
                     desc='Mirror of Intersight alarm {#ALARM.ID} (code {#ALARM.CODE}). Acknowledging or '
                          'suppressing it in Intersight keeps the problem open; only Cleared closes it. '
                          'Nothing done here is sent to Intersight.')
                for level, priority in ALARM_TRIGGER_PRIORITY]
    return {
        'uuid': uid(T, 'alarm.discovery'), 'name': 'Intersight alarms', 'type': 'DEPENDENT',
        'key': 'intersight.alarm.discovery', 'master_item': {'key': master},
        # One macro per field, nothing else ("User macros supported by location", note 1).
        'lifetime_type': 'DELETE_AFTER', 'lifetime': '{$INTERSIGHT.ALARM.LOST.DELETE}',
        'enabled_lifetime_type': 'DISABLE_AFTER', 'enabled_lifetime': '{$INTERSIGHT.ALARM.LOST.DISABLE}',
        'lld_macro_paths': [{'lld_macro': '{#ALARM.ID}', 'path': '$.id'},
                            {'lld_macro': '{#ALARM.NAME}', 'path': '$.name'},
                            {'lld_macro': '{#ALARM.CODE}', 'path': '$.code'},
                            {'lld_macro': '{#ALARM.TARGET}', 'path': '$.target'}],
        # No list (alarm request failed): discard, so that no alarm is marked as lost.
        'preprocessing': [{'type': 'JSONPATH', 'parameters': [path], 'error_handler': 'DISCARD_VALUE'}],
        'item_prototypes': prototypes,
        'trigger_prototypes': triggers,
    }


# ------------------------------------------------------------------ PSU and port discovery
# Lost resources of the PSU and port rules. Without enabled_lifetime_type, the Zabbix 7.0 import
# defaults to DISABLE_IMMEDIATELY (C70XmlValidator.php): one run without telemetry (psus / ports
# then set to []) disabled every PSU and port until the next run. Now a failed telemetry request
# leaves psus / ports out and the rules discard the value (DISCARD_VALUE); these delays
# remain a second safeguard, e.g. for a device that stops reporting while the request succeeds.
# One macro per field, nothing else ("User macros supported by location", note 1).
COMPONENT_LLD_LIFETIME = {
    'lifetime_type': 'DELETE_AFTER', 'lifetime': '{$INTERSIGHT.LLD.LOST.DELETE}',
    'enabled_lifetime_type': 'DISABLE_AFTER', 'enabled_lifetime': '{$INTERSIGHT.LLD.LOST.DISABLE}',
}


def component_lld_macros():
    return [
        macro('{$INTERSIGHT.LLD.LOST.DISABLE}', '1h',
              'PSUs and ports no longer reported: items disabled after this long. Must be shorter than '
              '{$INTERSIGHT.LLD.LOST.DELETE} (Zabbix 7.0 "Low-level discovery").'),
        macro('{$INTERSIGHT.LLD.LOST.DELETE}', '7d',
              'PSUs and ports no longer reported: items deleted after this long. Must be longer than '
              '{$INTERSIGHT.LLD.LOST.DISABLE}.'),
    ]


# Lost resources of the parent rules (servers, chassis, FI and models discovery). Same default
# DISABLE_IMMEDIATELY at import (C70XmlValidator.php), and disabling "affects lost hosts, items
# and triggers" (Zabbix 7.0 "Low-level discovery"). The collector already leaves out a list whose
# request failed (the rule discards the value); this delay is the second protection.
HOST_LLD_LIFETIME = {
    'lifetime_type': 'DELETE_AFTER', 'lifetime': '{$INTERSIGHT.HOST.LOST.DELETE}',
    'enabled_lifetime_type': 'DISABLE_AFTER', 'enabled_lifetime': '{$INTERSIGHT.HOST.LOST.DISABLE}',
}


HOST_LOST_DISABLE_DEFAULT = '1h'
HOST_LOST_DELETE_DEFAULT = '7d'


def host_lld_macros():
    return [
        macro('{$INTERSIGHT.HOST.LOST.DISABLE}', HOST_LOST_DISABLE_DEFAULT,
              'Servers, chassis, FIs and models no longer reported: discovered hosts and model items disabled '
              'after this long. Must be shorter than {$INTERSIGHT.HOST.LOST.DELETE} '
              '(Zabbix 7.0 "Low-level discovery").'),
        macro('{$INTERSIGHT.HOST.LOST.DELETE}', HOST_LOST_DELETE_DEFAULT,
              'Servers, chassis, FIs and models no longer reported: discovered hosts and model items deleted '
              'after this long (history lost). Must be longer than {$INTERSIGHT.HOST.LOST.DISABLE}.'),
    ]


# Same macros on the chassis template, for the Zabbix 7.4 nested "Blades discovery" rule added by
# hand (docs/UPGRADE_7.4.md). That rule runs on the discovered chassis hosts, which only link
# the chassis template: a macro of the parent template does not resolve there. Not used in 7.0.
def nested_blade_lld_macros():
    return [
        macro('{$INTERSIGHT.HOST.LOST.DISABLE}', HOST_LOST_DISABLE_DEFAULT,
              'Zabbix 7.4 nested blade discovery (docs/UPGRADE_7.4.md): blade hosts no longer reported '
              'disabled after this long. Keep the same value as on the template "' + PARENT + '": a chassis '
              'host does not inherit the macros of the parent template. Must be shorter than '
              '{$INTERSIGHT.HOST.LOST.DELETE} (Zabbix 7.0 "Low-level discovery").'),
        macro('{$INTERSIGHT.HOST.LOST.DELETE}', HOST_LOST_DELETE_DEFAULT,
              'Zabbix 7.4 nested blade discovery (docs/UPGRADE_7.4.md): blade hosts no longer reported '
              'deleted after this long (history lost). Keep the same value as on the template "' + PARENT +
              '": a chassis host does not inherit the macros of the parent template. Must be longer than '
              '{$INTERSIGHT.HOST.LOST.DISABLE}.'),
    ]


# ------------------------------------------------------------------ child templates
def child(tpl, cls, label, extra_items):
    T = tpl
    tag = lambda c: [{'tag': 'component', 'value': c}]
    # intersight.raw is not stored ("Do not store", history 0): it only feeds the dependent items
    # and LLD rules. Zabbix 7.0 manual, "History and trends": "If history is set to '0', the item
    # will update only dependent items and inventory. No trigger functions will be evaluated
    # because trigger evaluation is based on history data only." Hence the nodata trigger sits on
    # the numeric dependent item intersight.raw.length (one value per push), not on this item.
    items = [{
        'uuid': uid(T, 'intersight.raw'), 'name': 'Raw data (pushed by Intersight collector)',
        'type': 'TRAP', 'key': 'intersight.raw', 'history': '0', 'value_type': 'TEXT', 'trends': '0',
        'description': 'Filled by the parent host "' + PARENT + '" through the history.push API method. '
                       'If Allowed hosts is set, it must include the Zabbix frontend IP. '
                       'History not stored on purpose: this item only feeds the dependent items and LLD rules '
                       '(Zabbix 7.0 manual, "History and trends": "If history is set to \'0\', the item will '
                       'update only dependent items and inventory."). The "no data pushed" trigger is on item '
                       '"Raw data: length".',
        'tags': tag('raw'),
    }, {
        # Length of the pushed JSON, as value.length in JavaScript preprocessing (characters, not
        # bytes: no unit). No throttling, so that every push stores a value for nodata().
        'uuid': uid(T, 'intersight.raw.length'), 'name': 'Raw data: length', 'type': 'DEPENDENT',
        'key': 'intersight.raw.length', 'value_type': 'UNSIGNED', 'master_item': {'key': 'intersight.raw'},
        'description': 'Length of the JSON received by "intersight.raw" (value.length in JavaScript '
                       'preprocessing). Carries the "no data pushed" trigger, because "intersight.raw" '
                       'keeps no history.',
        'preprocessing': [{'type': 'JAVASCRIPT', 'parameters': ['return value.length;']}],
        'tags': tag('raw'),
        # Same trig() key ('raw') and name as when this trigger was on intersight.raw: same UUID.
        'triggers': [trig(T, 'raw', 'nodata(/$T/intersight.raw.length,{$INTERSIGHT.NODATA})=1',
                          'Intersight: no data pushed for {$INTERSIGHT.NODATA}', 'WARNING',
                          'Check the parent collector item (API errors, push errors, API token).')]
    }]
    items += [
        # No trigger on these alarm summary counts: each alarm already raises its own problem
        # (rule "Intersight alarms", PR #17). A trigger here would duplicate it.
        dep(T, 'intersight.raw', 'Alarms: critical', 'intersight.alarms.critical', '$.alarm_critical', 'UNSIGNED',
            tags=tag('alarms')),
        dep(T, 'intersight.raw', 'Alarms: warning', 'intersight.alarms.warning', '$.alarm_warning', 'UNSIGNED',
            tags=tag('alarms')),
        dep(T, 'intersight.raw', 'Model', 'intersight.model', '$.model', 'CHAR', tags=tag('inventory'),
            hb='1d', inv='MODEL', history='7d'),
        dep(T, 'intersight.raw', 'Serial number', 'intersight.serial', '$.serial', 'CHAR', tags=tag('inventory'),
            hb='1d', inv='SERIALNO_A', history='7d'),
        dep(T, 'intersight.raw', 'Power: average', 'intersight.power', '$.power_w', units='W', tags=tag('power')),
        dep(T, 'intersight.raw', 'Power: peak', 'intersight.power.max', '$.power_max_w', units='W', tags=tag('power')),
        dep(T, 'intersight.raw', 'Temperature: hottest sensor', 'intersight.temp.max', '$.temp_max', units='°C',
            tags=tag('thermal')),
        dep(T, 'intersight.raw', 'Fans: lowest speed', 'intersight.fan.min', '$.fan_min', units='!rpm',
            tags=tag('fans')),
        dep(T, 'intersight.raw', 'Fans: highest speed', 'intersight.fan.max', '$.fan_max', units='!rpm',
            tags=tag('fans')),
        dep(T, 'intersight.raw', 'PSU: highest utilization', 'intersight.psu.util.max', '$.psu_util_max', units='%',
            tags=tag('psu')),
        dep(T, 'intersight.raw', 'Network: errors in window', 'intersight.net.errors', '$.net_errors',
            tags=tag('network')),
        # Base units only (Wh, not kWh): history and external tools get the raw value;
        # Zabbix adds K/M/G prefixes on display only (Zabbix 7.0 "Unit symbols").
        calc(T, 'Energy: last 24h', 'intersight.energy.24h',
             'avg(//intersight.power,24h)*24', 'Wh', '1h', tags=tag('energy')),
    ]
    items += extra_items(T, tag)
    for it in items:
        it['tags'] = it['tags'] + [{'tag': 'class', 'value': cls}]

    lld_psu = {
        'uuid': uid(T, 'psu.discovery'), 'name': 'PSU discovery', 'type': 'DEPENDENT',
        'key': 'intersight.psu.discovery', 'master_item': {'key': 'intersight.raw'}, **COMPONENT_LLD_LIFETIME,
        'lld_macro_paths': [{'lld_macro': '{#PSU}', 'path': '$.name'}],
        # psus absent: its telemetry request failed. The value is discarded, so no PSU is
        # marked as lost (same as the host rules).
        'preprocessing': jp('$.psus'),
        'item_prototypes': [
            dep(T, 'intersight.raw', 'PSU {#PSU}: utilization', 'intersight.psu.util[{#PSU}]',
                "$.psus[?(@.name=='{#PSU}')].util.first()", units='%',
                tags=[{'tag': 'component', 'value': 'psu'}, {'tag': 'psu', 'value': '{#PSU}'}]),
            dep(T, 'intersight.raw', 'PSU {#PSU}: output power', 'intersight.psu.out[{#PSU}]',
                "$.psus[?(@.name=='{#PSU}')].out_w.first()", units='W',
                tags=[{'tag': 'component', 'value': 'psu'}, {'tag': 'psu', 'value': '{#PSU}'}]),
            dep(T, 'intersight.raw', 'PSU {#PSU}: input power', 'intersight.psu.in[{#PSU}]',
                "$.psus[?(@.name=='{#PSU}')].in_w.first()", units='W',
                tags=[{'tag': 'component', 'value': 'psu'}, {'tag': 'psu', 'value': '{#PSU}'}]),
        ],
    }
    lld_psu['item_prototypes'][0]['uuid'] = uid(T, 'psu.util.proto')
    lld_psu['item_prototypes'][1]['uuid'] = uid(T, 'psu.out.proto')
    lld_psu['item_prototypes'][2]['uuid'] = uid(T, 'psu.in.proto')
    lld_psu['trigger_prototypes'] = [trig(
        T, 'psu', 'min(/$T/intersight.psu.util[{#PSU}],15m)>{$INTERSIGHT.PSU.UTIL.WARN}',
        'Intersight: PSU {#PSU} above {$INTERSIGHT.PSU.UTIL.WARN}% for 15m', 'WARNING',
        'Little headroom left: losing the other PSU could overload this one.')]

    lld_port = {
        'uuid': uid(T, 'port.discovery'), 'name': 'Network port discovery', 'type': 'DEPENDENT',
        'key': 'intersight.port.discovery', 'master_item': {'key': 'intersight.raw'}, **COMPONENT_LLD_LIFETIME,
        'filter': {'evaltype': 'AND', 'conditions': [
            {'macro': '{#PORT}', 'value': '{$INTERSIGHT.PORT.MATCHES}', 'formulaid': 'A'},
            {'macro': '{#PORT}', 'value': '{$INTERSIGHT.PORT.NOT_MATCHES}', 'operator': 'NOT_MATCHES_REGEX',
             'formulaid': 'B'},
            {'macro': '{#PORT_ROLE}', 'value': '{$INTERSIGHT.PORT.ROLE.NOT_MATCHES}', 'operator': 'NOT_MATCHES_REGEX',
             'formulaid': 'C'}]},
        'lld_macro_paths': [{'lld_macro': '{#PORT}', 'path': '$.name'},
                            {'lld_macro': '{#PORT_ROLE}', 'path': '$.role'}],
        # ports absent: its telemetry request failed. The value is discarded, so no port is
        # marked as lost (same as the host rules).
        'preprocessing': jp('$.ports'),
        'item_prototypes': [
            dep(T, 'intersight.raw', 'Port {#PORT}: received', 'intersight.port.rx[{#PORT}]',
                "$.ports[?(@.name=='{#PORT}')].rx_bps.first()", units='bps',
                tags=[{'tag': 'component', 'value': 'network'}, {'tag': 'port', 'value': '{#PORT}'},
                      {'tag': 'port_role', 'value': '{#PORT_ROLE}'}]),
            dep(T, 'intersight.raw', 'Port {#PORT}: transmitted', 'intersight.port.tx[{#PORT}]',
                "$.ports[?(@.name=='{#PORT}')].tx_bps.first()", units='bps',
                tags=[{'tag': 'component', 'value': 'network'}, {'tag': 'port', 'value': '{#PORT}'},
                      {'tag': 'port_role', 'value': '{#PORT_ROLE}'}]),
            dep(T, 'intersight.raw', 'Port {#PORT}: link speed', 'intersight.port.speed[{#PORT}]',
                "$.ports[?(@.name=='{#PORT}')].speed_bps.first()", units='bps',
                tags=[{'tag': 'component', 'value': 'network'}, {'tag': 'port', 'value': '{#PORT}'},
                      {'tag': 'port_role', 'value': '{#PORT_ROLE}'}]),
            dep(T, 'intersight.raw', 'Port {#PORT}: errors in window', 'intersight.port.errors[{#PORT}]',
                "$.ports[?(@.name=='{#PORT}')].errors.first()",
                tags=[{'tag': 'component', 'value': 'network'}, {'tag': 'port', 'value': '{#PORT}'}]),
            dep(T, 'intersight.raw', 'Port {#PORT}: bandwidth utilization', 'intersight.port.util[{#PORT}]',
                "$.ports[?(@.name=='{#PORT}')].util.first()", units='%',
                tags=[{'tag': 'component', 'value': 'network'}, {'tag': 'port', 'value': '{#PORT}'}]),
            dep(T, 'intersight.raw', 'Port {#PORT}: link state', 'intersight.port.up[{#PORT}]',
                "$.ports[?(@.name=='{#PORT}')].up.first()", 'UNSIGNED', vmap='Link state',
                tags=[{'tag': 'component', 'value': 'network'}, {'tag': 'port', 'value': '{#PORT}'}]),
        ],
        'trigger_prototypes': [trig(
            T, 'porterr', 'min(/$T/intersight.port.errors[{#PORT}],#3)>{$INTERSIGHT.PORT.ERRORS.WARN}',
            'Intersight: port {#PORT} has errors for 3 runs', 'WARNING',
            'Sum of hw.errors_network_receive_all and hw.errors_network_transmit_all over the telemetry window.'),
        trig(T, 'portutil', 'min(/$T/intersight.port.util[{#PORT}],15m)>{$INTERSIGHT.PORT.UTIL.WARN}',
             'Intersight: port {#PORT} bandwidth above {$INTERSIGHT.PORT.UTIL.WARN}% for 15m', 'WARNING'),
        trig(T, 'portdown', 'last(/$T/intersight.port.up[{#PORT}])=0 and max(/$T/intersight.port.up[{#PORT}],24h)=1',
             'Intersight: port {#PORT} link down', 'AVERAGE',
             'Fires only for links that were up during the last 24h, so unused ports stay silent. '
             'hw.network.up minimum over the window: a link down at least once reads as down.', manual=True)],
    }
    lld_port['item_prototypes'][0]['uuid'] = uid(T, 'port.rx.proto')
    lld_port['item_prototypes'][1]['uuid'] = uid(T, 'port.tx.proto')
    lld_port['item_prototypes'][2]['uuid'] = uid(T, 'port.speed.proto')
    lld_port['item_prototypes'][3]['uuid'] = uid(T, 'port.err.proto')
    lld_port['item_prototypes'][4]['uuid'] = uid(T, 'port.util.proto')
    lld_port['item_prototypes'][5]['uuid'] = uid(T, 'port.up.proto')

    return {
        'uuid': uid(T), 'template': T, 'name': T,
        'description': 'Linked by host prototypes of "' + PARENT + '". Receives data via history.push; '
                       'makes no API call itself. Class: ' + label + '.',
        'vendor': {'name': 'cweiland', 'version': '7.0-7'},
        'groups': [{'name': TGROUP}],
        'items': items,
        'discovery_rules': [lld_psu, lld_port, alarm_discovery(T, 'intersight.raw', '$.alarms')],
        'tags': [{'tag': 'class', 'value': 'hardware'}, {'tag': 'target', 'value': 'cisco-intersight'}],
        'macros': [
            macro('{$INTERSIGHT.NODATA}', '20m', 'No pushed data for this long raises a warning.'),
            macro('{$INTERSIGHT.TEMP.MARGIN.WARN}', '10', 'Warn when a sensor is this close (°C) to its critical threshold.'),
            macro('{$INTERSIGHT.PORT.ERRORS.WARN}', '0', 'Port errors per telemetry window above this value raise a warning.'),
            macro('{$INTERSIGHT.PORT.UTIL.WARN}', '90', 'Port bandwidth utilization threshold (%).'),
            macro('{$INTERSIGHT.CPU.UTIL.WARN}', '90', 'CPU utilization threshold (%).'),
            macro('{$INTERSIGHT.MEM.UTIL.WARN}', '90', 'Memory utilization threshold (%), Fabric Interconnects.'),
            macro('{$INTERSIGHT.ECC.CORRECTABLE.WARN}', '0', 'Correctable ECC errors per window, sustained 3 runs.'),
            macro('{$INTERSIGHT.PSU.UTIL.WARN}', '80', 'PSU utilization threshold (%). Reported by Fabric Interconnects only.'),
            macro('{$INTERSIGHT.PORT.MATCHES}', '.*', 'Regex of ports to discover.'),
            macro('{$INTERSIGHT.PORT.NOT_MATCHES}', 'CHANGE_IF_NEEDED', 'Regex of ports to ignore.'),
            macro('{$INTERSIGHT.PORT.ROLE.NOT_MATCHES}', '^(unconfigured|vethernet|vfc|vnic|vhba)$',
                  'Regex of port roles (hw.network.port.role) to ignore. Default: unconfigured and virtual '
                  'interfaces, as excluded by the intersight-grafana dashboards.'),
        ] + component_lld_macros() + alarm_macros() + (nested_blade_lld_macros() if cls == 'chassis' else []),
        # Power state (collector, buildServerDevice): 2 = OperPowerState neither "on" nor "off".
        'valuemaps': [{'uuid': uid(T, 'vm'), 'name': 'Power state',
                       'mappings': [{'value': '0', 'newvalue': 'Off'}, {'value': '1', 'newvalue': 'On'},
                                    {'value': '2', 'newvalue': 'Other'}]},
                      {'uuid': uid(T, 'vm-link'), 'name': 'Link state',
                       'mappings': [{'value': '0', 'newvalue': 'Down'}, {'value': '1', 'newvalue': 'Up'}]}]
                     + alarm_valuemaps(T),
    }


def ecc_items(T, tag):
    return [
        dep(T, 'intersight.raw', 'Memory: correctable ECC errors in window', 'intersight.mem.ecc.correctable',
            '$.mem_ecc_correctable', tags=tag('memory'),
            triggers=[trig(T, 'eccc', 'min(/$T/intersight.mem.ecc.correctable,#3)>{$INTERSIGHT.ECC.CORRECTABLE.WARN}',
                           'Intersight: correctable ECC errors for 3 runs', 'WARNING',
                           'See item "Memory: DIMMs with ECC errors". Persistent correctable errors often precede a DIMM failure.')]),
        dep(T, 'intersight.raw', 'Memory: uncorrectable ECC errors in window', 'intersight.mem.ecc.uncorrectable',
            '$.mem_ecc_uncorrectable', tags=tag('memory'),
            triggers=[trig(T, 'eccu', 'last(/$T/intersight.mem.ecc.uncorrectable)>0',
                           'Intersight: {ITEM.LASTVALUE1} uncorrectable ECC error(s)', 'HIGH',
                           'See item "Memory: DIMMs with ECC errors".', manual=True)]),
        dep(T, 'intersight.raw', 'Memory: DIMMs with ECC errors', 'intersight.mem.ecc.dimms', '$.mem_ecc_dimms',
            'CHAR', tags=tag('memory'), hb='1h', history='30d'),
    ]


def cpu_items(T, tag, with_peak):
    items = [dep(T, 'intersight.raw', 'CPU: utilization', 'intersight.cpu.util', '$.cpu_util', units='%',
                 tags=tag('cpu'),
                 triggers=[trig(T, 'cpu', 'min(/$T/intersight.cpu.util,30m)>{$INTERSIGHT.CPU.UTIL.WARN}',
                                'Intersight: CPU utilization above {$INTERSIGHT.CPU.UTIL.WARN}% for 30m', 'WARNING')])]
    if with_peak:
        items.append(dep(T, 'intersight.raw', 'CPU: peak utilization in window', 'intersight.cpu.util.max',
                         '$.cpu_util_max', units='%', tags=tag('cpu')))
    return items


def temperature_margin_items(T, tag, with_degraded):
    # Cisco "Supported Metrics", hw-temperature: limit_high_critical is reported by FI,
    # imm-blade-mqtt and imm-ism-rack-mqtt; limit_high_degraded by the two latter only.
    items = [dep(T, 'intersight.raw', 'Temperature: smallest margin to critical', 'intersight.temp.margin',
                 '$.temp_margin_min', units='°C', tags=tag('thermal'),
                 triggers=[trig(T, 'tm', 'max(/$T/intersight.temp.margin,15m)<{$INTERSIGHT.TEMP.MARGIN.WARN}',
                                'Intersight: a sensor is within {$INTERSIGHT.TEMP.MARGIN.WARN}°C of its critical threshold',
                                'HIGH', 'Margin = hw.temperature.limit_high_critical - hw.temperature, per sensor.')])]
    if with_degraded:
        items.append(dep(T, 'intersight.raw', 'Temperature: smallest margin to non-critical threshold',
                         'intersight.temp.margin.degraded', '$.temp_margin_degraded_min', units='°C',
                         tags=tag('thermal'),
                         triggers=[trig(T, 'tdeg', 'max(/$T/intersight.temp.margin.degraded,15m)<0',
                                        'Intersight: a sensor is above its non-critical temperature threshold',
                                        'WARNING', 'hw.temperature above hw.temperature.limit_high_degraded '
                                        '(upper non critical limit) for 15m, on at least one sensor.')]))
    return items


def fan_margin_items(T, tag):
    # Cisco "Supported Metrics", hw-fan: limit_low_critical is reported by
    # imm-chassis-mqtt-primary/secondary and imm-ism-rack-mqtt.
    return [dep(T, 'intersight.raw', 'Fans: smallest margin to lower critical speed', 'intersight.fan.margin',
                '$.fan_margin_min', units='!rpm', tags=tag('fans'),
                triggers=[trig(T, 'fan', 'max(/$T/intersight.fan.margin,15m)<0',
                               'Intersight: a fan is below its lower critical speed', 'AVERAGE',
                               'hw.fan.speed below hw.fan.speed.limit_low_critical for 15m, on at least one fan.')])]


# Description of the trigger on intersight.power.state = 2 (sources: see buildServerDevice).
POWER_STATE_OTHER_DESCRIPTION = (
    'Intersight returned an OperPowerState that is neither "on" nor "off" (value 2, "Other"). Only these '
    'two values have been seen, and the Intersight SDK sets no list of values: "The actual power state of '
    'the server." (CiscoDevNet/intersight-python, compute_physical_summary_all_of.py). Check the power state '
    'of the server in Intersight. The problem closes by itself when the value is "on" or "off" again.')


def server_extra(T, tag):
    # ECC: blades and racks. CPU: hw.cpu (imm-blade-mqtt, imm-ism-rack-mqtt).
    return (ecc_items(T, tag) + cpu_items(T, tag, True) + temperature_margin_items(T, tag, True)
            + fan_margin_items(T, tag)) + [
        dep(T, 'intersight.raw', 'Firmware (CIMC)', 'intersight.firmware', '$.firmware', 'CHAR',
            tags=tag('inventory'), hb='1d', inv='SOFTWARE', history='30d',
            triggers=[trig(T, 'fw', 'change(/$T/intersight.firmware)=1',
                           'Intersight: firmware changed to {ITEM.LASTVALUE1}', 'INFO', manual=True)]),
        dep(T, 'intersight.raw', 'Management IP', 'intersight.mgmt.ip', '$.mgmt_ip', 'CHAR',
            tags=tag('inventory'), hb='1d', inv='OOB_IP', history='7d'),
        dep(T, 'intersight.raw', 'Power state', 'intersight.power.state', '$.power_state', 'UNSIGNED',
            tags=tag('power'), vmap='Power state',
            triggers=[trig(T, 'off', 'last(/$T/intersight.power.state)=0', 'Intersight: server is powered off',
                           'AVERAGE', 'Use a maintenance period for planned shutdowns.', manual=True),
                      # Exclusive with "powered off" (0 vs 2): no dependency. Closes by itself on 0 or 1.
                      trig(T, 'power.other', 'last(/$T/intersight.power.state)=2',
                           'Intersight: unexpected power state reported', 'WARNING',
                           POWER_STATE_OTHER_DESCRIPTION)]),
    ]


def chassis_extra(T, tag):
    return fan_margin_items(T, tag) + [dep(T, 'intersight.raw', 'Operational state', 'intersight.oper.state', '$.oper_state', 'CHAR',
                tags=tag('health'), hb='1d', history='7d')]


def fi_extra(T, tag):
    # system.cpu and system.memory: Fabric Interconnects (and imm-edge-cmc).
    return cpu_items(T, tag, False) + temperature_margin_items(T, tag, False) + [
        dep(T, 'intersight.raw', 'Memory: utilization', 'intersight.mem.util', '$.mem_util', units='%',
            tags=tag('memory'),
            triggers=[trig(T, 'mem', 'min(/$T/intersight.mem.util,30m)>{$INTERSIGHT.MEM.UTIL.WARN}',
                           'Intersight: memory utilization above {$INTERSIGHT.MEM.UTIL.WARN}% for 30m', 'WARNING')]),
        dep(T, 'intersight.raw', 'Firmware', 'intersight.firmware', '$.firmware', 'CHAR', tags=tag('inventory'),
            hb='1d', inv='SOFTWARE', history='30d',
            triggers=[trig(T, 'fw', 'change(/$T/intersight.firmware)=1',
                           'Intersight: firmware changed to {ITEM.LASTVALUE1}', 'INFO', manual=True)]),
        dep(T, 'intersight.raw', 'Management IP', 'intersight.mgmt.ip', '$.mgmt_ip', 'CHAR',
            tags=tag('inventory'), hb='1d', inv='OOB_IP', history='7d'),
    ]


# ------------------------------------------------------------------ parent template
def parent(script):
    T = PARENT
    tag = lambda c: [{'tag': 'component', 'value': c}]
    M = 'intersight.collect'
    params = [('auth', '{$INTERSIGHT.AUTH}'), ('client_id', '{$INTERSIGHT.CLIENT_ID}'),
              ('client_secret', '{$INTERSIGHT.CLIENT_SECRET}'), ('key_id', '{$INTERSIGHT.KEY_ID}'), ('private_key', '{$INTERSIGHT.SECRET}'),
              ('api_host', '{$INTERSIGHT.API.HOST}'), ('window', '{$INTERSIGHT.WINDOW}'),
              ('datasource', '{$INTERSIGHT.DATASOURCE}'),
              ('network_datasource', '{$INTERSIGHT.DATASOURCE.NETWORK}'), ('component_dim', '{$INTERSIGHT.COMPONENT.DIM}'),
              ('flat_servers', '{$INTERSIGHT.FLAT.SERVERS}'),
              ('percent_scale', '{$INTERSIGHT.PERCENT.SCALE}'),
              ('alarm_cleared_window', '{$INTERSIGHT.ALARM.CLEARED.WINDOW}'), ('zbx_url', '{$ZABBIX.API.URL}'),
              ('zbx_token', '{$ZABBIX.API.TOKEN}')]
    items = [{
        'uuid': uid(T, M), 'name': 'Intersight collector', 'type': 'SCRIPT', 'key': M, 'delay': '5m',
        'history': '0', 'value_type': 'TEXT', 'trends': '0', 'timeout': '120s',
        'params': Lit(script), 'parameters': [{'name': n, 'value': v} for n, v in params],
        'description': 'Inventory + telemetry from Intersight, pushes per-device JSON to discovered hosts. '
                       'History disabled on purpose (large JSON); use the item Test button to debug.',
        'tags': tag('raw'),
    }]
    items += [
        dep(T, M, 'API: calls per run', 'intersight.api.calls', '$.api.calls', 'UNSIGNED', tags=tag('health'),
            triggers=[trig(T, 'nd', 'nodata(/$T/intersight.api.calls,20m)=1',
                           'Intersight: collector has not returned data for 20m', 'HIGH',
                           'The script failed entirely: check key, secret, API host, network egress.')]),
        dep(T, M, 'API: errors per run', 'intersight.api.errors', '$.api.errors.length()', 'UNSIGNED',
            tags=tag('health'),
            triggers=[trig(T, 'er', 'min(/$T/intersight.api.errors,#3)>0',
                           'Intersight: collector errors for 3 runs', 'WARNING',
                           'See item "API: last errors" for details.')]),
        {'uuid': uid(T, 'errtxt'), 'name': 'API: last errors', 'type': 'DEPENDENT',
         'key': 'intersight.api.errors.text', 'value_type': 'TEXT', 'trends': '0', 'history': '7d',
         'master_item': {'key': M},
         'preprocessing': [{'type': 'JAVASCRIPT', 'parameters': [
             "var e = JSON.parse(value).api.errors; return e.length ? e.join('\\n') : 'none';"]},
             {'type': 'DISCARD_UNCHANGED_HEARTBEAT', 'parameters': ['1h']}],
         'tags': tag('health')},
        # Keys renamed when the unit went from ms to s (was intersight.api.duration / .sign):
        # a new series, so the old ms history is never read as seconds.
        dep(T, M, 'API: run duration', 'intersight.api.run.time', '$.api.duration_s', units='s',
            tags=tag('health'),
            triggers=[trig(T, 'slow', 'min(/$T/intersight.api.run.time,#3)>90',
                           'Intersight: collector close to its 120s timeout', 'WARNING',
                           'Check "API: signing time" (ECDSA in pure JS) and the Intersight API latency.')]),
        dep(T, M, 'API: signing time (hs2019)', 'intersight.api.sign.time', '$.api.sign_s', units='s',
            tags=tag('health')),
        # Size, in UTF-8 bytes, of the largest JSON pushed in this run, and the Moid of its device
        # (host intersight-<Moid>): information on the size of the pushed values, no trigger.
        # Both items discard a missing value (push disabled, no device).
        dep(T, M, 'API: largest pushed value', 'intersight.api.push.max.bytes', '$.api.max_push_bytes', 'UNSIGNED',
            units='B', tags=tag('health')),
        dep(T, M, 'API: device of the largest pushed value', 'intersight.api.push.max.moid', '$.api.max_push_moid',
            'CHAR', tags=tag('health')),
        dep(T, M, 'Push: values accepted', 'intersight.push.sent', '$.push.sent', 'UNSIGNED', tags=tag('health')),
        dep(T, M, 'Push: values rejected', 'intersight.push.failed', '$.push.failed', 'UNSIGNED',
            tags=tag('health'),
            triggers=[trig(T, 'pf', 'min(/$T/intersight.push.failed,#3)>0',
                           'Intersight: history.push rejected values for 3 runs', 'WARNING',
                           'Normal for one run after new devices are discovered. Persistent: check the API token '
                           'permissions and the Allowed hosts of trapper items.')]),
        dep(T, M, 'Count: servers', 'intersight.count.servers', '$.counts.servers', 'UNSIGNED', tags=tag('inventory')),
        dep(T, M, 'Count: chassis', 'intersight.count.chassis', '$.counts.chassis', 'UNSIGNED', tags=tag('inventory')),
        dep(T, M, 'Count: fabric interconnects', 'intersight.count.fi', '$.counts.fi', 'UNSIGNED',
            tags=tag('inventory')),
        dep(T, M, 'Alarms (unacknowledged): critical', 'intersight.alarms.total.critical', '$.alarms.critical',
            'UNSIGNED', tags=tag('alarms')),
        dep(T, M, 'Alarms (unacknowledged): warning', 'intersight.alarms.total.warning', '$.alarms.warning',
            'UNSIGNED', tags=tag('alarms')),
        dep(T, M, 'Alarms (unacknowledged): info', 'intersight.alarms.total.info', '$.alarms.info',
            'UNSIGNED', tags=tag('alarms')),
    ]
    # Totals per class
    for cls in ('Servers', 'Chassis', 'FI'):
        g = 'Intersight/' + cls
        k = 'intersight.total.%s[' + cls + ']'
        items += [
            calc(T, cls + ': total power', k % 'power',
                 'sum(last_foreach(/*/intersight.power?[group="%s"]))' % g, 'W', tags=tag('aggregate')),
            # energy.24h / co2.24h: renamed when the unit went from kWh / kg to Wh / g (new
            # series, no mixed history). Cost keeps its key: still EUR.
            calc(T, cls + ': energy last 24h', k % 'energy.24h',
                 'sum(last_foreach(/*/intersight.energy.24h?[group="%s"]))' % g, 'Wh', '1h',
                 tags=tag('aggregate')),
            # Energy is in Wh and both macros are per kWh, hence the /1000.
            calc(T, cls + ': cost last 24h', k % 'cost',
                 'last(//%s)*{$INTERSIGHT.ENERGY.PRICE}/1000' % (k % 'energy.24h'), '!EUR', '1h',
                 tags=tag('aggregate')),
            calc(T, cls + ': CO2 last 24h', k % 'co2.24h',
                 'last(//%s)*{$INTERSIGHT.CO2.G.KWH}/1000' % (k % 'energy.24h'), 'g', '1h',
                 tags=tag('aggregate')),
        ]

    def lldrule(key, name, path, cls_group, tpl, cls):
        return {
            'uuid': uid(T, key), 'name': name, 'type': 'DEPENDENT', 'key': key, 'master_item': {'key': M},
            **HOST_LLD_LIFETIME,
            'lld_macro_paths': [{'lld_macro': '{#MOID}', 'path': '$.moid'},
                                {'lld_macro': '{#NAME}', 'path': '$.display'},
                                {'lld_macro': '{#MODEL}', 'path': '$.model'},
                                # Intersight FQDN (api_host); in the LLD rows only, not pushed.
                                {'lld_macro': '{#APPLIANCE}', 'path': '$.appliance'}],
            # No list (its inventory request failed): discard, so that no host is marked as lost.
            'preprocessing': [{'type': 'JSONPATH', 'parameters': [path], 'error_handler': 'DISCARD_VALUE'}],
            'host_prototypes': [{
                'uuid': uid(T, key, 'hp'), 'host': 'intersight-{#MOID}', 'name': '{#NAME}',
                'inventory_mode': 'AUTOMATIC',
                'group_links': [{'group': {'name': 'Intersight/' + cls_group}}],
                'group_prototypes': [{'name': 'Intersight/' + cls_group + '/{#MODEL}'}],
                'templates': [{'name': tpl}],
                # LLD macros are supported in tag values (Zabbix 7.0 "Host prototypes").
                'tags': [{'tag': 'intersight.class', 'value': cls}, {'tag': 'intersight.model', 'value': '{#MODEL}'},
                         {'tag': 'intersight.appliance', 'value': '{#APPLIANCE}'}],
            }],
        }

    disc = [
        lldrule('intersight.servers.discovery', 'Servers discovery', '$.servers', 'Servers', TSRV, 'server'),
        lldrule('intersight.chassis.discovery', 'Chassis discovery', '$.chassis', 'Chassis', TCHA, 'chassis'),
        lldrule('intersight.fi.discovery', 'Fabric Interconnects discovery', '$.fis', 'FI', TFI, 'fi'),
    ]
    G = '{#GROUP}'
    mk = lambda f: 'intersight.model.%s[{#CLASS},{#MODEL}]' % f
    pw = '/*/intersight.power?[group="%s"]' % G
    model_items = [
        calc(T, '{#CLASS} {#MODEL}: power sum', mk('power.sum'), 'sum(last_foreach(%s))' % pw, 'W'),
        calc(T, '{#CLASS} {#MODEL}: power average', mk('power.avg'), 'avg(last_foreach(%s))' % pw, 'W'),
        calc(T, '{#CLASS} {#MODEL}: power min', mk('power.min'), 'min(last_foreach(%s))' % pw, 'W'),
        calc(T, '{#CLASS} {#MODEL}: power max', mk('power.max'), 'max(last_foreach(%s))' % pw, 'W'),
        # Counted on intersight.model, not on power: Intersight has no power value for some
        # devices (seen on some chassis and servers in the Intersight UI; cause unknown; other
        # device types not checked), while the collector always sets model ('unknown' when
        # Intersight has none). count() without operator counts the values whatever their
        # type, so a CHAR item works (Zabbix 7.0 source, eval_execute_function_count).
        calc(T, '{#CLASS} {#MODEL}: device count', mk('count'),
             'count(last_foreach(/*/intersight.model?[group="%s"]))' % G),
        # Renamed with the unit change (see the totals above); cost keeps its key.
        calc(T, '{#CLASS} {#MODEL}: energy last 24h', mk('energy.24h'),
             'sum(last_foreach(/*/intersight.energy.24h?[group="%s"]))' % G, 'Wh', '1h'),
        # Energy in Wh, macros per kWh: /1000 (cost in EUR, CO2 in g).
        calc(T, '{#CLASS} {#MODEL}: cost last 24h', mk('cost'),
             'last(//%s)*{$INTERSIGHT.ENERGY.PRICE}/1000' % mk('energy.24h'), '!EUR', '1h'),
        calc(T, '{#CLASS} {#MODEL}: CO2 last 24h', mk('co2.24h'),
             'last(//%s)*{$INTERSIGHT.CO2.G.KWH}/1000' % mk('energy.24h'), 'g', '1h'),
        calc(T, '{#CLASS} {#MODEL}: hottest sensor', mk('temp.max'),
             'max(last_foreach(/*/intersight.temp.max?[group="%s"]))' % G, '°C'),
    ]
    for it in model_items:
        it['uuid'] = uid(T, 'proto', it['key'])
        it['tags'] = [{'tag': 'component', 'value': 'aggregate'}, {'tag': 'class', 'value': '{#CLASS}'},
                      {'tag': 'model', 'value': '{#MODEL}'}]
    disc.append({
        'uuid': uid(T, 'models'), 'name': 'Models discovery (aggregates per type)', 'type': 'DEPENDENT',
        'key': 'intersight.models.discovery', 'master_item': {'key': M}, **HOST_LLD_LIFETIME,
        'lld_macro_paths': [{'lld_macro': '{#CLASS}', 'path': '$.class'},
                            {'lld_macro': '{#MODEL}', 'path': '$.model'},
                            {'lld_macro': '{#GROUP}', 'path': '$.group'}],
        # No list (an inventory request failed, list incomplete): discard the value.
        'preprocessing': [{'type': 'JSONPATH', 'parameters': ['$.models'], 'error_handler': 'DISCARD_VALUE'}],
        'item_prototypes': model_items,
    })
    disc.append(alarm_discovery(T, M, '$.platform_alarms'))
    return {
        'uuid': uid(T), 'template': T, 'name': T,
        'description': 'Cisco Intersight (SaaS or appliance). Auth: API key v3 hs2019 (default), API key v2 rsa, or OAuth2. '
                       'Creates one host per server / chassis / Fabric Interconnect and feeds them with history.push. '
                       'Requires Zabbix 7.0+.',
        'vendor': {'name': 'cweiland', 'version': '7.0-7'},
        'groups': [{'name': TGROUP}],
        'items': items,
        'discovery_rules': disc,
        'tags': [{'tag': 'class', 'value': 'hardware'}, {'tag': 'target', 'value': 'cisco-intersight'}],
        'macros': [
            macro('{$INTERSIGHT.API.HOST}', 'intersight.com', 'Intersight FQDN (SaaS region or appliance).'),
            macro('{$INTERSIGHT.AUTH}', 'hs2019', 'hs2019 = API key v3 (EC P-256, ECDSA in pure JS). '
                  'rsa = API key v2. oauth = OAuth2 client credentials.'),
            macro('{$INTERSIGHT.CLIENT_ID}', '', 'OAuth2 client ID (app registration with client_credentials grant).'),
            macro('{$INTERSIGHT.CLIENT_SECRET}', '', 'OAuth2 client secret.', True),
            macro('{$INTERSIGHT.KEY_ID}', '', 'API key ID (hs2019 or rsa).'),
            macro('{$INTERSIGHT.SECRET}', '', 'Private key (EC for hs2019, RSA for rsa): full PEM with literal \\n, or base64 body on one line.', True),
            macro('{$INTERSIGHT.WINDOW}', '10', 'Telemetry window in minutes. Default for the Advantage tier (collection every '
                  'minute). Essentials and UMM collect every 10 minutes: set 30.'),
            macro('{$INTERSIGHT.DATASOURCE}', 'PhysicalEntities',
                  'Druid dataSource of hw.host, hw.temperature, hw.fan, hw.power_supply (Cisco doc).'),
            macro('{$INTERSIGHT.DATASOURCE.NETWORK}', 'NetworkInterfaces',
                  'Druid dataSource of hw.network (Cisco doc).'),
            macro('{$INTERSIGHT.COMPONENT.DIM}', 'name',
                  'Druid attribute naming a PSU / sensor / port (Cisco doc: name).'),
            macro('{$INTERSIGHT.PERCENT.SCALE}', '100',
                  'Multiplier turning raw utilizations into %. Intersight stores them as 0-1 ratios (checked in the '
                  'raw data), although its doc says "%". Set 1 only if a future version returns 0-100.'),
            macro('{$INTERSIGHT.FLAT.SERVERS}', '1',
                  '1 = all servers discovered here. 0 = blades discovered under their chassis (Zabbix 7.4 nested).'),
            macro('{$ZABBIX.API.URL}', 'https://zabbix.example.com/api_jsonrpc.php',
                  'Zabbix API URL used by history.push.'),
            macro('{$ZABBIX.API.TOKEN}', '', 'API token of a dedicated user with read access to Intersight/* groups.',
                  True),
            macro('{$INTERSIGHT.ENERGY.PRICE}', '0', 'Electricity price per kWh. To fill in.'),
            macro('{$INTERSIGHT.CO2.G.KWH}', '0', 'Grid carbon intensity in gCO2/kWh. To fill in.'),
            macro('{$INTERSIGHT.ALARM.CLEARED.WINDOW}', '1d',
                  'Cleared alarms younger than this are still read, so that their problem closes.'),
        ] + host_lld_macros() + alarm_macros(),
        'valuemaps': alarm_valuemaps(T),
    }


# ------------------------------------------------------------------ Zabbix 7.0 export order
# The import preview of Zabbix 7.0 compares the export of the existing template with the imported
# file (ui/include/classes/import/CConfigurationImportcompare.php, branch release/7.0 of
# zabbix/zabbix). Entities with a UUID are matched by UUID, so their order does not matter. A
# matched entity is compared with != on PHP arrays (compareArrayByUniqueness): a list without
# UUID in another order is enough to mark it "Updated". So these lists are written in the order
# of the export (ui/include/classes/export/CConfigurationExportBuilder.php):
# - formatTags(): CArrayHelper::sort($tags, ['tag', 'value']);
# - formatLldMacroPaths(): on lld_macro; formatLldOverrides(): on step;
# - formatItemParameters(), formatGroups(), formatGroupLinks(), formatGroupPrototypes(): on name;
# - formatTemplateLinkage(): on the template host (written as name);
# - formatMacros(): order_macros($macros, 'macro') (ui/include/func.inc.php: natcasesort on the
#   macro name without '{$' and '}').
# CArrayHelper::sort() (ui/include/classes/helpers/CArrayHelper.php) compares with strnatcasecmp(),
# a missing field first; natcasesort() uses the same comparison: strnatcmp_ex() with case folding
# (php/php-src, ext/standard/strnatcmp.c). Not sorted: preprocessing (the export keeps the order of
# the steps, which is the processing order), lists of entities with a UUID, value map mappings and
# LLD filter conditions (export order not verified). tools/validate_template.py checks the result
# with its own implementation of the comparison.
def natural_case_compare(first, second):
    """strnatcmp_ex(..., case-insensitive) of PHP on the UTF-8 bytes: -1, 0 or 1.

    Runs of digits compare as numbers (left-aligned when one starts with 0), whitespace is
    skipped, other bytes compare one by one after toupper() of the C locale (a-z only).
    """
    a, b = first.encode('utf-8'), second.encode('utf-8')
    if len(a) == 0 or len(b) == 0:
        return 0 if len(a) == len(b) else (1 if len(a) > len(b) else -1)
    digit = lambda c: 48 <= c <= 57
    space = lambda c: c in b' \t\n\v\f\r'
    upper = lambda c: c - 32 if 97 <= c <= 122 else c
    at = lambda s, i: s[i] if i < len(s) else 0      # NUL terminator past the end, as in C
    i = j = 0
    while a[i] == 48 and i + 1 < len(a) and digit(a[i + 1]):
        i += 1
    while b[j] == 48 and j + 1 < len(b) and digit(b[j + 1]):
        j += 1
    while True:
        while space(at(a, i)):
            i += 1
        while space(at(b, j)):
            j += 1
        ca, cb = at(a, i), at(b, j)
        if digit(ca) and digit(cb):
            fractional = ca == 48 or cb == 48       # compare_left() if True, else compare_right()
            bias = 0
            while True:
                end_a, end_b = i >= len(a) or not digit(a[i]), j >= len(b) or not digit(b[j])
                if end_a or end_b:
                    result = bias if end_a and end_b else (-1 if end_a else 1)
                    break
                if a[i] != b[j]:
                    if fractional:
                        result = -1 if a[i] < b[j] else 1
                        break
                    bias = bias or (-1 if a[i] < b[j] else 1)
                i, j = i + 1, j + 1
            if result != 0:
                return result
            if i == len(a) and j == len(b):
                return 0
            if i == len(a):
                return -1
            if j == len(b):
                return 1
            ca, cb = a[i], b[j]
        ca, cb = upper(ca), upper(cb)
        if ca != cb:
            return -1 if ca < cb else 1
        i, j = i + 1, j + 1
        if i >= len(a) and j >= len(b):
            return 0
        if i >= len(a):
            return -1
        if j >= len(b):
            return 1


def sort_like_export(entries, *fields):
    """Sorts a list in place like CArrayHelper::sort($entries, fields): stable, a missing field first.

    Each field is a function returning the sort value of an entry (None when missing).
    """
    def compare(x, y):
        for field in fields:
            vx, vy = field(x), field(y)
            if vx is None or vy is None:
                result = (vx is not None) - (vy is not None)
            else:
                result = natural_case_compare(str(vx), str(vy))
            if result != 0:
                return result
        return 0
    entries.sort(key=functools.cmp_to_key(compare))   # list.sort() is stable


def sort_export_lists(template):
    """Writes the lists without UUID of one template in the order of the Zabbix 7.0 export."""
    by = lambda name: (lambda entry: entry.get(name))
    macro_name = lambda macro: macro['macro'][2:-1]      # order_macros(): without '{$' and '}'

    def tags_and_parameters(element):
        sort_like_export(element.get('tags', []), by('tag'), by('value'))
        sort_like_export(element.get('parameters', []), by('name'))

    sort_like_export(template.get('groups', []), by('name'))
    sort_like_export(template.get('macros', []), macro_name)
    sort_like_export(template.get('tags', []), by('tag'), by('value'))
    sort_like_export(template.get('templates', []), by('name'))
    for item in template.get('items', []):
        tags_and_parameters(item)
        for trigger in item.get('triggers', []):
            tags_and_parameters(trigger)
    for rule in template.get('discovery_rules', []):
        sort_like_export(rule.get('lld_macro_paths', []), by('lld_macro'))
        sort_like_export(rule.get('overrides', []), by('step'))
        sort_like_export(rule.get('parameters', []), by('name'))
        for prototype in rule.get('item_prototypes', []):
            tags_and_parameters(prototype)
            for trigger in prototype.get('trigger_prototypes', []):
                tags_and_parameters(trigger)
        for trigger in rule.get('trigger_prototypes', []):
            tags_and_parameters(trigger)
        for host in rule.get('host_prototypes', []):
            sort_like_export(host.get('group_links', []), lambda link: link['group'].get('name'))
            sort_like_export(host.get('group_prototypes', []), by('name'))
            sort_like_export(host.get('templates', []), by('name'))
            sort_like_export(host.get('tags', []), by('tag'), by('value'))
            sort_like_export(host.get('macros', []), macro_name)


# ------------------------------------------------------------------ Zabbix 7.0 export form
# Besides the order of the lists, the import preview finds differences in the form of each
# entity, so the template is written as the Zabbix 7.0 export writes it. Sources: branch
# release/7.0 of zabbix/zabbix, commit a988325fef4cbdcce4a4cc8f2a7eaa0bc6a91184. The preview
# reports a change for the placement of trigger prototypes and for fields written at their default
# (the file is not completed: CImportDataAdapter::getData() returns it as read). Neither the field
# order nor the XML_IGNORE_TAG fields make it report a change: CImportDataNormalizer::convert()
# removes XML_IGNORE_TAG fields such as delay '0' on both sides before the comparison, and PHP !=
# on arrays ignores key order (PHP manual, "Array Operators"). The field order is still shown: for
# an entity reported as changed, the preview window writes its fields as YAML
# (CControllerPopupImportCompare.php, objectToRows(), convertToYaml()), so a file in the export
# order is displayed in the same order as the existing template. Both are written like the export.
# - ui/include/classes/export/CConfigurationExportBuilder.php, formatDiscoveryRules(): a trigger
#   prototype on exactly one item is written under that item prototype (trigger_prototypes), not
#   under the rule.
# - Same file, build() and buildArrayRow(): fields are written in the order of the schema rules;
#   an XML_MULTIPLE rule is replaced by its first matching "if" (or its "else"); an XML_IGNORE_TAG
#   field with export_default is written with that value; a field that is not required, without
#   export_always and equal to its default ("==" in PHP) is not written; an empty array that is not
#   required is not written.
# - Schema: ui/include/classes/import/validators/C70XmlValidator.php, getSchema(), with the
#   constants of ui/include/classes/xml/CXmlConstantValue.php and CXmlConstantName.php. The three
#   files are copied, unmodified, in tools/zabbix_schema/ (SOURCE.md) and read here as text: no
#   PHP is run. tools/validate_template.py checks the result with its own reader of the schema.
# The values of CXmlConstantValue are PHP constants defined elsewhere in Zabbix (not copied), so
# they are compared by constant name: the template holds the names of CXmlConstantName, which the
# "in" maps of the schema give for each CXmlConstantValue. A construct this reader does not
# evaluate (closure, callback, ex_rules, ex_default) stops the generation if a field of the template
# needs it: never guessed.
ZABBIX_SCHEMA_DIR = os.path.join(ROOT, 'tools', 'zabbix_schema')


class PhpUnevaluated:
    """A PHP expression not evaluated by this reader (closure, callback, other class constant)."""
    def __init__(self, text):
        self.text = text


class PhpValueConstant:
    """CXmlConstantValue::NAME, kept by name (its value is a Zabbix constant not copied here)."""
    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return isinstance(other, PhpValueConstant) and other.name == self.name

    def __hash__(self):
        return hash(('CXmlConstantValue', self.name))

    def __repr__(self):
        return 'CXmlConstantValue::' + self.name


PHP_TOKEN = re.compile(r"""
    (?P<skip>\s+|//[^\n]*|/\*.*?\*/)
  | (?P<string>'(?:[^'\\]|\\.)*')
  | (?P<number>\d+)
  | (?P<operator>=>|::|->|!=|==|[\[\](),|+;:=])
  | (?P<name>\$?[A-Za-z_][A-Za-z0-9_]*)
""", re.S | re.X)


def php_tokens(text):
    tokens, position = [], 0
    while position < len(text):
        match = PHP_TOKEN.match(text, position)
        if not match:
            raise SystemExit('Zabbix schema: unexpected PHP text at %r' % text[position:position + 40])
        if match.lastgroup != 'skip':
            tokens.append((match.lastgroup, match.group()))
        position = match.end()
    return tokens


class PhpSchemaReader:
    """Evaluates the PHP array literals of C70XmlValidator.php (subset used by getSchema())."""

    def __init__(self):
        read = lambda name: open(os.path.join(ZABBIX_SCHEMA_DIR, name), encoding='utf-8').read()
        self.names = dict(re.findall(r"^\s*const (\w+) = '([^']*)';", read('CXmlConstantName.php'), re.M))
        validator = read('C70XmlValidator.php')
        self.property_text = dict(re.findall(r'^\tprivate \$(\w+) = (\[.*?^\t\]);', validator, re.M | re.S))
        self.properties = {}
        # Body of getSchema(): from "return " to the closing brace of the method (one tab).
        schema_start = validator.index('public function getSchema() {')
        schema_end = validator.index('\n\t}\n', schema_start)
        self.schema = self.evaluate(validator[validator.index('return ', schema_start) + len('return '):schema_end])

    def evaluate(self, text):
        self.tokens, self.position = php_tokens(text), 0
        return self.expression()

    def property(self, name):
        if name not in self.properties:
            saved = self.tokens, self.position
            self.properties[name] = self.evaluate(self.property_text[name])
            self.tokens, self.position = saved
        return self.properties[name]

    def peek(self):
        return self.tokens[self.position][1] if self.position < len(self.tokens) else None

    def take(self, expected=None):
        kind, text = self.tokens[self.position]
        if expected is not None and text != expected:
            raise SystemExit('Zabbix schema: expected %r, found %r' % (expected, text))
        self.position += 1
        return kind, text

    def expression(self):
        value = self.term()
        while self.peek() in ('|', '+'):
            operator = self.take()[1]
            right = self.term()
            if operator == '|' and isinstance(value, frozenset) and isinstance(right, frozenset):
                value = value | right
            elif operator == '+' and isinstance(value, dict) and isinstance(right, dict):
                # PHP array union: every key of the left array, then the new keys of the right one.
                value = dict(value)
                for key, element in right.items():
                    value.setdefault(key, element)
            else:
                value = PhpUnevaluated(operator)
        return value

    def skip_until_end_of_value(self, start_text):
        depth = 0
        while not (depth == 0 and self.peek() in (',', ']', ';')):
            text = self.take()[1]
            depth += text in ('(', '[')
            depth -= text in (')', ']')
        return PhpUnevaluated(start_text)

    def term(self):
        kind, text = self.take()
        if text == '[':
            return self.array()
        if kind == 'string':
            return re.sub(r"\\([\\'])", r'\1', text[1:-1])
        if kind == 'number':
            return int(text)
        if text in ('static', 'fn'):
            return self.skip_until_end_of_value(text)
        if text == '$this' and self.peek() == '->':
            self.take()
            value = self.property(self.take()[1])
            while self.peek() == '[':
                self.take()
                index = self.expression()
                self.take(']')
                value = value[index] if isinstance(value, dict) else PhpUnevaluated('index')
            return value
        if kind == 'name' and self.peek() == '::':
            self.take()
            constant = self.take()[1]
            if text == 'CXmlConstantValue':
                return PhpValueConstant(constant)
            if text == 'CXmlConstantName':
                return self.names[constant]
            return PhpUnevaluated(text + '::' + constant)
        if kind == 'name' and self.peek() == '(':
            self.take()
            arguments = []
            while self.peek() != ')':
                arguments.append(self.expression())
                if self.peek() == ',':
                    self.take()
            self.take(')')
            if any(not isinstance(argument, dict) for argument in arguments):
                return PhpUnevaluated(text)
            if text == 'array_flip' and len(arguments) == 1:
                return {value: key for key, value in arguments[0].items()}
            if text == 'array_diff_key' and len(arguments) == 2:
                return {key: value for key, value in arguments[0].items() if key not in arguments[1]}
            return PhpUnevaluated(text)
        if text in ('true', 'false'):
            return text == 'true'
        if text.startswith('XML_'):
            return frozenset([text])
        return PhpUnevaluated(text)

    def array(self, positional_as_list=False):
        """A PHP array literal as a dict; as a list when positional_as_list and no key is explicit."""
        result, next_index, explicit_keys = {}, 0, False
        while self.peek() != ']':
            first = self.expression()
            if self.peek() == '=>':
                self.take()
                explicit_keys = True
                if first == 'export_default' and self.peek() == '[':
                    # export_default is written as is by the export: ['parameter'] is a YAML list
                    # (C70XmlValidator.php, "else" branch of the "parameters" rule of a step).
                    self.take()
                    key, value = first, self.array(positional_as_list=True)
                    if self.peek() in ('|', '+'):
                        raise SystemExit('Zabbix schema: export_default array combined with %r' % self.peek())
                else:
                    key, value = first, self.expression()
            else:
                key, value = next_index, first
            if isinstance(key, int):
                next_index = max(next_index, key + 1)
            result[key] = value
            if self.peek() == ',':
                self.take()
        self.take(']')
        return list(result.values()) if positional_as_list and not explicit_keys else result


def php_loose_equal(first, second):
    """PHP 8 "==" on two strings: numeric strings compare as numbers, other strings as text."""
    numeric = re.compile(r'[ \t\n\r\v\f]*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?[ \t\n\r\v\f]*\Z')
    if numeric.match(first) and numeric.match(second):
        return float(first) == float(second)
    return first == second


def rule_flags(rule):
    flags = rule['type']
    return frozenset() if flags == 0 else flags


class ExportForm:
    """Writes one template as CConfigurationExportBuilder::build() writes it (see above)."""

    def __init__(self, reader):
        self.template_rules = reader.schema['rules']['templates']['rules']['template']['rules']

    def fail(self, where, message):
        raise SystemExit('Zabbix 7.0 export form, %s: %s' % (where, message))

    def matching_rule(self, rule, row, sibling_rules, where, depth=0):
        """Follows XML_MULTIPLE rules as build() does (first "if" that matches, else "else")."""
        while 'XML_MULTIPLE' in rule_flags(rule):
            for candidate in rule['rules'].values():
                if 'else' in candidate or self.condition_holds(candidate['if'], row, sibling_rules, where, depth):
                    break
            else:
                self.fail(where, 'no XML_MULTIPLE rule matches')
            merged = dict(candidate)
            merged['type'] = rule_flags(candidate) | (rule_flags(rule) & {'XML_REQUIRED'})
            if 'default' not in merged and 'default' in rule:
                merged['default'] = rule['default']
            rule = merged
        for unsupported in ('ex_rules', 'ex_default'):
            if unsupported in rule:
                self.fail(where, 'rule with %s, not evaluated by this reader' % unsupported)
        return rule

    def condition_holds(self, condition, row, sibling_rules, where, depth):
        if not isinstance(condition, dict) or not isinstance(condition.get('in'), dict):
            self.fail(where, 'XML_MULTIPLE condition not evaluated by this reader (%s)'
                      % getattr(condition, 'text', 'in'))
        return self.internal_value(row, condition['tag'], sibling_rules, where, depth + 1) in condition['in']

    def internal_value(self, row, field, sibling_rules, where, depth):
        """Value of a field as stored by Zabbix: the CXmlConstantValue key of its name, or its default."""
        if depth > 10:
            self.fail(where, 'XML_MULTIPLE conditions too deep')
        rule = self.matching_rule(sibling_rules[field], row, sibling_rules, where + '.' + field, depth)
        if field not in row:
            if 'default' not in rule:
                self.fail(where, 'field %s absent and without default' % field)
            return rule['default']
        if 'in' not in rule:
            return row[field]
        if not isinstance(rule['in'], dict):
            self.fail(where, 'values of field %s not evaluated by this reader' % field)
        keys = [key for key, name in rule['in'].items() if name == row[field]]
        if len(keys) != 1:
            self.fail(where, 'value %r of field %s is not one constant name of the schema' % (row[field], field))
        return keys[0]

    def equals_default(self, value, rule, row, field, sibling_rules, where):
        """buildArrayRow(): $default_value == $value, on the values stored by Zabbix."""
        default = rule.get('default')
        if 'in' in rule:
            if default is None or not isinstance(rule['in'], dict) or default not in rule['in']:
                self.fail(where, 'default of field %s not evaluated by this reader' % field)
            return self.internal_value(row, field, sibling_rules, where, 0) == default
        if default is None:
            return value == ''                      # PHP: null == '' is true, null == '0' is false
        if isinstance(default, PhpValueConstant) or not isinstance(default, (str, int)):
            self.fail(where, 'default of field %s not evaluated by this reader' % field)
        return php_loose_equal(str(default), value)

    def object(self, row, rules, where):
        if not isinstance(row, dict):
            self.fail(where, 'object expected')
        unknown = [field for field in row if field not in rules]
        if unknown:
            self.fail(where, 'fields not in the Zabbix 7.0 schema: %s' % ', '.join(unknown))
        written = {}
        for field in rules:
            field_where = '%s.%s' % (where, field)
            rule = self.matching_rule(rules[field], row, rules, field_where)
            flags = rule_flags(rule)
            if 'XML_IGNORE_TAG' in flags:
                if 'export_default' in rule:
                    if field in row and row[field] != rule['export_default']:
                        self.fail(field_where, 'ignored at import, exported as %r' % (rule['export_default'],))
                    written[field] = copy.deepcopy(rule['export_default'])
                elif 'export_always' in rule:
                    if field not in row:
                        self.fail(field_where, 'always exported, its value must be written')
                    written[field] = row[field]
                elif field in row:
                    self.fail(field_where, 'ignored at import and never exported: remove it')
                continue
            if field not in row:
                if 'XML_REQUIRED' in flags:
                    self.fail(field_where, 'required field missing')
                continue
            value = self.value(row[field], rule, row, field, rules, field_where)
            if value is not None:
                written[field] = value
        return written

    def value(self, value, rule, row, field, sibling_rules, where):
        flags = rule_flags(rule)
        required = 'XML_REQUIRED' in flags
        if 'XML_ARRAY' in flags:
            written = self.object(value, rule['rules'], where)
        elif 'XML_INDEXED_ARRAY' in flags:
            if not isinstance(value, list):
                self.fail(where, 'list expected')
            element_rule = rule['rules'][rule['prefix']]
            if 'XML_ARRAY' in rule_flags(element_rule):
                written = [self.object(element, element_rule['rules'], '%s[%d]' % (where, index))
                           for index, element in enumerate(value)]
            else:
                written = list(value)
        elif 'XML_STRING' in flags:
            if not isinstance(value, str):
                self.fail(where, 'string expected')
            if 'in' in rule and (not isinstance(rule['in'], dict) or value not in rule['in'].values()):
                self.fail(where, 'value %r is not allowed by the schema' % value)
            if not required and 'export_always' not in rule and \
                    self.equals_default(value, rule, row, field, sibling_rules, where):
                return None
            return value
        else:
            self.fail(where, 'rule type not handled by this reader')
        return written if (required or written) else None

    def template(self, template):
        return self.object(template, self.template_rules, 'template ' + template.get('template', '?'))


def function_item_keys(expression, template_name, where):
    """Item keys of the functions of a trigger expression, e.g. min(/T/key[a,b],5m) -> key[a,b]."""
    keys = []
    for host_match in re.finditer(r'\(\s*/([^/]*)/', expression):
        if host_match.group(1) != template_name:
            raise SystemExit('%s: function on another host %r' % (where, host_match.group(1)))
        position, depth, quoted = host_match.end(), 0, False
        while position < len(expression):
            character = expression[position]
            if quoted:
                if character == '\\':
                    position += 1
                elif character == '"':
                    quoted = False
            elif character == '"' and depth > 0:
                quoted = True
            elif character == '[':
                depth += 1
            elif character == ']':
                depth -= 1
            elif depth == 0 and character in ',)':
                break
            position += 1
        keys.append(expression[host_match.end():position].strip())
    return keys


def place_single_item_trigger_prototypes(template):
    """formatDiscoveryRules(): a trigger prototype on one item goes under that item prototype."""
    for rule in template.get('discovery_rules', []):
        prototypes = {prototype['key']: prototype for prototype in rule.get('item_prototypes', [])}
        kept = []
        for trigger in rule.get('trigger_prototypes', []):
            where = '%s, trigger prototype %r' % (template['template'], trigger['name'])
            keys = set(function_item_keys(trigger['expression'] + ' ' + trigger.get('recovery_expression', ''),
                                          template['template'], where))
            if len(keys) != 1:
                kept.append(trigger)
                continue
            key = keys.pop()
            if key not in prototypes:
                raise SystemExit('%s: item %s is not a prototype of rule %s' % (where, key, rule['key']))
            prototypes[key].setdefault('trigger_prototypes', []).append(trigger)
        if kept:
            rule['trigger_prototypes'] = kept
        else:
            rule.pop('trigger_prototypes', None)


def export_form_self_test(export_form):
    """Run before the template is written; stops the generation (file not written) on failure.

    A step whose type is not in PREPROCESSING_STEP_TYPE_PARAMS (here DISCARD_UNCHANGED) takes the
    "else" branch of the "parameters" rule of C70XmlValidator.php: XML_IGNORE_TAG with
    export_default [''], which the export writes as a list of one empty string. Checked on an
    in-memory template, independently of tools/validate_template.py.
    """
    def item_with_step(parameters):
        step = {'type': 'DISCARD_UNCHANGED'}
        if parameters is not None:
            step['parameters'] = parameters
        return {'uuid': 'u', 'template': 'T', 'name': 'T', 'groups': [{'name': 'G'}],
                'items': [{'uuid': 'i', 'name': 'I', 'type': 'TRAP', 'key': 'k', 'preprocessing': [step]}]}

    expected_yaml = "- type: DISCARD_UNCHANGED\n  parameters:\n  - ''\n"
    for parameters in (None, ['']):
        steps = export_form.template(item_with_step(parameters))['items'][0]['preprocessing']
        written = yaml.dump(steps, sort_keys=False, allow_unicode=True, width=1000, default_flow_style=False)
        if written != expected_yaml:
            raise SystemExit('Generator self-test: DISCARD_UNCHANGED step with parameters %r written as %r, '
                             'expected %r' % (parameters, written, expected_yaml))
    try:
        export_form.template(item_with_step({0: ''}))
    except SystemExit:
        pass
    else:
        raise SystemExit("Generator self-test: DISCARD_UNCHANGED step with parameters {0: ''} accepted")


script = strip_comments(open(os.path.join(ROOT, 'src', 'collector.js')).read())
export = {'zabbix_export': {
    'version': '7.0',
    'template_groups': [{'uuid': uid('tg', TGROUP), 'name': TGROUP}],
    'host_groups': [{'uuid': uid('hg', 'Intersight/' + g), 'name': 'Intersight/' + g} for g in ('Servers', 'Chassis', 'FI')],
    'templates': [
        child(TSRV, 'server', 'rack and blade servers', server_extra),
        child(TCHA, 'chassis', 'chassis', chassis_extra),
        child(TFI, 'fi', 'Fabric Interconnects', fi_extra),
        parent(script),
    ],
}}
export_form = ExportForm(PhpSchemaReader())
export_form_self_test(export_form)
for index, exported_template in enumerate(export['zabbix_export']['templates']):
    place_single_item_trigger_prototypes(exported_template)
    sort_export_lists(exported_template)
    export['zabbix_export']['templates'][index] = export_form.template(exported_template)
with open(os.path.join(ROOT, 'templates', 'zbx_intersight_templates_7.0.yaml'), 'w') as f:
    yaml.dump(export, f, sort_keys=False, allow_unicode=True, width=1000, default_flow_style=False)
print('ok')
