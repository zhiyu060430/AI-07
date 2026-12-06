"""Local development preparation with event and held-out hash isolation."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

from PIL import Image, ImageOps

from fire_modeling.annotations import box_iou, yolo_lines
from private_fire_reference import VIEWS, evenly, read, review_page, write

MEMBER = re.compile(r'DJI_1022/Pilot Album/org_[0-9a-f]+_(\d{13})\.jpg', re.I)
TIMEZONE = timezone(timedelta(hours=8))


def sample(archive, root, holdout, before=None, exclude=None):
    stage = root/'已抽取原图'
    stage.mkdir(parents=True, exist_ok=True)
    listing = subprocess.run(['tar.exe','-tf',str(archive)],check=True,capture_output=True).stdout.decode()
    timed = [(int(m[1]),path) for path in listing.splitlines() if (m:=MEMBER.fullmatch(path))]
    if before:
        timed = [(stamp, path) for stamp, path in timed
                 if datetime.fromtimestamp(stamp/1000,TIMEZONE).date().isoformat()<before]
    sessions = []
    for time, path in sorted(timed):
        if not sessions or time-sessions[-1][-1][0]>30*60*1000:
            sessions.append([])
        sessions[-1].append((time,path))
    picks = [(i, pair) for i, rows in enumerate(sessions,1)
             for pair in (rows if before else evenly(rows,max(4,round(120*len(rows)/len(timed)))))]
    missing = [path for _,(_,path) in picks if not (stage/path).is_file()]
    if missing:
        names = root/'archive-members.txt'
        names.write_text('\n'.join(missing)+'\n',encoding='utf-8')
        subprocess.run(['tar.exe','-xkf',str(archive),'-C',str(stage),'-T',str(names)],
                       check=True,capture_output=True)
    reserved = {row['sha256'] for row in read(holdout/'review-shortlist.json')}
    if exclude is not None:
        reserved.update(row['sha256'] for row in read(exclude/'review-shortlist.json'))
    source = root/'开发素材'
    sizes, counts = Counter(), Counter()
    seen = set(reserved)
    for i,(time,name) in picks:
        file=stage/name
        data=file.read_bytes()
        digest=sha256(data).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        with Image.open(file) as picture:
            sizes[str(picture.size)] += 1
            if picture.size != (4032,3024):
                continue
        day=datetime.fromtimestamp(time/1000,TIMEZONE).date().isoformat()
        key=f'{day} · 会话{i:02d}'
        path=source/key/(file.stem+'_V.jpg')
        if not path.is_file():
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        counts[key]+=1
    result={'archive_picks':len(picks),'jpeg_sizes':dict(sizes),'development_rgb':dict(counts),
            'session_is_not_verified_incident':True}
    write(root/'抽样索引.json',result)
    print(result)


def diagnose(holdout, source):
    from local_fire_similarity import reviewed_rows

    rows, _ = reviewed_rows(holdout,source)
    lookup={r['sha256']:r for r in rows}
    stats=Counter()
    details=[]
    predictions=read(holdout/'detector-audit-runs.json')['runs']['real_only_384']
    for i,(sample,boxes) in enumerate(zip(read(holdout/'review-shortlist.json'),predictions,strict=True),1):
        row=lookup.get(sample['sha256'])
        if not row or row['review_decision']=='采用候选框':
            continue
        used=set()
        counts=Counter()
        for prediction in sorted(boxes,key=lambda b:b['score'],reverse=True):
            overlaps=[box_iou(prediction['box'],truth) for truth in row['boxes']]
            best, index=max(((v,k) for k,v in enumerate(overlaps) if k not in used),default=(0,-1))
            if best>=.5:
                used.add(index)
                counts['正确框']+=1
            elif max(overlaps,default=0)>=.5:
                counts['重复框']+=1
            elif max(overlaps,default=0)>=.1:
                counts['定位偏差']+=1
            else:
                counts['背景误框']+=1
        counts['漏框']=len(row['boxes'])-len(used)
        stats.update(counts)
        details.append({'编号':i,'人工结论':'有火' if row['boxes'] else '无火',**counts})
    write(holdout/'逐图错误诊断.json',{'counts':dict(stats),'images':details})
    columns=('编号','人工结论','背景误框','定位偏差','重复框','漏框')
    table=['# 俯拍火焰检测逐图诊断','','基于原模型 384 px、置信度 0.12，排除三张采用模型框的图。','',
           '| '+' | '.join(columns)+' |','|'+''.join('---|' for _ in columns)]
    for row in details:
        table.append('| '+' | '.join(str(row.get(key,0)) for key in columns)+' |')
    (holdout/'逐图错误诊断.md').write_text('\n'.join(table)+'\n',encoding='utf-8')
    print(dict(stats))


def events(root):
    output=root/'复核'
    groups=output/'事件分组.csv'
    sessions=sorted({row['folder'] for row in read(output/'review-shortlist.json')})
    if not groups.exists():
        with groups.open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.writer(stream)
            writer.writerow(['会话目录','火情事件编号','用途'])
            writer.writerows((session,'','') for session in sessions)
    print('development sessions',len(sessions))


def shortlist(root, proposals_only=False):
    output=root/'复核'
    candidates=read(output/'local-candidates.json')
    grouped=defaultdict(list)
    for row in candidates:
        grouped[row['folder']].append(row)
    def rank(pool, limit):
        high=[r for r in pool if r['maximum_confidence']>=.35]
        low=[r for r in pool if 0<r['maximum_confidence']<.35]
        empty=[r for r in pool if not r['boxes']]
        rows=evenly(high,min(3,limit))
        rows+=evenly(low,min(3,limit-len(rows)))
        rows+=evenly(empty,min(2,limit-len(rows)))
        occupied={r['sha256'] for r in rows}
        return rows+evenly([r for r in pool if r['sha256'] not in occupied],limit-len(rows))

    chosen=[]
    for session in grouped.values():
        if proposals_only:
            rows=sorted((r for r in session if r['maximum_confidence']>=.35),
                        key=lambda r:r['maximum_confidence'],reverse=True)[:6]
        else:
            comparable=[r for r in session if r['view'] in {'oblique','steep'}]
            rows=rank(comparable,7)
            occupied={r['sha256'] for r in rows}
            rows+=rank([r for r in session if r['sha256'] not in occupied],8-len(rows))
        for row in rows:
            # Keep the weaker predictions for sample selection only. All labels require review.
            boxes=sorted((box for box in row['boxes'] if box['score']>=.35),
                         key=lambda box:box['score'],reverse=True)[:3]
            chosen.append({**row,'boxes':boxes})
    record=output/'复核记录.csv'
    unchanged=record.exists() and read(output/'review-shortlist.json')==chosen
    if record.exists() and not unchanged:
        with record.open(encoding='utf-8-sig') as stream:
            if any(row['是否有可见火焰'].strip() for row in csv.DictReader(stream)):
                raise ValueError('已有开发复核记录，请在新目录筛选另一批样本')
    write(output/'review-shortlist.json',chosen)
    if not unchanged:
        with record.open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.writer(stream)
            writer.writerow(['图片编号','会话目录','机位','是否有可见火焰','审核框 xyxy','备注'])
            for i,row in enumerate(chosen,1):
                writer.writerow([f'{i:02d}',row['folder'],VIEWS[row['view']],'','',''])
    review_page(output,'../'+quote('开发素材')+'/', '补充事件标注.csv' if proposals_only else None)
    events(root)
    print({'review_count':len(chosen),'visible_candidates':sum(bool(row['boxes']) for row in chosen)})


def prepare(root, holdout):
    from local_fire_similarity import reviewed_rows

    output=root/'复核'
    source=root/'开发素材'
    record='开发样本标注.csv' if (output/'开发样本标注.csv').is_file() else '复核记录.csv'
    reviewed,_=reviewed_rows(output,source,record_name=record)
    reviewed=[(row,source) for row in reviewed]
    supplemental=root/'补充排查'
    supplemental_output=supplemental/'复核'
    supplemental_label='补充事件标注.csv'
    if (supplemental_output/supplemental_label).is_file():
        supplemental_source=supplemental/'开发素材'
        extra,_=reviewed_rows(supplemental_output,supplemental_source,record_name=supplemental_label)
        reviewed.extend((row,supplemental_source) for row in extra)
    if not reviewed:
        raise ValueError('尚无可用开发标注，请先导出开发样本的复核记录')
    with (output/'事件分组.csv').open(encoding='utf-8-sig') as stream:
        groups={r['会话目录']:(r['火情事件编号'].strip(),r['用途'].strip()) for r in csv.DictReader(stream)}
    reserved={row['sha256'] for row in read(holdout/'review-shortlist.json')}
    events={}
    counts=Counter()
    frozen=[]
    seen=set()
    for row, image_root in reviewed:
        event, split=groups.get(row['folder'],('',''))
        if split=='排除':
            continue
        if not event or split not in ('train','val'):
            raise ValueError('请填写火情事件编号，并选择 train、val 或排除')
        if events.setdefault(event,split)!=split:
            raise ValueError('同一火情事件不能跨训练集和开发验证集')
        if row['sha256'] in reserved:
            raise ValueError('开发图与保留的诊断图重复')
        if row['sha256'] in seen:
            raise ValueError('原开发批次和补充批次含重复图像')
        seen.add(row['sha256'])
        counts[split,bool(row['boxes'])]+=1
        frozen.append((row,event,split,image_root))
    if not counts['train',True] or not counts['val',True]:
        raise ValueError('训练集和开发验证集各需包含审核过的有火图')
    version=sha256(json.dumps([(row,event,split) for row,event,split,_ in frozen],
                              sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:16]
    target=root/'训练集'/version
    for i,(row,event,split,image_root) in enumerate(frozen):
        photos=target/'images'/split
        labels=target/'labels'/split
        photos.mkdir(parents=True,exist_ok=True)
        labels.mkdir(parents=True,exist_ok=True)
        with Image.open(image_root/row['file']) as image:
            normalized=ImageOps.exif_transpose(image).convert('RGB')
        if normalized.size!=(row['width'],row['height']):
            raise ValueError('图像方向与人工框不一致')
        normalized.save(photos/f'{i:04d}.png')
        (labels/f'{i:04d}.txt').write_text(yolo_lines(row['boxes'],*normalized.size),encoding='utf-8')
    (target/'dataset.yaml').write_text('train: images/train\nval: images/val\nnames:\n  0: fire\n',encoding='utf-8')
    write(target/'lineage.json',{'data':[{'sha256':row['sha256'],'boxes':len(row['boxes']),
                                       'event':event,'split':split} for row,event,split,_ in frozen]})
    print('Prepared offline development dataset',version)


def train(dataset, weights, output):
    import torch
    import yaml
    from ultralytics import YOLO
    rows=read(dataset/'lineage.json')['data']
    groups={split:{x['event'] for x in rows if x['split']==split} for split in ('train','val')}
    if not all(groups.values()) or groups['train']&groups['val']:
        raise ValueError('训练与验证事件划分无效')
    data=yaml.safe_load((dataset/'dataset.yaml').read_text(encoding='utf-8'))
    data['path']=str(dataset.resolve())
    output.mkdir(parents=True,exist_ok=True)
    config=output/'runtime-dataset.yaml'
    config.write_text(yaml.safe_dump(data),encoding='utf-8')
    torch.set_num_threads(4)
    model=YOLO(str(weights),task='detect')
    model.train(data=str(config),imgsz=640,epochs=12,batch=2,device='cpu',workers=0,seed=42,
                pretrained=False,amp=False,deterministic=True,plots=False,project=str(output),name='uav-real',
                optimizer='AdamW',lr0=.0005,mosaic=0)
    # Compare the fixed final epoch so the validation event does not select the checkpoint.
    saved=Path(model.trainer.last)
    if not saved.is_file():
        raise ValueError('训练结束，未生成可验证权重')
    compare_weights(dataset,output,weights,saved)


def compare_weights(dataset, output, original, adapted):
    import numpy as np
    from scipy.optimize import linear_sum_assignment
    from ultralytics import YOLO

    paths=sorted((dataset/'images'/'val').glob('*.png'))
    truth=[]
    for path in paths:
        with Image.open(path) as image:
            width,height=image.size
        labels=dataset/'labels'/'val'/(path.stem+'.txt')
        boxes=[]
        for line in labels.read_text(encoding='utf-8').splitlines():
            _,x,y,w,h=map(float,line.split())
            boxes.append([(x-w/2)*width,(y-h/2)*height,(x+w/2)*width,(y+h/2)*height])
        truth.append(boxes)
    comparison={}
    for name, checkpoint in (('before',original),('after',adapted)):
        detector=YOLO(str(checkpoint),task='detect')
        predictions=[]
        for start in range(0,len(paths),4):
            results=detector.predict([str(p) for p in paths[start:start+4]],imgsz=640,conf=.12,
                                     device='cpu',save=False,verbose=False,max_det=30)
            predictions.extend([list(zip(r.boxes.xyxy.tolist(),r.boxes.conf.tolist(),strict=True)) for r in results])
        comparison[name]={}
        for threshold in (.12,.35,.5):
            detected=Counter(tp=0,fp=0,fn=0,negative_images_with_predictions=0,positive_images_matched=0)
            for targets, all_predictions in zip(truth,predictions,strict=True):
                boxes=[coords for coords,score in all_predictions if score>=threshold]
                matched=0
                if boxes and targets:
                    ious=np.asarray([[box_iou(b,t) for t in targets] for b in boxes])
                    cost=(ious>=.5)*(len(boxes)+len(targets)+1)+ious
                    a,b=linear_sum_assignment(cost,maximize=True)
                    matched=int((ious[a,b]>=.5).sum())
                detected.update(tp=matched,fp=len(boxes)-matched,fn=len(targets)-matched,
                                negative_images_with_predictions=int(not targets and bool(boxes)),
                                positive_images_matched=int(matched>0))
            comparison[name][f'{threshold:.2f}']=dict(detected)
    report={'source_datasets':'local development validation only','input_size':640,'iou_threshold':.5,
            'images':len(paths),'positive_images':sum(bool(x) for x in truth),
            'negative_images':sum(not x for x in truth),'truth_boxes':sum(map(len,truth)),
            'weights':{'before_sha256':sha256(original.read_bytes()).hexdigest(),
                       'after_sha256':sha256(adapted.read_bytes()).hexdigest()},
            'results':comparison}
    write(output/'offline-before-after.json',report)
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('step',choices=['sample','diagnose','shortlist','prepare','train'])
    for name in ('source','development','holdout','weights','output','exclude'):
        parser.add_argument('--'+name,type=Path)
    parser.add_argument('--before')
    parser.add_argument('--proposals-only',action='store_true')
    args=parser.parse_args()
    actions={'sample':(sample,args.source,args.development,args.holdout,args.before,args.exclude),
             'diagnose':(diagnose,args.holdout,args.source),
             'shortlist':(shortlist,args.development,args.proposals_only),'prepare':(prepare,args.development,args.holdout),
             'train':(train,args.source,args.weights,args.output)}
    fn,*params=actions[args.step]
    fn(*params)
