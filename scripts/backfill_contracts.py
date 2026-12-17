"""나중에 경쟁사 묶음에 추가한 법인의 과거 계약을 계약정보 API로 조금씩 채움 → data/contracts.json
사용법: python3 scripts/backfill_contracts.py data/contracts.json data/contract_backfill.json

- data/contract_backfill.json 의 jobs 마다 next(날짜)부터 하루씩(dir이 back이면 최신 날짜부터 거꾸로) 등록일시 기준으로 전체 용역 계약을 훑어,
  업체목록에 그 job의 사업자번호가 있는 계약만 넣음
- API 하루 한도(약 1,000건) 때문에 한 번 실행에 BACKFILL_CALLS 번까지만 부르고, 다음 실행에서 이어감
- 하루치를 끝까지 받은 날만 next를 넘김 (중간에 실패하면 그날을 다음에 다시)
- 같은 공고명·업체·발주처·연도 계약은 한 건으로 보고 최신 계약만 남김 (update_contracts.py와 같은 규칙)
"""
import json, os, re, sys, time, urllib.request, urllib.parse
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import nz, ntitle

KEY = os.environ['NARA_API_KEY'].strip()
OUT, STATE = sys.argv[1], sys.argv[2]
BUDGET = int(os.environ.get('BACKFILL_CALLS', '40'))
URL = 'https://apis.data.go.kr/1230000/ao/CntrctInfoService/getCntrctInfoListServc'
CO = json.load(open(os.path.join(HERE, '..', 'data', 'companies.json'), encoding='utf-8'))
calls = 0


def call(params):
    global calls
    calls += 1
    url = URL + '?' + urllib.parse.urlencode(dict(serviceKey=KEY, type='json', **params), safe='')
    err = None
    for a in range(3):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                d = json.loads(r.read().decode())
            if 'response' not in d:
                raise RuntimeError(json.dumps(d, ensure_ascii=False)[:300])
            return d['response']['body']
        except Exception as e:
            err = e
            time.sleep(3 * (a + 1))
    raise err


def fetch_day(d):
    out, p = [], 1
    while True:
        if calls >= BUDGET:
            return None            # 오늘 몫을 다 써서 그날은 다음에 다시
        b = call(dict(inqryDiv=1, inqryBgnDt=d + '0000', inqryEndDt=d + '2359', pageNo=p, numOfRows=999))
        it = b.get('items') or []
        if isinstance(it, dict):
            it = it.get('item', [])
            it = [it] if isinstance(it, dict) else it
        out += it
        if len(out) >= int(b.get('totalCount', 0) or 0) or not it:
            return out
        p += 1


state = json.load(open(STATE, encoding='utf-8'))
data = json.load(open(OUT, encoding='utf-8'))
rows = data['rows']
k_of = lambda r: (r[5], r[3], nz(r[2]), r[0][:4])
idx = {k_of(r): i for i, r in enumerate(rows)}
added = 0

for job in state['jobs']:
    bizs = {b.replace('-', '') for b in job['biz']}
    lo, hi = date.fromisoformat(job['from']), date.fromisoformat(job['to'])
    back = job.get('dir') == 'back'      # back: 최신 날짜부터 거꾸로
    while not job.get('done') and calls < BUDGET:
        d = date.fromisoformat(job['next'])
        if d > hi or d < lo:
            job['done'] = True
            break
        try:
            items = fetch_day(d.strftime('%Y%m%d'))
        except Exception as e:
            print('실패', d, e)
            break
        if items is None:
            break
        for x in items:
            if '용역' not in (x.get('bsnsDivNm') or ''):
                continue
            corps = [c.split('^') for c in re.findall(r'\[([^\]]*)\]', x.get('corpList') or '')]
            hit = next((c for c in corps if len(c) > 9 and c[9].strip() in bizs), None)
            if not hit:
                continue
            g = CO['biz'].get(hit[9].strip()) or CO['names'].get(nz(hit[3])) or ''
            if not g:
                continue
            dm = [c.split('^') for c in re.findall(r'\[([^\]]*)\]', x.get('dminsttList') or '')]
            client = (dm[0][2] if dm and len(dm[0]) > 2 else '') or x.get('cntrctInsttNm', '')
            kind = (dm[0][3] if dm and len(dm[0]) > 3 else '') or x.get('cntrctInsttJrsdctnDivNm', '')
            dt = (x.get('cntrctCnclsDate') or x.get('cntrctDate') or x.get('rgstDt') or '')[:10]
            r = [dt, x.get('cntrctNm', ''), client, g, int(float(x.get('thtmCntrctAmt') or 0)), ntitle(x.get('cntrctNm', '')), 'a',
                 x.get('untyCntrctNo', ''), kind, corps[0][2] if corps and len(corps[0]) > 2 else '', x.get('cntrctDtlInfoUrl', ''), hit[3].strip()]
            k = k_of(r)
            if k in idx:
                if rows[idx[k]][0] <= dt:
                    rows[idx[k]] = r
            else:
                idx[k] = len(rows)
                rows.append(r)
                added += 1
        job['next'] = (d + timedelta(days=-1 if back else 1)).isoformat()

rows.sort(key=lambda r: r[0], reverse=True)
json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
json.dump(state, open(STATE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print(f"OK 호출 {calls}번 · 새 계약 {added}건 · " + ' / '.join(f"{j['name']} {'완료' if j.get('done') else j['next'] + '부터'}" for j in state['jobs']))
