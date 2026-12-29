import os
from pathlib import Path
import json,sqlite3,collections,hashlib
root=Path.cwd()
legacy=Path(os.environ['SCOPEVOICE_LEGACY_TTS_EXPORT'])
c=sqlite3.connect((root/'backups/YOUR_BACKUP_DIRECTORY/data/studio.sqlite3').as_uri()+'?mode=ro',uri=True)
texts={x[0] for x in c.execute("select text from current_items where language='en'")}
stats=collections.Counter()
matches=set()
for split in ('train','validation','test'):
    for line in (legacy/split/'manifest.jsonl').open(encoding='utf-8-sig'):
        x=json.loads(line)
        if x['language']!='en' or x['original_text'] not in texts:continue
        stats['match']+=1
        f=legacy/split/x['audio']
        if not f.is_file():stats['missing']+=1;continue
        matches.add(x['original_text'])
        stats[x['voice_id']]+=1
        stats['present']+=1
        if x.get('wav_sha256'):stats['hash_ok' if hashlib.sha256(f.read_bytes()).hexdigest()==x['wav_sha256'] else 'bad_hash']+=1
stats['distinct_texts']=len(texts);stats['matched_texts']=len(matches)
print(stats)
(root/'artifacts/v054/history.json').write_text(json.dumps(stats,indent=2))
