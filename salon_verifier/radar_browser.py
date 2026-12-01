"""Read-only browser audits. Never submit forms, reserve appointments or log in."""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit

try:
    from .radar_core import observation, host
    from . import audit_rules
except ImportError:
    from radar_core import observation, host
    import audit_rules

BROWSER_SLOTS = threading.BoundedSemaphore(2)
MEASURE = r"""() => {
  const visible = el => {const r=el.getBoundingClientRect(),s=getComputedStyle(el);return r.width>0&&r.height>0&&r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth&&s.visibility==='visible'&&s.display!=='none'&&parseFloat(s.opacity)>0&&(!el.checkVisibility||el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}))&&!el.closest('[hidden],[inert],[aria-hidden="true"]');};
  const enabled = el => !el.disabled&&el.getAttribute('aria-disabled')!=='true'&&!el.closest('[aria-disabled="true"]');
  const rgb = s => {if(!/^rgba?\(/i.test(s))return null;const a=s.match(/[\d.]+/g);return a&&a.length>=3?a.map(Number):null};
  const lum = a => a.slice(0,3).map(x=>{x/=255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4}).reduce((n,x,i)=>n+x*[.2126,.7152,.0722][i],0);
  const textOf = el => (el?.textContent||'').replace(/\s+/g,' ').trim();
  const nameOf = el => {
    const aria=el.getAttribute('aria-label')?.trim();if(aria)return aria;
    const ids=(el.getAttribute('aria-labelledby')||'').trim().split(/\s+/).filter(Boolean);
    const labelled=ids.map(id=>textOf(document.getElementById(id))).filter(Boolean).join(' ');if(labelled)return labelled;
    const labels=[...(el.labels||[])].map(textOf).filter(Boolean).join(' ');if(labels)return labels;
    if(el.title?.trim())return el.title.trim();
    if(el.tagName==='INPUT'&&['submit','button','reset'].includes(el.type))return el.value?.trim()||({submit:'Submit',reset:'Reset'}[el.type]||'');
    if(['INPUT','TEXTAREA','SELECT'].includes(el.tagName))return '';
    return textOf(el)||[...el.querySelectorAll('img[alt],svg title')].map(x=>x.getAttribute('alt')||textOf(x)).filter(Boolean).join(' ');
  };
  const keyOf = (el,i) => el.tagName+'|'+(el.id||el.getAttribute('name')||'')+'|'+i+'|'+textOf(el).slice(0,60);
  const unobscured = el => {const r=el.getBoundingClientRect(),x=Math.max(0,Math.min(innerWidth-1,r.left+r.width/2)),y=Math.max(0,Math.min(innerHeight-1,r.top+r.height/2)),top=document.elementFromPoint(x,y);return top===el||el.contains(top);};
  const contrast=[];let checked=0,candidates=0;
  for(const [i,el] of [...document.querySelectorAll('p,a,button,label,h1,h2,h3,li,span')].filter(el=>visible(el)&&enabled(el)&&unobscured(el)).slice(0,400).entries()){
    if(![...el.childNodes].some(n=>n.nodeType===3&&n.textContent.trim())||el.children.length)continue;
    if(el.closest('[role="img"],[itemprop="logo"],.logo,#logo'))continue;
    candidates++;
    const s=getComputedStyle(el),fg=rgb(s.color);let bg=null,parent=el,backgroundEl=null,uncertain=false;
    if(s.opacity!=='1'||s.textShadow!=='none'||s.filter!=='none')continue;
    while(parent){const ps=getComputedStyle(parent),c=rgb(ps.backgroundColor);
      const layered=['::before','::after'].some(p=>{const v=getComputedStyle(parent,p);return v.content!=='none'&&v.content!=='normal'&&v.display!=='none'&&(v.backgroundImage!=='none'||(rgb(v.backgroundColor)?.[3]||0)>0)});
      if(ps.backgroundImage!=='none'||ps.opacity!=='1'||ps.mixBlendMode!=='normal'||ps.backdropFilter!=='none'||layered){uncertain=true;break}
      const r=el.getBoundingClientRect();const media=[...parent.children].filter(x=>['IMG','VIDEO','CANVAS','SVG'].includes(x.tagName.toUpperCase())&&['absolute','fixed'].includes(getComputedStyle(x).position));
      if(media.some(x=>{const m=x.getBoundingClientRect();return m.left<r.right&&m.right>r.left&&m.top<r.bottom&&m.bottom>r.top})){uncertain=true;break}
      if(c&&(c.length<4||c[3]===1)){bg=c;backgroundEl=parent;break}if(c&&c[3]>0){uncertain=true;break}parent=parent.parentElement}
    if(!uncertain){const r=el.getBoundingClientRect(),stack=document.elementsFromPoint(Math.min(innerWidth-1,Math.max(0,r.left+r.width/2)),Math.min(innerHeight-1,Math.max(0,r.top+r.height/2)));let seen=false;
      for(const layer of stack){if(layer===el)seen=true;if(!seen)continue;if(layer===backgroundEl)break;if(layer!==el&&['IMG','VIDEO','CANVAS','SVG'].includes(layer.tagName.toUpperCase())){uncertain=true;break}}}
    if(uncertain||!fg||fg.length>3&&fg[3]!==1)continue;if(!bg)bg=[255,255,255];
    checked++;const l1=lum(fg),l2=lum(bg),ratio=(Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05);
    const large=parseFloat(s.fontSize)>=24||(parseFloat(s.fontSize)>=18.6667&&parseInt(s.fontWeight)>=700);
    const minimum=large?3:4.5;
    if(ratio<minimum)contrast.push({key:keyOf(el,i),text:textOf(el).slice(0,80),ratio:Math.floor(ratio*1000)/1000,minimum,
      primary:/^H[12]$/.test(el.tagName)||(/book|appointment|reserve|schedule|contact|call/i.test(nameOf(el))&&['A','BUTTON'].includes(el.tagName))});
  }
  const fields=[...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]),select,textarea')].filter(el=>visible(el)&&enabled(el)&&!el.readOnly&&unobscured(el)).slice(0,200);
  const unlabelled=fields.flatMap((el,i)=>!nameOf(el)&&!el.placeholder?.trim()?[{key:keyOf(el,i),kind:el.type||el.tagName.toLowerCase()}]:[]);
  const placeholderOnly=fields.filter(el=>!nameOf(el)&&el.placeholder?.trim()).length;
  const buttons=[...document.querySelectorAll('button,a[href],input[type=submit],input[type=button],[role=button]')].filter(el=>visible(el)&&enabled(el)&&unobscured(el)).slice(0,400);
  const unnamed=buttons.flatMap((el,i)=>!nameOf(el)?[{key:keyOf(el,i)}]:[]);
  const images=[...document.images].filter(el=>visible(el)&&el.loading!=='lazy'&&!el.naturalWidth&&!el.hasAttribute('aria-hidden')&&el.getAttribute('alt')!=='').map(el=>({key:el.currentSrc||el.src,url:el.currentSrc||el.src,label:el.alt||'Visible image'})).slice(0,10);
  const tiny=[...document.querySelectorAll('p,a,button,label')].filter(el=>visible(el)&&enabled(el)&&textOf(el)&&parseFloat(getComputedStyle(el).fontSize)<12).length;
  const smallTargets=buttons.filter(el=>{const r=el.getBoundingClientRect(),s=getComputedStyle(el);return (r.width<24||r.height<24)&&!(el.tagName==='A'&&s.display==='inline');}).length;
  const overflow=[];
  for(const [i,el] of [...document.querySelectorAll('body *')].slice(0,3000).entries()){
    if(!visible(el)||!enabled(el)||(!textOf(el)&&!['BUTTON','INPUT','SELECT','TEXTAREA'].includes(el.tagName))||el.closest('table,[role="table"],svg,canvas,video,iframe,[aria-roledescription="carousel"]'))continue;
    if(![...el.childNodes].some(n=>n.nodeType===3&&n.textContent.trim())&&!['BUTTON','INPUT','SELECT','TEXTAREA','IMG'].includes(el.tagName))continue;
    const r=el.getBoundingClientRect();if(r.right<=innerWidth+8&&r.left>=-8)continue;
    let parent=el.parentElement,contained=false;while(parent&&parent!==document.body){const ps=getComputedStyle(parent);if(['auto','scroll','hidden','clip'].includes(ps.overflowX)&&parent.getBoundingClientRect().right<=innerWidth+1){contained=true;break}parent=parent.parentElement}
    if(!contained)overflow.push({key:keyOf(el,i)});
  }
  const links=[...document.querySelectorAll('a[href]')].map(el=>({url:el.href,label:nameOf(el).slice(0,160),page:location.href}));
  const appLabels=[...document.querySelectorAll('img,a,button,p,span')].filter(el=>el.getClientRects().length&&getComputedStyle(el).visibility!=='hidden').map(el=>el.tagName==='IMG'?[el.alt,el.title,el.src].filter(Boolean).join(' '):nameOf(el)).filter(text=>/google[\s_-]*play|app[\s_-]*store|android|\bios\b|iphone|ipad/i.test(text)).slice(0,30).map(label=>({label:label.slice(0,500),page:location.href}));
  const frames=[...document.querySelectorAll('iframe[src]')].map(el=>el.src);
  const appointmentForm=fields.some(el=>/date|time|service|appointment/i.test(el.name+' '+el.type))&&buttons.some(el=>/book|appointment|reserve|schedule/i.test(el.textContent));
  return {url:location.href,width:innerWidth,scroll_width:Math.max(document.documentElement.scrollWidth,document.body?.scrollWidth||0),
    text_elements_checked:checked,text_candidates:candidates,low_contrast:contrast.slice(0,12),failed_images:images,small_text_count:tiny,
    unlabelled_fields:unlabelled,unnamed_control_items:unnamed,placeholder_only_fields:placeholderOnly,small_targets:smallTargets,
    overflow_elements:overflow.slice(0,12),field_count:fields.length,control_count:buttons.length,
    links,frames,app_labels:appLabels,appointment_form:appointmentForm,title:document.title,visible_text_length:document.body?.innerText.trim().length||0,
    navigation_ms:Math.round(performance.getEntriesByType('navigation')[0]?.domContentLoadedEventEnd||0)};
}"""


def available():
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def audit(url, folder, public_url):
    if not public_url(url):
        return {"status": "unavailable", "reason": "Website must resolve to a public address", "metrics": []}
    if not available():
        return {"status": "unavailable", "reason": "Browser audit dependencies are not installed", "metrics": []}
    from playwright.sync_api import sync_playwright
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    metrics, screenshots, blocked = [], [], set()
    allowed_hosts = {}
    def route_request(route):
        target = route.request.url
        parsed = urlsplit(target)
        if parsed.scheme in ("data", "blob", "about"):
            route.continue_()
            return
        hostname = parsed.hostname or ""
        if hostname not in allowed_hosts:
            allowed_hosts[hostname] = public_url(target)
        if parsed.scheme in ("http", "https") and allowed_hosts[hostname]:
            route.continue_()
        else:
            blocked.add(hostname)
            route.abort()
    try:
        with BROWSER_SLOTS, sync_playwright() as p:
            launch = {"headless": True, "args": ["--disable-dev-shm-usage"]}
            if os.environ.get("RADAR_CHROMIUM_PATH"):
                launch["executable_path"] = os.environ["RADAR_CHROMIUM_PATH"]
            browser = p.chromium.launch(**launch)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
                context.route("**/*", route_request)
                image_statuses = {}
                def record_response(reply):
                    if reply.request.resource_type == "image" and reply.status >= 400:
                        image_statuses.setdefault(reply.url, []).append(reply.status)
                context.on("response", record_response)
                def measure(target):
                    sample = target.evaluate(MEASURE)
                    confirmed_images, uncertain_images = [], 0
                    for item in sample.pop("failed_images", [])[:2]:
                        image_url = item["url"]
                        statuses = image_statuses.get(image_url, [])
                        if statuses and len(statuses) < 2 and public_url(image_url):
                            try:
                                reply = context.request.get(image_url, timeout=4000, max_redirects=0)
                                statuses.append(reply.status)
                                reply.dispose()
                            except Exception:
                                pass
                        if len(statuses) >= 2 and all(code in (404, 410) or 500 <= code < 600 for code in statuses[:2]):
                            confirmed_images.append({**item, "http_statuses": statuses[:2]})
                        else:
                            uncertain_images += 1
                    sample["broken_images"] = confirmed_images
                    sample["unconfirmed_images"] = uncertain_images
                    return sample
                page = context.new_page()
                response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(800)
                page.evaluate("() => Promise.race([document.fonts.ready, new Promise(resolve => setTimeout(resolve, 1800))])")
                if response and response.status >= 400:
                    return {"status": "unavailable", "reason": f"Website returned HTTP {response.status}", "metrics": []}
                for width in (320, 390, 768, 1024, 1440):
                    page.set_viewport_size({"width": width, "height": 900 if width > 390 else 844})
                    page.wait_for_timeout(200)
                    metric = measure(page)
                    page.wait_for_timeout(400)
                    repeat = measure(page)
                    metric["repeat"] = {key: value for key, value in repeat.items() if key not in ("links", "frames")}
                    metrics.append(metric)
                    if width in (390, 1440) or (metric["scroll_width"] - width > 8 and repeat["scroll_width"] - width > 8 and metric["overflow_elements"]):
                        name = f"{width}.png"
                        page.screenshot(path=str(folder / name), timeout=10000)
                        screenshots.append({"width": width, "file": str(folder.name + "/" + name)})
                mobile = next(m for m in metrics if m["width"] == 390)
                if (mobile["title"].lower().strip() in ("just a moment...", "access denied", "attention required! | cloudflare")
                        or mobile["visible_text_length"] < 20 and not mobile["control_count"]):
                    return {"status": "unavailable", "reason": "Blocked or insufficient rendered content; review manually",
                            "metrics": [], "screenshots": screenshots}
                # Read one booking landing page, without clicking submit/payment controls.
                try:
                    from .radar_core import classify_booking
                except ImportError:
                    from radar_core import classify_booking
                booking = classify_booking(page.url, mobile["links"], mobile["frames"])
                candidates = booking.get("data", {}).get("candidates", [])
                internal = next((c for c in candidates if not c["external"]), None)
                landing = None
                if internal and public_url(internal["url"]):
                    target = context.new_page()
                    try:
                        reply = target.goto(internal["url"], wait_until="domcontentloaded", timeout=15000)
                        target.wait_for_timeout(400)
                        if reply and reply.status >= 400:
                            first_status = reply.status
                            title = target.title().lower().strip()
                            blocked_landing = first_status in (401, 403, 407, 429) or title in ("just a moment...", "access denied", "attention required! | cloudflare")
                            again = target.goto(internal["url"], wait_until="domcontentloaded", timeout=10000) if not blocked_landing else None
                            landing = {"url": target.url, "http_status": first_status, "http_statuses": [first_status, again.status] if again else [first_status], "blocked": blocked_landing}
                        else:
                            landing = measure(target)
                    except Exception:
                        landing = {"url": internal["url"], "status": "unavailable"}
                    target.close()
                return {"status": "complete", "reason": "Two readings at each of five widths; visible phone and desktop content assessed", "metrics": metrics,
                        "screenshots": screenshots, "links": mobile["links"], "frames": mobile["frames"],
                        "landing": landing, "blocked_hosts": sorted(blocked), "url": page.url}
            finally:
                browser.close()
    except Exception as exc:
        return {"status": "unavailable", "reason": "The audit could not reliably render this page. No website defect is confirmed; retry or inspect the page manually.",
                "metrics": [], "screenshots": screenshots}


def observations(result, url):
    return audit_rules.observations(result, url)
