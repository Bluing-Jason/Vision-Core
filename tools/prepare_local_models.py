"""Development preparation: fetch official model archives and keep inference assets."""
import hashlib
import json
from pathlib import Path
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / 'tools' / 'model-build'
DEST = ROOT / 'models' / 'argos'
SELECT = {'metadata.json','sentencepiece.model','README','README.md','LICENSE','LICENSE.txt',
          'model/model.bin','model/config.json','model/shared_vocabulary.json'}

def prepare(code):
    name = f'translate-{code}_en-1_9.argosmodel'
    url = f'https://data.argosopentech.com/argospm/v1/{name}'
    path = CACHE / name
    CACHE.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        req = urllib.request.Request(url, headers={'User-Agent':'VisionCore-local-model-setup/1.0'})
        with urllib.request.urlopen(req, timeout=40) as response, path.open('wb') as out:
            while True:
                chunk = response.read(1048576)
                if not chunk: break
                out.write(chunk)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    folder = DEST / (code + '_en')
    folder.mkdir(parents=True, exist_ok=True)
    hashes = {}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        prefix = next(x[:-len('metadata.json')] for x in names if x.endswith('/metadata.json'))
        metadata = json.loads(archive.read(prefix+'metadata.json'))
        if metadata.get('from_code') != code or metadata.get('to_code') != 'en':
            raise ValueError('Wrong model direction')
        for relative in SELECT:
            entry = prefix + relative
            if entry not in names: continue
            data = archive.read(entry)
            target = folder / relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
            hashes[relative] = hashlib.sha256(data).hexdigest()
        if not {'metadata.json','sentencepiece.model','model/model.bin','model/config.json','model/shared_vocabulary.json'} <= hashes.keys():
            raise ValueError('Required model asset missing')
    manifest = {'version':1,'source':url,'archive_sha256':digest,'files':hashes}
    (folder/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'code':code,'bytes':path.stat().st_size,'sha256':digest,'metadata':metadata,'files':hashes},ensure_ascii=False),flush=True)

if __name__ == '__main__':
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(prepare,('zt','zh')))
