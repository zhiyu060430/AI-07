"""Prepare a local-only RGB UAV reference shortlist. No upload, GPS export or label promotion."""
import argparse
from base64 import b64encode
from collections import Counter, defaultdict
import csv
from datetime import datetime
from hashlib import sha256
import html
import json
from pathlib import Path
import re
from urllib.parse import quote

import numpy as np
from PIL import Image, ImageOps

PITCH = re.compile(rb'(?:GimbalPitchDegree|GimbalPitch)\s*=\s*["\']([+-]?\d+(?:\.\d+)?)', re.I)
VIEWS = {'oblique': '斜俯视 20–50°', 'steep': '陡俯视 50–70°', 'overhead': '近垂直俯视 ≥70°',
         'side': '近侧视 <20°', 'unknown': '视角未知'}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def evenly(rows, count):
    if count >= len(rows):
        return list(rows)
    if count == 1:
        return [rows[len(rows)//2]]
    return [rows[round(i*(len(rows)-1)/(count-1))] for i in range(count)]


def shot_time(exif):
    value = exif.get(36867) or exif.get(306)
    if not value:
        return None
    try:
        # This value is used only for within-folder sorting and time differences.
        return (datetime.strptime(value, '%Y:%m:%d %H:%M:%S')-datetime(1970, 1, 1)).total_seconds()
    except (TypeError, ValueError):
        return None


def inspect_image(path, root):
    with path.open('rb') as stream:
        header = stream.read(128*1024)
        stream.seek(0)
        digest = sha256()
        while data := stream.read(1024*1024):
            digest.update(data)
    with Image.open(path) as image:
        exif = image.getexif()
        if path.stem.upper().endswith('_V') or image.size == (4032, 3024):
            sensor = 'rgb'
        elif path.stem.upper().endswith('_T') or image.size == (1280, 1024):
            sensor = 'thermal'
        else:
            sensor = 'unclassified'
        timestamp = shot_time(exif)
        fingerprint = None
        if sensor == 'rgb':
            image.draft('RGB', (504, 378))
            grey = np.asarray(ImageOps.exif_transpose(image).convert('L').resize((9, 8)))
            fingerprint = int.from_bytes(np.packbits(grey[:, 1:] > grey[:, :-1]).tobytes())
    match = PITCH.search(header)
    pitch = abs(float(match[1])) if match else None
    if pitch is None:
        view = 'unknown'
    elif pitch < 20:
        view = 'side'
    elif pitch < 50:
        view = 'oblique'
    elif pitch < 70:
        view = 'steep'
    else:
        view = 'overhead'
    relative = path.relative_to(root)
    return {'file': relative.as_posix(), 'folder': relative.parts[0], 'sha256': digest.hexdigest(),
            'sensor': sensor, 'view': view, 'timestamp': timestamp, 'dhash': fingerprint}


def survey(root, output):
    rows = []
    unreadable = 0
    for path in sorted(root.rglob('*')):
        if path.suffix.lower() not in {'.jpg', '.jpeg', '.png'} or not path.is_file():
            continue
        try:
            rows.append(inspect_image(path, root))
        except (OSError, ValueError, SyntaxError):
            unreadable += 1
    rgb = sorted((r for r in rows if r['sensor']=='rgb'),
                 key=lambda r: (r['folder'], r['timestamp'] is None, r['timestamp'] or 0, r['file']))
    seen = set()
    last = {}
    unique = []
    duplicate = near_duplicate = 0
    for row in rgb:
        if row['sha256'] in seen:
            duplicate += 1
            continue
        seen.add(row['sha256'])
        key = row['folder'], row['view']
        previous = last.get(key)
        if (previous is not None and row['timestamp'] is not None and previous['timestamp'] is not None
                and 0 <= row['timestamp']-previous['timestamp'] <= 8
                and (row['dhash'] ^ previous['dhash']).bit_count() <= 7):
            near_duplicate += 1
            continue
        last[key] = row
        unique.append(row)
    strata = defaultdict(list)
    for row in unique:
        strata[row['folder'], row['view']].append(row)
    # Largest strata get more coverage, with each smaller camera stratum still represented.
    selected = []
    for key, group in sorted(strata.items()):
        quota = max(3, round(96*len(group)/max(1, len(unique))))
        selected.extend(evenly(group, quota))
    selection = [{k: row[k] for k in ('file', 'folder', 'view', 'sha256')} for row in selected]
    summary = {'counts': dict(Counter(r['sensor'] for r in rows)), 'unreadable': unreadable,
               'exact_duplicate_rgb': duplicate, 'near_duplicate_rgb': near_duplicate,
               'unique_rgb': len(unique), 'screen_count': len(selection),
               'view_counts_rgb': dict(Counter(r['view'] for r in rgb)),
               'available_by_stratum': [{'folder': key[0], 'view': key[1], 'count': len(group)}
                                        for key, group in sorted(strata.items())],
               'archive_screened': False}
    write(output/'inventory-summary.json', summary)
    write(output/'screening-inputs.json', selection)
    print(summary)


def infer(root, output, weights, image_size=384):
    from ultralytics import YOLO
    import torch

    rows = read(output/'screening-inputs.json')
    torch.set_num_threads(4)
    model = YOLO(str(weights), task='detect')
    if model.names != {0: 'fire'}:
        raise ValueError('Selected checkpoint must be the project fire detector')
    result = []
    for start in range(0, len(rows), 8):
        batch = rows[start:start+8]
        files = []
        for row in batch:
            path = (root/row['file']).resolve()
            if not path.is_relative_to(root.resolve()) or sha256(path.read_bytes()).hexdigest() != row['sha256']:
                raise ValueError('Input differs from the frozen shortlist')
            files.append(str(path))
        outputs = model.predict(files, device='cpu', imgsz=image_size, conf=.12, max_det=15,
                                verbose=False, save=False, workers=0)
        for row, image in zip(batch, outputs, strict=True):
            if Path(image.path).resolve() != (root/row['file']).resolve():
                raise ValueError('Inference outputs do not match the sampled images')
            boxes = [{'box': coords, 'score': score} for coords, score in
                     zip(image.boxes.xyxy.tolist(), image.boxes.conf.tolist(), strict=True)]
            result.append({**row, 'width': image.orig_shape[1], 'height': image.orig_shape[0],
                           'boxes': boxes, 'maximum_confidence': max((box['score'] for box in boxes), default=0)})
        print(f'Offline screening {len(result)}/{len(rows)}', flush=True)
    write(output/'local-candidates.json', result)


def review_page(output, source_link_prefix, export_name=None):
    keep = read(output/'review-shortlist.json')
    manual = not any(row['boxes'] for row in keep)
    action_name = '标注' if manual else '复核'
    export_name = export_name or ('开发样本标注.csv' if manual else '验证样本复核.csv')
    cards = []
    for i, row in enumerate(keep, 1):
        location = quote(row['file'], safe='/')
        url = html.escape(source_link_prefix+location, quote=True)
        width, height = row['width'], row['height']
        drawn = []
        for guess in row['boxes']:
            x0,y0,x1,y1 = guess['box']
            drawn.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1-x0:.1f}" height="{y1-y0:.1f}"/>')
        metadata = html.escape(f'#{i:02d} · {row["folder"]} · {VIEWS[row["view"]]}')
        prediction = (
            f'模型最高置信度 {row["maximum_confidence"]:.0%}' if row['boxes']
            else '有火请拖框；无火直接选择' if manual
            else '模型未出框，需检查有无漏检'
        )
        adopt = '<option>采用候选框</option>' if row['boxes'] else ''
        cards.append(f'''
  <article>
    <svg viewBox="0 0 {width} {height}" aria-label="第 {i} 张图，可拖动绘制火焰框">
      <image href="{url}" width="{width}" height="{height}"/><g class="model">{''.join(drawn)}</g><g class="reviewed"></g>
    </svg>
    <p><strong>{metadata}</strong><br>{prediction}</p>
    <div class="controls"><label>{action_name}结果 <select aria-label="第 {i} 张{action_name}结果">
      <option value="">待{action_name}</option>{adopt}
      <option>有火</option><option>无火</option><option>无法判断</option>
    </select></label><button type="button" class="clear">清空自画框</button>
    <a href="{url}" target="_blank" rel="noopener">看原图</a></div>
  </article>''')
    metadata = [[f'{i:02d}', row['folder'], VIEWS[row['view']]] for i, row in enumerate(keep, 1)]
    script = ('const actionName = '+json.dumps(action_name, ensure_ascii=False)+';\n'
              +'const exportName = '+json.dumps(export_name, ensure_ascii=False)+';\n'
              +'const metadata = '+json.dumps(metadata, ensure_ascii=False))+r''';
const stateKey='private-review:'+document.body.dataset.key;
let saved=[];
try{saved=JSON.parse(localStorage.getItem(stateKey)||'[]')}catch{}
const rows=[...document.querySelectorAll('article')].map((card,i)=>({
    card, svg:card.querySelector('svg'), status:card.querySelector('select'),
    review:card.querySelector('.reviewed'), model:card.querySelector('.model'),
    boxes:Array.isArray(saved[i]?.boxes)?saved[i].boxes:[], current:null
}));
function refresh(){
    document.querySelector('output').textContent=rows.filter(r=>r.status.value).length+' / '+rows.length+' 已'+actionName;
    try{localStorage.setItem(stateKey, JSON.stringify(rows.map(r=>({status:r.status.value,boxes:r.boxes}))))}catch{}
}
function draw(row){
    row.model.style.display=['','采用候选框'].includes(row.status.value)?'':'none';
    row.review.replaceChildren();
    if(row.status.value!=='有火')return;
    for(const box of [...row.boxes,...(row.current?[row.current]:[])]){
        const [x,y,x2,y2]=box;
        const rect=document.createElementNS('http://www.w3.org/2000/svg','rect');
        for(const [k,v] of Object.entries({x,y,width:x2-x,height:y2-y}))rect.setAttribute(k,v);
        row.review.appendChild(rect);
    }
}
function point(svg,event){
    const p=svg.createSVGPoint();
    p.x=event.clientX;p.y=event.clientY;
    const pos=p.matrixTransform(svg.getScreenCTM().inverse()),{width,height}=svg.viewBox.baseVal;
    return [Math.max(0,Math.min(width,pos.x)),Math.max(0,Math.min(height,pos.y))];
}
rows.forEach((row,i)=>{
    row.status.value=saved[i]?.status||'';
    row.status.onchange=()=>{draw(row);refresh()};
    row.card.querySelector('.clear').onclick=()=>{row.boxes=[];draw(row);refresh()};
    let start=null;
    row.svg.onpointerdown=event=>{
        if(event.button!==0)return;
        row.svg.setPointerCapture(event.pointerId);start=point(row.svg,event);
        row.status.value='有火';draw(row);
    };
    row.svg.onpointermove=event=>{
        if(!start)return;
        const end=point(row.svg,event);
        row.current=[Math.min(start[0],end[0]),Math.min(start[1],end[1]),Math.max(start[0],end[0]),Math.max(start[1],end[1])];
        draw(row);
    };
    row.svg.onpointerup=()=>{
        if(row.current&&row.current[2]-row.current[0]>=2&&row.current[3]-row.current[1]>=2)
            row.boxes.push(row.current.map(v=>Math.round(v)));
        row.current=null;start=null;draw(row);refresh();
    };
    row.svg.onpointercancel=()=>{start=null;row.current=null;draw(row);refresh()};
    draw(row);
});
document.querySelector('#save').onclick=()=>{
    const note=document.querySelector('#save-note');
    const incomplete=rows.findIndex(r=>r.status.value==='有火'&&!r.boxes.length);
    if(incomplete>=0){note.textContent='请先填写第 '+(incomplete+1)+' 张的火焰框，或改选复核结论。';return;}
    const lines=[['图片编号','会话目录','机位','是否有可见火焰','审核框 xyxy','备注'],
        ...rows.map((r,i)=>[...metadata[i],r.status.value,r.status.value==='有火'?JSON.stringify(r.boxes):'',''])];
    const content=lines.map(row=>row.map(value=>'"'+String(value).replaceAll('"','""')+'"').join(',')).join('\r\n');
    const url=URL.createObjectURL(new Blob(['\ufeff',content],{type:'text/csv;charset=utf-8'}));
    const link=document.createElement('a');link.download=exportName;link.href=url;link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
    note.textContent='请将 '+exportName+' 保存到当前页面所在的目录。';
};refresh();
'''
    script_hash = b64encode(sha256(script.encode('utf-8')).digest()).decode('ascii')
    key = sha256(json.dumps([row['sha256'] for row in keep]).encode('utf-8')).hexdigest()[:20]
    heading = '从原图标注火焰' if manual else '本地火焰参照复核'
    instructions = (
        '本批没有可供采用的候选框。看见火焰时，在原图上直接拖框；无火时选择「无火」，无需画框。'
        '看不清时选「无法判断」。只框可见火焰，烟雾和反光留在框外。'
        if manual else
        '绿色框是检测候选。正确时选「采用候选框」；需要修正时在图上拖出黄色框。烟雾、反光和其他亮区按可见火焰核对。'
    )
    page = '''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src file:; script-src 'sha256-SCRIPT_HASH'; style-src 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>REVIEW_HEADING</title>
<style>
body{margin:0 auto;padding:24px;max-width:1340px;background:#f6f2eb;color:#24231f;font:15px/1.55 system-ui,sans-serif}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:16px}
h1{font-size:25px;margin-top:0}article{background:#fff;border:1px solid #ddd5c8;border-radius:8px;overflow:hidden}
article p,.controls{padding:8px 12px;margin:0;font-variant-numeric:tabular-nums}
.controls{display:flex;align-items:center;gap:8px;flex-wrap:wrap}svg{width:100%;display:block;background:#e8e1d5;cursor:crosshair;touch-action:none}
.reviewed rect{stroke:#ffc450}
rect{fill:none;stroke:#36ffb3;stroke-width:2;vector-effect:non-scaling-stroke}a:focus-visible{outline:3px solid #953b19;outline-offset:-3px}
</style></head><body data-key="REVIEW_KEY"><h1>REVIEW_HEADING</h1>
<p>REVIEW_INSTRUCTIONS</p>
<p><output aria-live="polite"></output> · <button type="button" id="save">导出本地REVIEW_ACTION CSV</button> <span id="save-note" role="status"></span></p>
<main>'''
    for marker, value in {
        'SCRIPT_HASH': script_hash, 'REVIEW_KEY': key, 'REVIEW_HEADING': heading,
        'REVIEW_INSTRUCTIONS': instructions, 'REVIEW_ACTION': action_name,
    }.items():
        page = page.replace(marker, value)
    page += ''.join(cards) + '</main><script>'+script+'</script></body></html>'
    (output/'本地复核.html').write_text(page, encoding='utf-8')


def shortlist(output, source_link_prefix):
    rows = read(output/'local-candidates.json')
    strata = defaultdict(list)
    for row in rows:
        strata[row['folder'], row['view']].append(row)
    keep = []
    for key, candidates in sorted(strata.items()):
        weak = [r for r in candidates if r['maximum_confidence'] < .35]
        stronger = [r for r in candidates if r['maximum_confidence'] >= .35]
        # Present positives and deliberately include predicted negatives to catch missed tiny fires.
        keep.extend(evenly(stronger, 5))
        keep.extend(evenly(weak, 4))
    record = output/'复核记录.csv'
    if record.is_file() and read(output/'review-shortlist.json') != keep:
        raise ValueError('现有复核记录对应另一批抽样，请使用新的输出目录')
    write(output/'review-shortlist.json', keep)
    if not record.is_file():
        with record.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['图片编号', '会话目录', '机位', '是否有可见火焰', '审核框 xyxy', '备注'])
            for i, row in enumerate(keep, 1):
                writer.writerow([f'{i:02d}', row['folder'], VIEWS[row['view']], '', '', ''])
    review_page(output, source_link_prefix)
    write(output/'shortlist-summary.json', {
        'screen_count': len(rows), 'model_has_box': sum(bool(r['boxes']) for r in rows),
        'model_at_least_035': sum(r['maximum_confidence'] >= .35 for r in rows),
        'shortlist_count': len(keep), 'shortlist_view_counts': dict(Counter(r['view'] for r in keep)),
        'shortlist_at_least_035': sum(r['maximum_confidence'] >= .35 for r in keep),
        'labels_are_predictions': True,
    })
    print(read(output/'shortlist-summary.json'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('step', choices=['survey', 'infer', 'shortlist'])
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--weights', type=Path)
    parser.add_argument('--image-size', type=int, choices=[384,768],default=384)
    args = parser.parse_args()
    if args.step == 'survey':
        survey(args.source, args.output)
    elif args.step == 'infer':
        infer(args.source, args.output, args.weights, args.image_size)
    else:
        shortlist(args.output, '../'+quote(args.source.name)+'/')
