"""Export explicitly selected local history observations as a static HTML sheet."""
from __future__ import annotations

import argparse
from collections import Counter
from html import escape
import json
from pathlib import Path
import sys

import coverwhy_history as history
from coverwhy_evidence_io import read_selected_bytes

MAX_INPUT = 8 * 1024 * 1024
MAX_SERIES = 16
MAX_TOTAL_ROWS = 5000
AUDIT = 'coverwhy-history-inventory-trend-v1'


class DashboardError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DashboardError(message)


def context(values):
    project, branch, scope, flag = values
    return tuple(history._label(v) for v in (project, branch, scope)) + (
        None if flag == '-' else history._label(flag),)


def keys(obj, expected):
    require(isinstance(obj, dict) and set(obj) == set(expected), 'invalid history object fields')


def observation(row, ctx):
    flagged = ctx[3] is not None
    names = ('project', 'branch', 'scope', 'run_id', 'commit_sha', 'observed_at',
             'ci_state', 'complete', 'reference', 'coverage', 'tests')
    if flagged:
        names += ('flag', 'omitted')
    keys(row, names)
    require(tuple(row[k] for k in ('project', 'branch', 'scope')) == ctx[:3]
            and row.get('flag') == ctx[3], 'history context does not match selected series')
    history._label(row['run_id'])
    require(history._sha(row['commit_sha']) == row['commit_sha'], 'noncanonical commit')
    history._time(row['observed_at'])
    require(row['ci_state'] in history.CI_STATES, 'invalid declared CI state')
    require(all(type(row[k]) is bool for k in ('complete', 'reference') + (('omitted',) if flagged else ())),
            'invalid declared boolean')
    for family in ('coverage', 'tests'):
        value = row[family]
        require(isinstance(value, dict), 'invalid observation')
        raw = dict(value)
        pct = raw.pop('percentage_display', None)
        checked = history._decode_family(json.dumps(raw), family)
        if family == 'coverage' and checked['state'] == 'observed':
            require(pct == history._percentage(checked['covered'], checked['measured']),
                    'inconsistent coverage percentage')
        else:
            require('percentage_display' not in value, 'unexpected percentage')
    if row.get('omitted'):
        require(row['ci_state'] == 'unknown' and not row['complete'] and not row['reference']
                and all(row[f]['state'] == 'not_collected' for f in ('coverage', 'tests')),
                'invalid intentional omission')
    if row['reference']:
        require(row['complete'] and row['ci_state'] == 'passed'
                and any(row[f]['state'] == 'observed' for f in ('coverage', 'tests'))
                and all(row[f]['state'] != 'incomplete' for f in ('coverage', 'tests')), 'invalid reference')
    return row


def identity(row):
    history._label(row['run_id'])
    require(history._sha(row['commit_sha']) == row['commit_sha'], 'noncanonical commit')
    history._time(row['observed_at'])
    return row['observed_at'], row['run_id']


def order(rows):
    ids = [identity(row) for row in rows]
    require(len(set(run for _, run in ids)) == len(ids), 'duplicate run identity in one export')
    require(ids == sorted(ids), 'history rows are not in canonical order')


def checked_delta(actual, expected):
    # Compare canonical JSON representations to distinguish bool from integer.
    require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
            'inconsistent history delta')
    return expected


def no_delta(reason):
    return {f: {'status': reason} for f in ('coverage', 'tests')}


def deltas(old, new):
    return {f: history._delta(old, new, f) for f in ('coverage', 'tests')}


def trend(doc, ctx):
    keys(doc, ('schema', 'status', 'rows', 'truncated', 'limits'))
    require(doc['schema'] == (history.FLAG_SCHEMA if ctx[3] is not None else history.SCHEMA)
            and doc['status'] == 'observations' and type(doc['truncated']) is bool,
            'unsupported trend schema or series context')
    rows = doc['rows']
    require(isinstance(rows, list) and len(rows) <= history.MAX_ROWS, 'invalid trend row count')
    require(not doc['truncated'] or bool(rows), 'empty truncated trend')
    for row in rows:
        require(isinstance(row, dict) and 'deltas' in row, 'invalid trend row')
        observation({k: v for k, v in row.items() if k != 'deltas'}, ctx)
    order(rows)
    times = Counter(r['observed_at'] for r in rows)
    # A truncated oldest timestamp group can have an omitted tied row. The
    # existing producer exposes the ambiguity but not that omitted timestamp.
    boundary = (rows[0]['observed_at'] if rows and doc['truncated'] and
                rows[0]['deltas'] == no_delta('ambiguous_time') else None)
    result = []
    for i, row in enumerate(rows):
        prev = rows[i-1] if i else None
        if any(times[r['observed_at']] > 1 or r['observed_at'] == boundary
               for r in (row, prev) if r is not None):
            expected = no_delta('ambiguous_time')
        elif prev is None:
            expected = no_delta('no_prior_in_window')
        else:
            expected = deltas(prev, row)
        result.append((row, row, 'observed record', checked_delta(row['deltas'], expected)['coverage']))
    return result, ('Truncated trend; earlier records unavailable.' if doc['truncated'] else
                    'Saved trend only; no expected-run inventory supplied.'), []


def audit(doc, ctx):
    keys(doc, ('schema', 'project', 'branch', 'scope', 'flag', 'since_inclusive', 'through_inclusive',
               'inventory_status', 'rows', 'unmatched_in_window', 'limits'))
    require(tuple(doc[k] for k in ('project', 'branch', 'scope', 'flag')) == ctx, 'audit context mismatch')
    start, end = history._time(doc['since_inclusive']), history._time(doc['through_inclusive'])
    rows, unmatched = doc['rows'], doc['unmatched_in_window']
    require(start <= end and isinstance(rows, list) and len(rows) <= history.MAX_ROWS and
            isinstance(unmatched, list) and len(unmatched) <= history.MAX_ROWS, 'invalid audit window')
    if doc['inventory_status'] == 'window_over_limit':
        require(not rows and not unmatched, 'over-limit inventory must be empty')
        return [], 'Inventory window exceeds limit; no observations available.', []
    require(bool(rows), 'empty expected inventory')
    for row in rows:
        keys(row, ('run_id', 'commit_sha', 'observed_at', 'identity_status', 'observation',
                   'prior_expected_run_id', 'deltas'))
        require(row['identity_status'] in ('matched', 'missing', 'mismatch'), 'invalid inventory state')
        if row['identity_status'] == 'matched':
            obs = observation(row['observation'], ctx)
            require(identity(obs) == identity(row) and obs['commit_sha'] == row['commit_sha'],
                    'matched observation identity discrepancy')
        else:
            require(row['observation'] is None, 'unmatched observation must not emit metrics')
    order(rows)
    require(rows[0]['observed_at'] == start and rows[-1]['observed_at'] == end, 'audit window mismatch')
    for row in unmatched:
        keys(row, ('run_id', 'commit_sha', 'observed_at'))
        identity(row)
        require(start <= row['observed_at'] <= end, 'unlisted observation outside window')
    order(unmatched)
    expected_by_run = {r['run_id']: r for r in rows}
    for row in unmatched:
        prior = expected_by_run.get(row['run_id'])
        require(prior is None or prior['identity_status'] == 'mismatch', 'contradictory unmatched observation')
    require(len({r['run_id'] for r in unmatched} | {r['run_id'] for r in rows if r['identity_status']=='matched'})
            <= history.MAX_ROWS, 'oversized actual inventory')
    actual_times = Counter(r['observed_at'] for r in unmatched)
    actual_times.update(r['observed_at'] for r in rows if r['identity_status']=='matched')
    expected_times = Counter(r['observed_at'] for r in rows)
    result = []
    for i, row in enumerate(rows):
        prev = rows[i-1] if i else None
        require(row['prior_expected_run_id'] == (prev['run_id'] if prev else None), 'audit prior identity mismatch')
        prior_time = prev['observed_at'] if prev else row['observed_at']
        when = row['observed_at']
        states = (row['identity_status'], prev['identity_status'] if prev else None)
        if any(expected_times[t]>1 or actual_times[t]>1 for t in (prior_time, when)):
            reason = 'ambiguous_time'
        elif prev is None:
            reason = 'no_prior_in_window'
        elif 'mismatch' in states:
            reason = 'run_identity_mismatch'
        elif 'missing' in states:
            reason = 'missing_expected_run'
        elif any(prior_time <= x['observed_at'] <= when for x in unmatched):
            reason = 'unlisted_or_mismatched_observation'
        else:
            reason = None
        expected = no_delta(reason) if reason else deltas(prev['observation'], row['observation'])
        result.append((row, row['observation'], row['identity_status'], checked_delta(row['deltas'], expected)['coverage']))
    matched = not unmatched and all(r['identity_status']=='matched' for r in rows)
    require(doc['inventory_status'] == ('matched' if matched else 'discrepancies'), 'inconsistent inventory status')
    return result, ('Caller-declared inventory matched record identities only.' if matched else
                    'Caller-declared inventory discrepancies; no inference of execution.'), unmatched


def load(path, ctx):
    raw = read_selected_bytes(path, MAX_INPUT)
    doc = json.loads(raw.decode('utf-8'), object_pairs_hook=history.coverwhy._reject_duplicate_json_keys,
                     parse_constant=history.coverwhy._reject_json_constant)
    require(isinstance(doc, dict) and isinstance(doc.get('limits'), list) and
            all(isinstance(x, str) for x in doc['limits']), 'invalid history export')
    if doc.get('schema') == AUDIT:
        return audit(doc, ctx)
    return trend(doc, ctx)


def load_exchange(path, ctx):
    """Validate an explicitly reconciled v1 export; never merge raw inputs here."""
    # Optional source-only adapter; original trend/audit modes never import it.
    import coverwhy_history_exchange as exchange

    raw = read_selected_bytes(path, MAX_INPUT)
    doc = exchange._json_input(raw)
    keys(doc, ('schema', 'series', 'distinct_exports', 'limited_exports',
               'inventory_truncated_or_inconclusive', 'runs', 'limits'))
    require(doc['schema'] == exchange.SCHEMA, 'unsupported history exchange schema')
    keys(doc['series'], ('project', 'branch', 'scope', 'flag'))
    require(tuple(doc['series'][k] for k in ('project', 'branch', 'scope', 'flag')) == ctx,
            'exchange context mismatch')
    distinct, limited = doc['distinct_exports'], doc['limited_exports']
    require(type(distinct) is int and type(limited) is int and 1 <= distinct <= exchange.MAX_EXPORTS
            and 0 <= limited <= distinct and type(doc['inventory_truncated_or_inconclusive']) is bool
            and doc['inventory_truncated_or_inconclusive'] == bool(limited), 'invalid exchange counts')
    exchange._limits(doc['limits'])
    rows = doc['runs']
    require(isinstance(rows, list) and len(rows) <= exchange.MAX_RUNS and (rows or limited == distinct),
            'invalid exchange run count')
    groups = {}
    total_claims = 0
    for row in rows:
        keys(row, ('run_id', 'commit_sha', 'observed_at', 'order_time', 'state', 'reason',
                   'observation', 'evidence_sha256', 'claims', 'deltas'))
        run = history._label(row['run_id'])
        require(run not in groups, 'duplicate exchange run identity')
        claims = row['claims']
        require(isinstance(claims, list) and 1 <= len(claims) <= exchange.MAX_CLAIMS,
                'invalid exchange claims')
        selected = row['observation']
        selected_digest = row['evidence_sha256']
        if selected is not None:
            observation(selected, ctx)
            require(exchange._hash(selected) == selected_digest and selected['run_id'] == run,
                    'exchange selected observation does not match digest or run')
        else:
            require(selected_digest is None, 'withheld observation has a selected digest')
        bucket = {}
        observed_claims, matching = 0, 0
        identities = set()
        ambiguous = False
        for claim in claims:
            keys(claim, ('commit_sha', 'observed_at', 'kind', 'evidence_sha256', 'export_count'))
            commit, when = history._sha(claim['commit_sha']), history._time(claim['observed_at'])
            require(commit == claim['commit_sha'], 'noncanonical exchange commitment')
            kind, digest, count = claim['kind'], claim['evidence_sha256'], claim['export_count']
            require(kind in ('observation', 'missing', 'mismatch', 'unlisted') and
                    type(count) is int and 1 <= count <= distinct, 'invalid exchange claim')
            total_claims += count
            require(total_claims <= exchange.MAX_CLAIMS, 'exchange claim count limit')
            if kind == 'observation':
                require(type(digest) is str and len(digest) == 64 and all(c in '0123456789abcdef' for c in digest),
                        'invalid exchange evidence digest')
                observed_claims += 1
            else:
                require(digest is None, 'unexpected digest on unavailable claim')
            identities.add((commit, when))
            ambiguous = ambiguous or kind == 'mismatch'
            payload = None
            if kind == 'observation' and selected is not None and digest == selected_digest:
                require((commit, when) == (selected['commit_sha'], selected['observed_at']),
                        'selected observation commitment mismatch')
                payload = selected
                matching += 1
            item = exchange._Claim(kind, run, commit, when, digest, payload)
            require(item.key() not in bucket, 'duplicate exchange claim')
            bucket[item.key()] = (item, count)
        # An unavailable alternative digest is only a commitment, not a
        # verified payload. A selectable single observation requires its bytes.
        selectable = len(identities) == 1 and not ambiguous and observed_claims == 1
        require((selected is not None and matching == 1) if selectable else selected is None,
                'exchange selected observation is inconsistent with claim ambiguity')
        groups[run] = bucket
    # Re-evaluate the exact producer state machine on explicit claim summaries,
    # never accept derived deltas/statuses as independent evidence. This cannot
    # verify commitment payloads deliberately omitted from conflict rows.
    validated = exchange._timeline(groups)
    require(json.dumps(rows, sort_keys=True) == json.dumps(validated, sort_keys=True),
            'inconsistent exchange row state, ordering or delta')
    result = []
    for row in validated:
        # Keep a uniquely selected partial or explicit gap observation visible
        # as saved evidence, not as a comparable or authenticated result. Raw
        # alternatives for conflicts are not present and remain unavailable.
        obs = row['observation']
        commitment = {'run_id': row['run_id'],
                      'commit_sha': row['commit_sha'] or 'unresolved commitment',
                      'observed_at': row['observed_at'] or ('uncertain; earliest asserted ' + row['order_time'])}
        reason = row['state'] + ': ' + row['reason'].replace('_', ' ')
        if obs is not None and row['state'] != 'observed':
            reason += '; saved observations only, not comparable'
        result.append((commitment, obs, reason, row['deltas']['coverage']))
    note = (f'Explicit history exchange: {distinct} distinct normalized export(s), not distinct contributors or CI runs. '
            + ('Inventory limited or inconclusive; unavailable evidence retained.' if limited else
               'Unknown unrecorded runs cannot be inferred.'))
    return result, note, []


def display_delta(delta):
    if delta['status'] != 'observed_delta':
        return delta['status'].replace('_', ' ')
    return (f"{delta['percentage_points_display']} pp; covered {delta['covered']:+d}, "
            f"measured {delta['measured']:+d}, files {delta['files']:+d}" +
            ('; denominator shrank' if delta['denominator_shrank'] else ''))


def render(series, title, labels=False, drilldown_html="", drilldown_script_hash="", service_html=""):
    def esc(value):
        return escape(str(value), quote=True)
    sections, nav = [], []
    for n, (ctx, (rows, status, unmatched)) in enumerate(series, 1):
        heading = (' / '.join(x if x is not None else '(unflagged)' for x in ctx)
                   if labels else f'Series {n} ({"named flag" if ctx[3] else "unflagged"})')
        nav.append(f'<li><a href="#series-{n}">{esc(heading)}</a></li>')
        body = []
        for idx, (key, obs, identity_status, delta) in enumerate(rows, 1):
            name = key['run_id'] if labels else f'Run {idx}'
            if labels:
                name += ' / ' + key['commit_sha']
            cov = obs['coverage'] if obs else None
            state = cov['state'] if cov else 'unavailable'
            value = ('—' if not cov or state == 'not_collected' else
                     f"{cov['covered']:,} / {cov['measured']:,} {('statements' if cov['format']=='go' else 'lines')} ({cov['format']}); {cov['files']:,} files")
            if cov and state == 'observed':
                value += f"; {cov['percentage_display']}%"
            declared = ('not available' if obs is None else f"CI {obs['ci_state']}; "
                        + ('scope attested' if obs['complete'] else 'scope not attested')
                        + ('; intentional flag omission' if obs.get('omitted') else '')
                        + ('; declared reference' if obs['reference'] else ''))
            tests = obs['tests'] if obs else None
            if not tests or tests['state'] == 'not_collected':
                test_value = 'unavailable' if tests is None else 'not collected'
            else:
                test_value = (f"{tests['state']}; {tests['records']} recorded testcases; "
                              + ', '.join(f'{tests[k]} {k}' for k in history.testhealth.STATUSES))
                if obs['ci_state'] == 'passed' and (tests['failure'] or tests['error']):
                    test_value += '; declared CI passed, but a saved failure/error is recorded'
            cells = (name, key['observed_at'], identity_status, state, value, test_value, declared, display_delta(delta))
            body.append('<tr><th scope="row">' + esc(cells[0]) + '</th>' +
                        ''.join(f'<td>{esc(cell)}</td>' for cell in cells[1:]) + '</tr>')
        unlisted = ''.join(f'<li>{esc(x["run_id"] if labels else "Unlisted record "+str(i))} — {esc(x["observed_at"])}' +
                           (f' / {esc(x["commit_sha"])}' if labels else '')+'</li>' for i,x in enumerate(unmatched,1))
        coverage_states = Counter()
        for _, obs, identity_status, _ in rows:
            # An unresolved identity cannot establish a coverage observation,
            # even if the exchange retained some noncomparable saved values.
            if obs is None or identity_status.startswith(('missing:', 'inconclusive:')):
                coverage_states['unavailable'] += 1
            else:
                coverage_states[obs['coverage']['state']] += 1
        incomplete = coverage_states['incomplete'] + coverage_states['unavailable']
        table_name = heading + ' coverage history table'
        sections.append(f'<section id="series-{n}"><h2>{esc(heading)}</h2><p>{esc(status)}</p>'
                        f'<p>{len(rows)} selected records; coverage: {coverage_states["observed"]} observed; '
                        f'{coverage_states["not_collected"]} not collected; {incomplete} incomplete or unavailable; '
                        f'{len(unmatched)} unmatched in window.</p>'
                        f'<div class="scroll" tabindex="0" role="region" aria-label="{esc(table_name)}"><table><caption>{esc(heading)} — Saved coverage observations and adjacent changes (not a CI verdict)</caption><thead><tr>'
                        + ''.join(f'<th scope="col">{s}</th>' for s in ('Run commitment','UTC time','Record identity','Coverage evidence','Coverage counts','Saved JUnit records','Declared CI and scope','Adjacent delta'))
                        + '</tr></thead><tbody>'+''.join(body)+'</tbody></table></div>'
                        + ('<h3>Unmatched records (no metrics inferred)</h3><ul>'+unlisted+'</ul>' if unmatched else '')+'</section>')
    csp = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    if drilldown_script_hash:
        csp += f"; script-src 'sha256-{drilldown_script_hash}'"
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
            f'<title>{esc(title)}</title><style>body{{font:1rem system-ui,sans-serif;color:#142139;background:#f8fafc;margin:0 auto;max-width:100rem;padding:1rem}}header h1,#service-runs h3{{overflow-wrap:anywhere}}a{{color:#1553a0}}section{{margin-block:2rem;background:white;padding:1rem;border:1px solid #cad4de;border-radius:0.5rem}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;text-align:left}}th,td{{padding:0.6rem;border:1px solid #c7d2df;overflow-wrap:anywhere;vertical-align:top}}thead{{background:#e8eff6}}caption{{text-align:left;padding:0.5rem}}a:focus-visible,.scroll:focus-visible,summary:focus-visible{{outline:3px solid #1553a0}}.drilldown details{{border-left:2px solid #cad4de;padding:.35rem .4rem;margin:.25rem 0;overflow-wrap:anywhere}}.drilldown summary{{cursor:pointer;min-height:2rem;font-weight:600}}.drilldown table{{min-width:0}}.drill-controls label{{display:inline-block;margin:.3rem}}.drill-controls input,.drill-controls select{{max-width:100%;font:inherit}}.drill-controls output{{display:block}}@media(max-width:45rem){{section{{padding:.5rem}}table{{min-width:52rem}}}}</style></head><body><header><h1>{esc(title)}</h1>'
            '<p>Static experimental local preview. Run labels, commit commitments, CI outcomes, scope and completeness are supplied by the caller, not authenticated. Missing, conflicting or partial evidence is not zero coverage. No cross-series averaging, weighting, merging, or automatic baseline choice. No provenance, independent-execution, complete-run, security, or merge guarantee.</p>'
            '<p>Aggregate data and timestamps may still be private. Review before sharing or hosting this file. No service, account, credentials, network or telemetry is used.</p></header><nav aria-label="Series"><ul>'
            + ''.join(nav)+('<li><a href="#file-drilldown">Repository and file detail</a></li>' if drilldown_html else '')+('<li><a href="#service-runs">Selected saved service runs</a></li>' if service_html else '')+'</ul></nav><main>'+''.join(sections)+drilldown_html+service_html+'</main></body></html>')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--series', nargs=5, action='append', default=[],
                        metavar=('PROJECT','BRANCH','SCOPE','FLAG_OR_DASH','HISTORY_JSON'))
    parser.add_argument('--exchange', nargs=5, action='append', default=[],
                        metavar=('PROJECT','BRANCH','SCOPE','FLAG_OR_DASH','EXCHANGE_JSON'),
                        help='explicit, separately reconciled history-exchange-v1 JSON')
    parser.add_argument('--detail', nargs=7, action='append', default=[],
                        metavar=('PROJECT','BRANCH','SCOPE','FLAG_OR_DASH','RUN_ID','SNAPSHOT_FLAG','SNAPSHOT_JSON'),
                        help='attach explicit saved policy snapshot for one selected run')
    parser.add_argument('--source-overlay', nargs=7, action='append', default=[],
                        metavar=('PROJECT','BRANCH','SCOPE','FLAG_OR_DASH','RUN_ID','SAVED_FILE_PATH','SOURCE_FILE'),
                        help='embed explicitly selected matching source text (requires --detail and --show-labels)')
    parser.add_argument('--service-run', nargs=9, action='append', default=[],
                        metavar=('PROJECT', 'REPOSITORY', 'BRANCH', 'FULL_COMMIT', 'RUN_ID', 'SCOPE',
                                 'EVIDENCE_SHA256', 'QUERY_SHA256', 'QUERY_JSON'),
                        help='explicit pinned local service run query, separately rendered')
    parser.add_argument('--service-history', action='store_true',
                        help='compare selected service runs in explicit oldest-to-newest order; not complete history')
    parser.add_argument('--service-portfolio', action='store_true',
                        help='summarize separate selected repository/branch/scope groups; not complete organization history')
    parser.add_argument('--output', required=True, help='new HTML file; never overwrite')
    parser.add_argument('--title', default='Team coverage observations')
    parser.add_argument('--show-labels', action='store_true', help='may disclose private labels, commit hashes and attached file paths')
    args = parser.parse_args(argv)
    try:
        require(1 <= len(args.series) + len(args.exchange) + len(args.service_run) <= MAX_SERIES and 1 <= len(args.title) <= 120
                and all(c.isprintable() for c in args.title), 'invalid series count or title')
        seen = set(); series = []; count = 0
        for entry, loader in ([(entry, load) for entry in args.series]
                              + [(entry, load_exchange) for entry in args.exchange]):
            ctx = context(entry[:4])
            require(ctx not in seen, 'duplicate series; reconcile exports before dashboard rendering')
            seen.add(ctx)
            data = loader(entry[4], ctx)
            count += len(data[0]) + len(data[2])
            require(count <= MAX_TOTAL_ROWS, 'dashboard row limit exceeded')
            series.append((ctx, data))
        drilldown_html = ""
        drilldown_script_hash = ""
        require(not args.source_overlay or (args.detail and args.show_labels),
                'source overlays require selected detail and explicit --show-labels')
        if args.detail:
            import coverwhy_team_drilldown as drilldown
            bound = drilldown.bind(series, args.detail, context)
            try:
                source_overlays = (drilldown.bind_source_overlays(bound, args.source_overlay, context)
                                   if args.source_overlay else None)
            except drilldown.SourceOverlayError as error:
                raise DashboardError(str(error)) from None
            drilldown_html = drilldown.render(series, bound, args.show_labels, source_overlays)
            drilldown_script_hash = drilldown.script_hash(bool(source_overlays))
        service_html = ""
        require(not (args.service_history and args.service_portfolio), 'choose service history or portfolio, not both')
        require(not (args.service_history or args.service_portfolio) or len(args.service_run) >= 2,
                'service history requires at least two selected service runs')
        if args.service_run:
            import coverwhy_service_dashboard as service_dashboard
            records = []
            service_keys = set()
            pins = {}
            for entry in args.service_run:
                try:
                    row = service_dashboard.load(entry)
                except service_dashboard.ServiceDashboardError as error:
                    raise DashboardError(str(error)) from None
                identity = tuple(row['identity'][name] for name in ('project', 'repository', 'run_id'))
                key = identity + (row['scope'],)
                pair = row['evidence_pin'], row['query_pin']
                require(key not in service_keys and pins.get(identity, pair) == pair,
                        'duplicate or conflicting selected service-run snapshots')
                service_keys.add(key)
                pins[identity] = pair
                records.append(row)
            try:
                service_html = service_dashboard.render(records, args.show_labels, args.service_history, args.service_portfolio)
            except service_dashboard.ServiceDashboardError as error:
                raise DashboardError(str(error)) from None
        html = render(series, args.title, args.show_labels, drilldown_html, drilldown_script_hash, service_html)
        # Validation and rendering complete before opening the explicit destination.
        with Path(args.output).open('x', encoding='utf-8', newline='\n') as f:
            f.write(html)
    except (DashboardError, ValueError, OSError, KeyError, TypeError, RecursionError, OverflowError, ImportError) as e:
        print('dashboard: ' + (str(e) if isinstance(e, DashboardError) else 'invalid or inaccessible local history/output'), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
