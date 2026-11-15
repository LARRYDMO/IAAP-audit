from pathlib import Path
import json,time
from a11y_audit.config import load_config
from a11y_audit.crawler.browser import chromium_context,load_page
from a11y_audit.checks.pdf_checker import download_and_audit_pdf
root=Path('output/preaudit-2026-11-15/live-documents');root.mkdir(parents=True,exist_ok=True)
config=load_config('config/neo_preaudit.yaml'); target='https://www.neo.group/nwp_regulatory_notice'
started=time.perf_counter(); documents=[]
with chromium_context(config) as context:
 page=load_page(context,target,config,{'neo.group','www.neo.group'})
 links=page.evaluate("() => [...document.querySelectorAll('a[href]')].map(a=>({url:a.href,text:a.innerText.trim()})).filter(a=>/\\.pdf(?:$|[?#])/i.test(a.url))")
 for link in {item['url']:item for item in links}.values():
  result=download_and_audit_pdf(link['url'],{'neo.group','www.neo.group'},host_page_url=target,page=page,allowed_document_hosts=config.allowed_document_hosts)
  result['link_text']=link['text'];documents.append(result)
  print(json.dumps({'url':link['url'],'fetch':result['summary'].get('fetch_status'),'parse':result['summary'].get('parse_status'),'error':result['summary'].get('error')}),flush=True)
 navigation=page.audit_navigation
result={'target':target,'allowed_document_hosts':config.allowed_document_hosts,'navigation':navigation,'documents':documents,'runtime_seconds':round(time.perf_counter()-started,3)}
(root/'results.json').write_text(json.dumps(result,indent=2),encoding='utf8')
print(json.dumps({'documents':len(documents),'parsed':sum(d['summary'].get('parse_status')=='COMPLETED' for d in documents),'output':str(root/'results.json')}))
