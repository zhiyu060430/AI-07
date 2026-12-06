"""Locally compare paired UAV renders with reviewed or provisional real fire boxes."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from html import escape
from io import StringIO
import json
from pathlib import Path

from fire_modeling.annotations import validate_boxes
from fire_modeling.batch_calibration import features, relative_gap

VIEWS = {40: 'oblique', 60: 'steep'}
LABELS = {'oblique': '40° 斜俯视', 'steep': '60° 陡俯视'}
METRICS = ('area', 'width', 'height', 'aspect')


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def summary(samples, synthetic_group=None):
    material = [{**row, 'group_id': synthetic_group or row['folder']} for row in samples]
    return features(material)


def reviewed_rows(output, source, record_name=None):
    shortlist = load(output/'review-shortlist.json')
    if record_name is None:
        record_name = '验证样本复核.csv' if (output/'验证样本复核.csv').is_file() else '复核记录.csv'
    annotations = (output/record_name).read_bytes()
    try:
        text = annotations.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = annotations.decode('gb18030')
    seen = set()
    decisions = Counter()
    reviewed = []
    for record in csv.DictReader(StringIO(text)):
        if not record.get('是否有可见火焰', '').strip():
            continue
        id = int(record['图片编号'])
        if id in seen or not 1 <= id <= len(shortlist):
            raise ValueError('复核记录含重复或不存在的图片编号')
        seen.add(id)
        result = record['是否有可见火焰'].strip()
        row = shortlist[id-1]
        if record.get('会话目录', row['folder']) != row['folder']:
            raise ValueError(f'第 {id} 张的会话与当前批次不一致，请检查导出的文件属于哪一批')
        path = (source/row['file']).resolve()
        if not path.is_relative_to(source.resolve()) or sha256(path.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError(f'第 {id} 张真实图与筛选时的快照不一致')
        if result == '无法判断':
            decisions[result] += 1
            continue
        elif result == '无火':
            boxes = []
        elif result == '采用候选框':
            boxes = [candidate['box'] for candidate in row['boxes']]
        elif result == '有火':
            try:
                boxes = json.loads(record['审核框 xyxy'])
            except (TypeError, ValueError) as exc:
                raise ValueError(f'第 {id} 张有火图需要 JSON 火焰框') from exc
        else:
            raise ValueError(f'第 {id} 张的复核结论不合法')
        validate_boxes(boxes, row['width'], row['height'])
        if result != '无火' and not boxes:
            raise ValueError(f'第 {id} 张有火图需要至少一个有效火焰框')
        decisions[result] += 1
        reviewed.append({**row, 'boxes': boxes, 'review_decision': result})
    return reviewed, dict(decisions)


def read_pairs(output):
    rows = load(output/'uav-paired-samples.json')['renders']
    pairs = {}
    for angle in VIEWS:
        arms = {family: sorted((r for r in rows if r['angle']==angle and r['family']==family),
                               key=lambda r: r['time_s']) for family in ('square', 'strip')}
        if any(len(side) != 3 for side in arms.values()):
            raise ValueError('每组俯拍机位需要三个配对时刻')
        for a, b in zip(arms['square'], arms['strip'], strict=True):
            if abs(a['time_s']-b['time_s']) > .12 or a['pose'] != b['pose'] or a['profile'] != b['profile']:
                raise ValueError('合成组的机位、渲染配置或时刻不一致')
        pairs[angle] = {name: summary([row['summary_sample'] for row in side], name)
                        for name, side in arms.items()}
    return pairs


def compare(reference, pairs):
    results = {}
    for angle, view in VIEWS.items():
        target = summary([row for row in reference if row['view']==view])
        scores = {}
        for name, candidate in pairs[angle].items():
            diffs = {k: relative_gap(candidate[k], target[k]) for k in METRICS} if (
                candidate['positives'] and target['positives']) else {}
            scores[name] = {'features': candidate, 'relative_gaps': diffs,
                            'mean_relative_gap': sum(diffs.values())/len(diffs) if diffs else None}
        results[view] = {'real': target, 'synthetic': scores}
    return results


def print_table(report, output):
    def cell(value, factor=1, places=2, suffix=''):
        return '—' if value is None else f'{value*factor:.{places}f}{suffix}'

    headings = ['口径', '视角', '来源', '有火帧', '面积', '宽', '高', '宽高比', '综合相对差异']
    rows = []
    readings = [('已复核真实框', report['reviewed'])]+[
        (f'模型候选 ≥ {level}', values) for level, values in report['diagnostic'].items()]
    names = {'square': '方形火源', 'strip': '横向火源'}
    for description, results in readings:
        for view, result in results.items():
            for name, stats, score in [
                ('真实图', result['real'], None),
                *[(names[k], v['features'], v['mean_relative_gap']) for k, v in result['synthetic'].items()],
            ]:
                rows.append([description, LABELS[view], name, str(stats['positives']),
                             *[cell(stats[k], 100, 2, '%') for k in METRICS[:3]],
                             cell(stats['aspect']), cell(score, 100, 1, '%')])
    html_rows = ''.join('<tr>'+''.join('<td>'+escape(value)+'</td>' for value in row)+'</tr>'
                        for row in rows)
    reviewed = sum(report['review_decisions'].values())
    body = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src file:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>本地俯拍相似度对照</title><style>
body{{font:15px/1.6 system-ui,sans-serif;max-width:1300px;margin:24px auto;padding:16px;background:#f6f2eb;color:#28231e}}
table{{border-collapse:collapse;width:100%;background:white;font-variant-numeric:tabular-nums}}th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid #ddd3c6;white-space:nowrap}}.table{{overflow:auto}}
</style></head><body><h1>本地俯拍相似度对照</h1>
<p>已读取 {reviewed} 条复核结论。每个机位两种合成方案各比较 3 张。面积、宽、高以画面为分母；宽高比用像素计算。</p>
<p>综合相对差异是四项差异除以各自较大值后取平均，越小越接近。样本量仅支持试验诊断。模型候选结果可用于安排复核，尚未形成真实相似度结论。</p>
<p><a href="uav-paired-samples.jpg">查看合成配对图</a> · <a href="本地复核.html">打开真实图本地复核</a></p>
<div class="table"><table><thead><tr>{''.join('<th>'+escape(value)+'</th>' for value in headings)}</tr></thead>
<tbody>{html_rows}</tbody></table></div></body></html>'''
    (output/'俯拍对照结果.html').write_text(body, encoding='utf-8')


def main(output, source):
    pairs = read_pairs(output)
    reviewed, decisions = reviewed_rows(output, source)
    raw = load(output/'local-candidates.json')
    diagnostics = {}
    for threshold in (.35, .50):
        selected = [{**row, 'boxes': [b['box'] for b in row['boxes'] if b['score']>=threshold]}
                    for row in raw]
        diagnostics[f'{threshold:.2f}'] = compare(selected, pairs)
    report = {'review_decisions': decisions, 'reviewed': compare(reviewed, pairs), 'diagnostic': diagnostics,
              'fid_computed': False}
    (output/'paired-shape-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print_table(report, output)
    for threshold, views in diagnostics.items():
        print(threshold, [(view, results['real']['positives'],
                           {k: v['mean_relative_gap'] for k, v in results['synthetic'].items()})
                          for view, results in views.items()])


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    main(args.output, args.source)
