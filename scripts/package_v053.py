"""Package only the final clips. Never include the study database or paths from historical manifests."""
from pathlib import Path
import csv,json,shutil,hashlib,zipfile
root=Path(__file__).resolve().parents[1]
out=root/'artifacts/v053'
dest=out/'试听包'
(dest/'audio').mkdir(exist_ok=True,parents=True)
rows=json.loads((out/'comparison-v2.json').read_text(encoding='utf8'))
tracks=json.loads((out/'player.json').read_text(encoding='utf8'))['tracks']
shutil.copyfile(out/'试听对比.html',dest/'试听对比.html')
with (dest/'读法核对.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f)
    w.writerow(['编号','原文','标准读法或原示范读法','旧规则','新规则','核对重点','历史同读法音色','声音版本数'])
    for r in rows:
        assert r['generated']==r['spoken']
        w.writerow([r['id'],r['text'],r['spoken'],r['legacy'],r['generated'],r.get('focus','已有示范'),', '.join(k for k in r['files'] if k.endswith('Neural')),len(r['files'])])
for key,voice,file,sha in tracks:
    assert Path(file).name==file
    src=out/'audio'/file
    target=dest/'audio'/file
    shutil.copyfile(src,target)
    assert hashlib.sha256(target.read_bytes()).hexdigest()==sha
assert len(list((dest/'audio').glob('*.wav')))==218
with zipfile.ZipFile(out/'ScopeVoice-试听包.zip','w',zipfile.ZIP_DEFLATED) as z:
    for p in [dest/'试听对比.html',dest/'读法核对.csv',*[dest/'audio'/r[2] for r in tracks]]:z.write(p,p.relative_to(dest))
with zipfile.ZipFile(out/'ScopeVoice-试听包.zip') as z:
    assert len(z.namelist())==220 and not z.testzip()
print(len(tracks),'WAV, 36 readings, ZIP integrity PASS')
