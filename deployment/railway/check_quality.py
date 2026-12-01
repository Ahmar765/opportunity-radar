"""Read-only live score/export verification; credentials are never printed."""
import base64
import csv
import io
import json
from pathlib import Path
import subprocess
import time
import urllib.request

CLI = Path('C:/Users/AiBit/AppData/Local/npm-cache/_npx/79fa66f96c8fdacf/node_modules/@railway/cli/bin/railway.exe')
ROOT = 'https://spreadsheet-verifier-production.up.railway.app'


def main():
    result = subprocess.run([str(CLI), 'variable', 'list', '--project',
                             'ec1c2741-9683-4c07-a16c-5dcc12be5daa', '--environment',
                             'production', '--service', 'Automation', '--json'],
                            capture_output=True, text=True, check=True)
    password = json.loads(result.stdout)['WH_WEB_PASSWORD']
    auth = 'Basic ' + base64.b64encode(f'admin:{password}'.encode()).decode()

    def request(path):
        with urllib.request.urlopen(urllib.request.Request(ROOT + path, headers={'Authorization': auth}), timeout=25) as response:
            return response.read()

    for attempt in range(16):
        summary = json.loads(request('/api/summary'))
        if summary.get('quality', {}).get('version') == 'quality-v1':
            break
        time.sleep(10)
    else:
        raise SystemExit('The new scoring release is not live yet.')
    quality = summary['quality']
    assert quality['state'] == 'complete', quality['state']
    assert summary['capabilities']['quality_scoring']
    page = request('/').decode('utf-8')
    assert 'CSV quality: before and after' in page and 'renderQuality(data.quality)' in page
    assert 'Suggested corrections remain beside the original values' in page
    profiles = []
    for page_number in range(1, (summary['rows'] + 99) // 100 + 1):
        profiles.extend(json.loads(request(f'/api/rows?size=100&page={page_number}'))['rows'])
    mapped = {col['name'] for col in summary['columns'] if col['role'] != 'internal'}
    checks = [dict(check, row_id=row['id']) for row in profiles for check in row['checks'] if check['field'] in mapped]
    fills = [check for check in checks if check['status'] == 'website_filled']
    suggestions = [check for check in checks if check['status'] == 'website_corrected' and check['corrected_value']]
    changes = quality['changes']
    assert changes['filled_fields'] == len(fills)
    assert changes['suggested_corrections'] == len(suggestions)
    assert changes['rows_updated'] == len({check['row_id'] for check in fills})
    assert changes['rows_with_fills_or_suggestions'] == len({check['row_id'] for check in fills + suggestions})
    assert quality['before']['metrics']['evidence']['passed'] == 0
    assert quality['after']['metrics']['completeness']['passed'] - quality['before']['metrics']['completeness']['passed'] == len(fills)
    assert quality['gain'] == round(quality['after']['score'] - quality['before']['score'], 1)
    exported = list(csv.DictReader(io.StringIO(request('/api/export-updated').decode('utf-8-sig'))))
    assert len(exported) == summary['rows']
    for check in fills:
        assert exported[check['row_id'] - 1][check['field']] == check['value']
    for check in suggestions:
        assert exported[check['row_id'] - 1][check['field']] == check['original_value']
        assert exported[check['row_id'] - 1][check['field'] + ' (website correction)'] == check['corrected_value']
    report = {'version': quality['version'], 'rows': summary['rows'], 'before': quality['before']['score'],
              'after': quality['after']['score'], 'gain': quality['gain'],
              'with_suggestions': quality['with_suggestions']['score'], 'changes': changes,
              'metrics_before': quality['before']['metrics'], 'metrics_after': quality['after']['metrics'],
              'scored_columns': quality['before']['scored_columns'], 'read_only': True,
              'dashboard': 'PASS', 'export_matches_scores': 'PASS', 'retained_saved_run': 'PASS'}
    Path(__file__).with_name('quality-live-check.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
