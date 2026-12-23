from playwright.sync_api import sync_playwright
from pathlib import Path
import json,random,coverwhy
with sync_playwright() as w:
 b=w.chromium.launch(channel="chrome")
 p=b.new_page(viewport={'width':360,'height':780})
 p.on("pageerror",lambda e:print(e))
 p.goto(Path("docs/index.html").resolve().as_uri())
 print(p.locator('article').inner_text()[:260])
 assert p.evaluate('document.documentElement.scrollWidth')==360
 for key in ['base','head']: p.locator('#'+key).set_input_files('examples/'+key+'.out')
 p.get_by_text('YOUR REPORTS · STATEMENTS').wait_for(timeout=2000)
 with p.expect_download(timeout=3000) as dl:p.locator('#save').click()
 assert json.loads(dl.value.path().read_text())==coverwhy.compare(*[coverwhy.read(Path(f'examples/{x}.out')) for x in ['base','head']])
 p.locator('#head').set_input_files('README.md')
 p.get_by_text('Expected a Go',exact=False).wait_for(timeout=2000)
 random.seed(10)
 def profile():
  return 'mode: count\n'+'\n'.join(f'a{i}:1.1,2.2 {random.randint(1,30)} {random.randint(0,2)}' for i in range(random.randint(1,8)))
 for i in range(100):
  data=[profile(),profile()]
  r=p.evaluate('(d)=>compare(...d.map(parse))',data)
  s=coverwhy.compare(*[coverwhy.parse(x.splitlines()) for x in data])
  assert abs(s['delta_pp']-r['delta_pp'])<1e-10
  for o in (r,s):o['files'].sort(key=lambda f:f['file'])
  for a,c in zip(r['files'],s['files'],strict=True):
   assert abs(a.pop('impact_pp')-c.pop('impact_pp'))<1e-10 and a==c
 print("100 matching pairs, mobile, download and error checks passed")
