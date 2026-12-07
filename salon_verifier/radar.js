/* Opportunity radar: same server filters power the preview and downloaded CSV. */
(() => {
  'use strict';
  if(location.pathname!=='/radar')return;
  const $ = id => document.getElementById(id);
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const dimensions = {apps:'Mobile app availability',booking:'Third-party booking',mobile:'Responsive layout',ui:'Visual usability',ux:'User experience'};
  const categoryPaths={apps:'<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M10 18h4"/>',booking:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 2v6m10-6v6M3 11h18m-14 5 3 3 6-6"/>',mobile:'<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4"/>',ui:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 9v12"/>',ux:'<circle cx="12" cy="8" r="4"/><path d="M4 22v-2a8 8 0 0 1 16 0v2"/>'};
  const categoryIcon=key=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${categoryPaths[key]||''}</svg>`;
  const section = document.createElement('section');
  section.id = 'opportunity-radar';section.className = 'panel';section.setAttribute('aria-labelledby','radar-heading');
  section.innerHTML = `
    <div class="radar-heading"><div><h2 id="radar-heading">Your next opportunity starts here.</h2><p class="muted">Explore verified business signals, find the right fit, and build your next campaign.</p></div><button id="radar-run" class="primary">Scan opportunity radar</button></div>
    <div class="radar-actions"><button id="radar-stop" disabled>Stop scan</button><button id="radar-resume" disabled>Resume scan</button></div>
    <div id="radar-state" class="radar-state" role="status">Loading radar…</div>
    <div id="radar-stats" class="radar-stats"></div>
    <details class="config" id="mailbox-controls"><summary>Check emails on your computer</summary>
      <p>Download the helper, extract the ZIP, and open <strong>Start helper.bat</strong> on Windows 10 or 11. Keep it running while checking emails. Your network must allow outbound SMTP port 25.</p>
      <p><a href="/api/radar/mailbox/download">Download Windows helper</a> &middot; <a href="/api/radar/mailbox/download-source">Download Python helper for other systems</a></p>
      <p>Create a connection code here and enter it in the helper. Then finish a Radar scan and start the computer checks below. Use this same browser to see your helper's results and download them.</p>
      <div class="radar-actions"><button id="mailbox-pair" type="button">Connect my computer</button><button id="mailbox-start" type="button" disabled>Check emails on my computer</button><button id="mailbox-pause" type="button" disabled>Pause computer checks</button><button id="mailbox-disconnect" type="button" disabled>Disconnect my computer</button></div>
      <div id="mailbox-code-panel" hidden><label for="mailbox-code">Connection code (valid for five minutes)</label><input id="mailbox-code" readonly autocomplete="off" spellcheck="false"><p>Enter this code only in your own helper. It connects a computer to this browser.</p></div>
      <p id="mailbox-status" role="status">Loading your computer connection...</p><p id="mailbox-notice" role="status"></p>
      <p class="muted">Each browser has its own workspace for spreadsheets, verification checks, Radar scans, and helper results. Mac and Linux users need Python and their own compatible Reacher binary.</p>
    </details>
    <h3 style="font-size:14px">Where the opportunities are</h3>
    <p class="muted">Each percentage uses assessed businesses only. Unknown and not-found results are shown separately and earn no points.</p>
    <div class="radar-insights">
      <div class="radar-chart-panel" aria-labelledby="radar-chart-heading">
        <h4 id="radar-chart-heading">Opportunity profile</h4>
        <p class="muted">Your business data across five opportunity categories.</p>
        <div id="radar-chart" class="radar-chart" aria-busy="true"></div>
        <div class="radar-chart-legend"><span><i class="chart-legend-findings" aria-hidden="true"></i>Businesses with a finding</span><span><i class="chart-legend-coverage" aria-hidden="true"></i>Assessment coverage</span></div>
        <p id="radar-chart-description" class="radar-chart-note">Scale: 0-100%. Finding rate uses assessed businesses; coverage uses all businesses. Unassessed categories are left unplotted.</p>
      </div>
      <div id="radar-distribution" class="radar-distribution"></div>
    </div>
    <details class="config"><summary>Strict audit rules and what the score means</summary><div id="radar-policy"></div><p class="muted">Confirmed third-party booking scores automatically, including embedded widgets. UI, UX and layout scores require reproduced findings. Review signals and unmeasured conditions earn no automatic issue points. A sampled pass describes the checks performed; it does not certify the whole website.</p></details>
    <p class="muted"><a href="/settings">Manage the shared Tavily key and view remaining search credits</a></p>
    <details class="config"><summary>Scoring weights and verification settings</summary>
      <form id="radar-settings"><div class="radar-settings-grid">${Object.entries(dimensions).map(([key,label])=>`<label>${label} weight<input name="weight_${key}" type="number" min="0" max="100" step="1" required></label>`).join('')}
        <label>Golden opportunity minimum<input name="golden_score" type="number" min="0" max="100" required></label>
        <label>Golden minimum coverage %<input name="minimum_coverage" type="number" min="0" max="100" required></label>
        <label>Results valid for days<input name="fresh_days" type="number" min="1" max="90" required></label></div>
        <div class="radar-checks"><label><input name="browser" type="checkbox"> Render mobile and desktop audits</label><label><input name="search" type="checkbox"> Search for LinkedIn candidates</label><label><input name="email" type="checkbox"> Check business emails</label><label><input name="allow_role_accounts" type="checkbox"> Allow SMTP-supported role-only risks such as info@</label></div>
        <p class="muted">Without a mailbox service, email checks validate format and public domain mail-routing records. A basic pass does not confirm an inbox exists and does not qualify an email as campaign-ready.</p>
        <p class="muted">Weights must total 100. App availability is one category: either Android or iOS listed means zero app points; neither listed on checked website pages earns the app weight once. Failed website checks remain unknown and unscored. Golden opportunities require supported email, business phone, website and ZIP, plus the score and coverage thresholds.</p>
        <button type="submit">Save settings</button><span id="radar-settings-notice" class="notice" role="status"></span>
      </form>
    </details><hr class="radar-rule">
    <details id="independent-search" class="config" hidden><summary>Search collected pages and links</summary>
      <p id="independent-search-stats" class="muted"></p>
      <p class="muted">Your crawler starts from business websites and follows public links within a limited page budget. Its queue can grow across business sites and directories. Search covers only collected data. An observed link does not mean its destination was fetched or its identity confirmed.</p>
      <form id="independent-search-form" class="independent-search-form"><label for="independent-search-query">Search your collection</label>
        <input id="independent-search-query" type="search" maxlength="500" required placeholder="Business or owner name" aria-describedby="independent-search-notice">
        <button type="submit">Search collection</button></form>
      <p id="independent-search-notice" role="status" aria-live="polite"></p><div id="independent-search-results"></div>
    </details>
    <h3 id="radar-results-heading" tabindex="-1" style="font-size:14px">Choose leads for your campaign</h3>
    <div id="radar-category-selection" class="radar-category-selection" hidden><p id="radar-category-notice" role="status"></p><button type="button" id="radar-clear-category">Show all categories</button></div>
    <div class="radar-filters">
      <label>Company or location<input id="radar-q" type="search" placeholder="Search leads"></label>
      <label>City, state or ZIP<input id="radar-location" type="search" placeholder="Any location"></label>
      <label>Minimum score<input id="radar-min" type="number" value="0" min="0" max="100"></label>
      <label>Maximum score<input id="radar-max" type="number" value="100" min="0" max="100"></label>
      <label>Minimum assessed %<input id="radar-coverage" type="number" value="0" min="0" max="100"></label>
      <label>Pain point<select id="radar-pain"><option value="">All pain points</option>${Object.entries(dimensions).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select></label>
      <label>Email result<select id="radar-email"><option value="">All email results</option>${['safe','risky','basic_pass','invalid','unknown','not_configured','not_checked'].map(v=>`<option value="${v}">${v==='basic_pass'?'Basic pass (inbox unverified)':v.replaceAll('_',' ')}</option>`).join('')}</select></label>
    </div>
    <div class="radar-checks"><label><input id="radar-ready" type="checkbox"> Campaign-ready contacts only</label><label><input id="radar-golden" type="checkbox"> Golden opportunities only</label><label><input id="radar-dedupe" type="checkbox" checked> One lead per email in preview and export</label></div>
    <div class="radar-actions"><button id="radar-golden-preset">Show golden opportunities</button><button id="radar-all">Show all assessed leads</button><button id="radar-export" disabled>Export matching CSV</button><span id="radar-matches" class="muted" role="status"></span></div>
    <div id="radar-leads" class="list"></div>
    <div class="pager"><button id="radar-prev">Previous</button><span id="radar-page" class="muted"></span><button id="radar-next">Next</button></div>`;
  const main = document.querySelector('main');
  const review = $('rows')?.closest('section');
  main.insertBefore(section, review || null);
  // Put the primary discovery workflow first and keep optional tools together.
  const overview=document.createElement('div');overview.className='radar-overview';
  section.prepend(overview);
  overview.append(section.querySelector('.radar-heading'),section.querySelector('.radar-actions'),$('radar-state'));
  const scanSummary=document.createElement('div');scanSummary.className='radar-scan-summary';
  scanSummary.innerHTML='<p id="radar-summary-status" role="status">Loading scan summary...</p><span id="radar-search-label"></span>';
  const scanDetails=document.createElement('details');scanDetails.className='config radar-run-details';
  scanDetails.innerHTML='<summary>Scan details</summary>';
  const scanState=$('radar-state');scanState.before(scanSummary,scanDetails);scanDetails.append(scanState);
  const kicker=document.createElement('span');kicker.className='section-kicker';kicker.textContent='FROM EVIDENCE TO OPPORTUNITY';
  $('radar-heading').before(kicker);
  const tools=document.createElement('div');tools.className='radar-tools';
  tools.innerHTML='<h3>Tools & scan settings</h3>';
  section.querySelectorAll(':scope > details.config').forEach(element=>tools.append(element));
  const sharedLink=section.querySelector('a[href="/settings"]')?.closest('p');if(sharedLink)tools.append(sharedLink);
  section.querySelector(':scope > .radar-rule')?.remove();
  const results=document.createElement('div');results.className='radar-results-panel';
  const start=$('radar-results-heading');section.insertBefore(results,start);
  for(let element=start;element;){const next=element.nextElementSibling;results.append(element);if(element.classList.contains('pager'))break;element=next;}
  section.append(tools);
  $('radar-stats').setAttribute('aria-busy','true');
  $('radar-stats').innerHTML=Array.from({length:4},()=>'<div class="ui-skeleton" aria-hidden="true"></div>').join('');
  let visibleRowsSignature=null;
  let chartSignature='',chartFrame=0,previousChartValues=null;
  const reducedChartMotion=matchMedia('(prefers-reduced-motion: reduce)');
  let page=1,total=0,settings=null,settingsDirty=false,settingsSignature='',poll,debounce,loading=false,pending=false,sequence=0,manualRules={};
  const fields = {'radar-q':'q','radar-location':'location','radar-min':'min_score','radar-max':'max_score','radar-coverage':'min_coverage','radar-pain':'pain','radar-email':'email_status'};
  const checks = {'radar-ready':'ready','radar-golden':'golden','radar-dedupe':'dedupe'};
  const query = () => {
    const p = new URLSearchParams();
    Object.entries(fields).forEach(([id,name])=>{if($(id).value)p.set(name,$(id).value)});
    Object.entries(checks).forEach(([id,name])=>p.set(name,$(id).checked?'1':'0'));
    return p;
  };
  async function request(url,body){
    const headers={'X-Verifier-UI':'1'};
    if(body!==undefined)Object.assign(headers,{'Content-Type':'application/json','X-Mailbox-UI':'1'});
    const reply=await fetch(url,body===undefined?{headers}:{method:'POST',headers,body:JSON.stringify(body)});
    const data=await reply.json();if(!reply.ok)throw Error(data.error||`HTTP ${reply.status}`);return data;
  }
  function link(url,label){
    try{const u=new URL(url,location.origin);if(!['https:','http:'].includes(u.protocol))return '';return `<a href="${escape(u.href)}" target="_blank" rel="noopener noreferrer">${escape(label||u.hostname)}</a>`}catch{return ''}
  }
  const badge = text => `<span class="badge">${escape(({issue:'Confirmed finding',clear:'Sampled checks passed',review:'Needs review',unknown:'Not assessed'})[text]||String(text).replaceAll('_',' '))}</span>`;
  function renderHelper(m){
    if(!m?.personal)return;
    $('mailbox-status').textContent=m.configured?`${m.device_name}: ${m.online?'online':'offline'}. ${m.checked} of ${m.total} unique emails checked for the current scan. ${m.active?'Computer checks are enabled for this scan.':'Start computer checks after completing the Radar scan.'}`:'No computer connected to this browser yet.';
    $('mailbox-start').disabled=!m.configured||!m.scan_ready||m.active;
    $('mailbox-pause').disabled=!m.active;
    $('mailbox-disconnect').disabled=!m.configured;
    if(!m.pair_pending){$('mailbox-code-panel').hidden=true;$('mailbox-code').value='';}
  }
  const appResult = data => ({both:'Android and iOS',android_only:'Android only',ios_only:'iOS only',none:'No app listed',unknown:'Not assessed'})[data?.availability]||'Not assessed';
  function sourceLinks(urls){return `<div class="radar-links">${(urls||[]).filter(Boolean).map((u,i)=>link(u,`View checked page ${i+1}`)).join(' ')}</div>`}
  function renderRadarChart(summary){
    const axes=summary.dimensions;
    const signature=JSON.stringify([summary.total,axes]);
    if(signature===chartSignature)return;
    chartSignature=signature;cancelAnimationFrame(chartFrame);
    const container=$('radar-chart');
    const focusKey=container.contains(document.activeElement)?document.activeElement.dataset.radarCategory:null;
    const center=[280,230],radius=130;
    const point=(index,value)=>{const angle=-Math.PI/2+index*Math.PI*2/5;return [center[0]+Math.cos(angle)*radius*value/100,center[1]+Math.sin(angle)*radius*value/100];};
    const points=values=>values.map((value,index)=>point(index,value).map(n=>n.toFixed(2)).join(',')).join(' ');
    const findings=axes.map(axis=>axis.assessed?axis.percent:null);
    const coverage=axes.map(axis=>summary.total?Math.round(axis.assessed*1000/summary.total)/10:null);
    const completeShape=findings.every(value=>value!==null);
    const labels={apps:['Mobile app','availability'],booking:['Third-party','booking'],mobile:['Responsive','layout'],ui:['Visual','usability'],ux:['User','experience']};
    const grid=[25,50,75,100].map(level=>`<polygon points="${points(axes.map(()=>level))}" class="chart-grid-ring"/><text x="286" y="${230-radius*level/100-5}" class="chart-grid-number">${level}%</text>`).join('');
    const spokes=axes.map((axis,index)=>{const end=point(index,100);return `<line x1="280" y1="230" x2="${end[0]}" y2="${end[1]}" class="chart-spoke" data-chart-axis="${escape(axis.key)}"/>`;}).join('');
    const chartLabels=axes.map((axis,index)=>{
      const finding=axis.assessed?axis.percent+'%':'Unassessed';
      const accessible=`${axis.label}: ${axis.issues} findings in ${axis.assessed} assessed businesses. ${axis.unknown} unknown. Show matching businesses.`;
      return `<button type="button" class="chart-axis-label chart-axis-${index}" data-radar-category="${escape(axis.key)}" aria-controls="radar-leads" aria-pressed="${$('radar-pain').value===axis.key}" aria-label="${escape(accessible)}"><span>${labels[axis.key].map(escape).join('<br>')}</span><strong>${finding}</strong></button>`;
    }).join('');
    const markers=findings.map((value,index)=>value===null?'':`<circle class="chart-finding-point" data-chart-point="${index}" r="4"><title>${escape(axes[index].label)}: ${value}% (${axes[index].issues} of ${axes[index].assessed} assessed)</title></circle>`).join('');
    container.innerHTML=`<svg viewBox="0 0 560 470" role="img" aria-label="Five-axis opportunity radar chart" aria-describedby="radar-chart-description"><g class="chart-grid">${grid}${spokes}</g><polygon class="chart-coverage-area"/><path class="chart-findings-line"/><polygon class="chart-findings-area" ${completeShape?'':'hidden'}/>${markers}</svg>${chartLabels}${axes.some(axis=>axis.assessed)?'':'<p class="radar-chart-empty">No assessed data yet</p>'}`;
    container.setAttribute('aria-busy','false');
    const svg=container.querySelector('svg');
    const from=previousChartValues||{findings:axes.map(()=>0),coverage:axes.map(()=>0)};
    const draw=progress=>{
      const interpolate=(target,old)=>target.map((value,index)=>value===null?null:(old[index]??0)+(value-(old[index]??0))*progress);
      const currentFindings=interpolate(findings,from.findings),currentCoverage=interpolate(coverage,from.coverage);
      const area=svg.querySelector('.chart-coverage-area');
      area.setAttribute('points',points(currentCoverage.map(value=>value??0)));
      area.style.display=summary.total?'':'none';
      const findingArea=svg.querySelector('.chart-findings-area');
      findingArea.setAttribute('points',points(currentFindings.map(value=>value??0)));
      const segments=currentFindings.map((value,index)=>{
        const next=(index+1)%5;
        return value!==null&&currentFindings[next]!==null?`M${point(index,value).join(',')} L${point(next,currentFindings[next]).join(',')}`:'';
      }).join(' ');
      svg.querySelector('.chart-findings-line').setAttribute('d',segments);
      svg.querySelectorAll('[data-chart-point]').forEach(marker=>{const index=Number(marker.dataset.chartPoint),p=point(index,currentFindings[index]);marker.setAttribute('cx',p[0]);marker.setAttribute('cy',p[1]);});
    };
    previousChartValues={findings,coverage};
    if(reducedChartMotion.matches)draw(1);
    else{
      const started=performance.now();
      const animate=now=>{const time=Math.min((now-started)/500,1);draw(reducedChartMotion.matches?1:1-Math.pow(1-time,3));if(time<1&&!reducedChartMotion.matches)chartFrame=requestAnimationFrame(animate);};
      draw(0);chartFrame=requestAnimationFrame(animate);
    }
    showCategorySelection();
    if(focusKey)container.querySelector(`[data-radar-category="${focusKey}"]`)?.focus({preventScroll:true});
  }
  const yesNo = value => value===true?'Yes':value===false?'No':'Not assessed';
  function emailReasoning(v){
    const facts=[['Address format passed',yesNo(v.syntax?.is_valid_syntax)],['Domain mail-routing records found',yesNo(v.mx?.routing_found??v.mx?.accepts_mail)],['Mailbox accepted the check',yesNo(v.smtp?.is_deliverable)],['Accepts every address at this domain',yesNo(v.smtp?.is_catch_all)],['Disposable address',yesNo(v.misc?.is_disposable)],['Shared role address',yesNo(v.misc?.is_role_account)]];
    return `<details><summary>Why this email result?</summary><ul class="radar-reasons">${facts.map(([label,value])=>`<li><strong>${label}:</strong> ${value}</li>`).join('')}</ul><p class="muted">${escape(v.reason)}</p></details>`;
  }
  function reasoning(b){
    const data=b.data||{};
    const findings=(data.findings||[]).map(f=>`<li><strong>${escape(f.rule)}</strong>${f.width?` · ${escape(f.width)}px screen`:''}<p>${escape(f.observed)}</p><p><strong>Customer impact:</strong> ${escape(f.impact)}</p><small>${escape(f.confidence)}</small></li>`).join('');
    const booking=b.key==='booking'&&b.state==='issue'?'<p><strong>Why it scores:</strong> Appointments depend on an external booking platform. Your automatic third-party booking rule applies even when the widget stays inside the website.</p>':'';
    return `<details><summary>Reasoning and audit scope</summary>${booking}${findings?`<ul class="radar-reasons">${findings}</ul>`:''}${data.scope?`<p><strong>Where we checked:</strong> ${escape(data.scope)}</p>`:''}${data.checks?.length?`<p><strong>Rules applied:</strong></p><ul>${data.checks.map(x=>`<li>${escape(x)}</li>`).join('')}</ul>`:''}${data.limitations?`<p class="muted">${escape(data.limitations)}</p>`:''}${!findings&&!booking&&!data.scope?'<p class="muted">The explanation and checked-page links above describe the evidence available for this result.</p>':''}</details>`;
  }
  function linkedin(item,label){
    return `<h4>${label} LinkedIn ${badge(item.status)}</h4><p class="muted">${escape(item.reason)}</p>${item.url?link(item.url,'Open confirmed profile'):''}${(item.candidates||[]).map(c=>`<div class="radar-candidate">${link(c.url,c.title||'Review profile')} ${badge(c.confidence||'candidate')}<small>${escape(c.description)}${'name_match' in c?` · Name: ${c.name_match?'matched':'unconfirmed'} · Location: ${c.location_match?'matched':'unconfirmed'} · Website: ${c.domain_match?'matched':'unconfirmed'}`:''}</small></div>`).join('')}`;
  }
  function opportunityEvidence(item){
    if(item.key==='booking'){
      return escape(item.state==='issue'?'Using third-party booking':item.state==='review'?'Booking needs review':'Third-party booking not confirmed');
    }
    return `${escape(item.reason)}${sourceLinks(item.evidence)}${item.data?.app_url?link(item.data.app_url,'Open app listing'):''}${(item.data?.candidates||[]).map(c=>`<div>${link(c.url,c.title||'Review candidate')}</div>`).join('')}${reasoning(item)}`;
  }
  function lead(r){
    const email=r.contacts.companyemail;
    return `<details class="row radar-lead" data-row="${r.row_id}"><summary><span class="name">${escape(r.company)}<small class="muted"> · ${escape([r.city,r.state].filter(Boolean).join(', '))}</small></span><span class="radar-score">${r.score} / 100<small>${r.coverage}% assessed</small></span><span class="badges">${badge(r.golden?'Golden opportunity':r.campaign_ready?'Campaign ready':'Contact review needed')}${badge('Email: '+email.state)}</span></summary><div class="details">
      <p class="muted">${escape(r.eligibility_reasons.length?r.eligibility_reasons.join(' · '):'Required campaign contact checks passed.')} · Checked ${escape(r.checked_at)}</p>
      <h3>Contact qualification</h3><div class="radar-contacts">${Object.entries(r.contacts).map(([role,c])=>`<div class="radar-contact"><strong>${escape({companyemail:'Business email',companyphone:'Business phone',companywebsite:'Website',zipcode:'ZIP / postal code'}[role])} ${badge(c.supported?'supported':c.state)}</strong>${escape(c.value||'Missing')}<small>${escape(c.verification?.reason||'Supported means published by a matched source; phone reachability is not tested.')}</small>${c.verification?emailReasoning(c.verification):sourceLinks(c.evidence)}</div>`).join('')}</div>
      <h3>Evidence and score breakdown</h3><div class="radar-table-wrap"><table class="radar-table"><thead><tr><th>Opportunity</th><th>Result</th><th>Points</th><th>Why and evidence</th></tr></thead><tbody>${r.breakdown.map(b=>`<tr><td>${escape(b.label)}</td><td>${badge(b.key==='apps'?appResult(b.data):b.state)}${b.data?.manual?' · Owner reviewed':''}</td><td>${b.points} / ${b.weight}</td><td>${opportunityEvidence(b)}</td></tr>`).join('')}</tbody></table></div>
      <h3>Rendered website evidence</h3><p class="muted">${escape(r.browser.reason)}. Screenshots support the measured findings; complete customer journeys and aesthetic quality need human assessment.</p><div class="radar-links">${(r.browser.screenshots||[]).map(s=>link('/api/radar/evidence?file='+encodeURIComponent(s.file),`${s.width}px ${s.width<=390?'phone':s.width<=1024?'tablet':'desktop'} screenshot`)).join(' ')}</div>
      ${linkedin(r.linkedin.company,'Company')}${linkedin(r.linkedin.owner,'Owner')}
      <details class="config"><summary>Review an opportunity or confirm a LinkedIn match</summary><p class="muted">Confirm only what you have checked. App points follow website labels automatically. Subjective design judgments require an explanation and source. Reviews are retained for this exact sheet and expire with the configured freshness period.</p>
        <form class="radar-review" data-row="${r.row_id}"><label>Review area<select name="dimension">${Object.entries(dimensions).filter(([k])=>k!=='apps'&&(k!=='booking'||r.observations.booking.state!=='issue')).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}<option value="linkedin_company">Company LinkedIn identity</option><option value="linkedin_owner">Owner LinkedIn identity</option></select></label><label>Finding<select name="state"><option value="unknown">Unknown / unconfirmed</option><option value="issue">Confirmed issue</option><option value="clear">Checked: no issue found</option></select></label><label class="wide">Evidence URL<input name="url" type="url" required placeholder="https://…"></label><label class="wide">What you verified<textarea name="note" minlength="10" maxlength="1000" required></textarea></label><div class="radar-review-fields wide" hidden><label>Rule checked<select name="review_rule"></select></label><label>Screen width in pixels<input name="viewport" type="number" min="320" max="2560" value="390"></label><label class="wide">Effect on the customer<textarea name="impact" minlength="15" maxlength="1000"></textarea></label><label class="wide"><span><input name="repeat_checked" type="checkbox"> I repeated the observation before confirming it</span></label></div><button type="submit">Save reviewed evidence</button><button type="button" data-reset-review="${r.row_id}">Reset selected opportunity review</button><span class="notice wide" role="status"></span></form>
      </details></div></details>`;
  }
  function render(data){
    section.dataset.state=data.state;
    $('radar-leads').setAttribute('aria-busy','false');
    $('radar-stats').setAttribute('aria-busy','false');
    renderHelper(data.mailbox_helper);
    settings=data.settings;
    manualRules=data.audit_policy?.manual_rules||{};
    $('radar-policy').innerHTML=(data.audit_policy?.rules||[]).map(rule=>`<div class="radar-policy-rule"><h4>${escape(rule.title)}</h4><p>${escape(rule.rule)}</p><p class="muted">${escape(rule.basis)} ${rule.url?link(rule.url,'Read the related guidance'):''}</p></div>`).join('');
    const signature=JSON.stringify(settings);
    if(signature!==settingsSignature&&!settingsDirty){
      const form=$('radar-settings');Object.entries(settings.weights).forEach(([k,v])=>form.elements['weight_'+k].value=v);
      ['golden_score','minimum_coverage','fresh_days'].forEach(k=>form.elements[k].value=settings[k]);
      ['browser','search','email','allow_role_accounts'].forEach(k=>form.elements[k].checked=settings[k]);settingsSignature=signature;
    }
    const phase={websites:'Checking public websites',profiles:'Verifying spreadsheet fields',radar_email:'Verifying business emails',search_index:'Collecting pages for independent search',radar:'Assessing opportunities'}[data.progress?.phase]||'Preparing the scan';
    const states={needs_checks:'Run verification on this spreadsheet first. The main Run button can include the radar.',not_run:'Ready for an opportunity scan. No radar results yet.',running:`${phase}: ${data.progress?.done||0} of ${data.progress?.total||0}. Completed results are available as checks finish.`,paused:'Scan paused. Completed website and email checks are saved; Resume continues pending work.',stale:'The source, verification run or settings changed. Run the radar again.',expired:'These results exceeded the freshness period. Run checks and the radar again.',interrupted:'The last scan was interrupted. Resume to continue from saved progress.',incomplete:'The saved scan is incomplete. Start a new scan.',error:'The radar scan failed. '+data.error,complete:`Completed ${data.completed_at}. Scores count supported pain points; coverage shows how much was assessed.`};
    $('radar-state').textContent=(states[data.state]||data.state)+` ${data.mailbox_helper?.configured?'Computer mailbox checks enabled; format/domain checks alone are not campaign-ready.':data.capabilities.reacher_configured?'Mailbox verification service configured.':'Basic email format and domain checks enabled. Inbox existence is not checked; basic passes are not campaign-ready.'} ${data.capabilities.browser_installed?'':'Browser dependencies are unavailable.'} Search: ${data.capabilities.search_provider}.`;
    if(data.search_status?.policy==='hybrid')$('radar-state').textContent+=` Active search: ${data.search_status.active_provider==='tavily'?'Tavily':'independent collection'}. ${data.search_status.fallback_reason||''}${data.search_status.retry_at?' Tavily will be tried again after '+new Date(data.search_status.retry_at).toLocaleString()+'.':''}`;
    if(data.mailbox_helper?.configured){const m=data.mailbox_helper;$('radar-state').textContent+=` Computer mailbox helper: ${m.online?'online':'offline'}. ${m.checked} of ${m.total} unique emails checked for this scan. Keep the helper running on your computer; blocked SMTP and catch-all results stay inconclusive or risky.`;}
    $('independent-search').hidden=!data.search_index;
    if(data.search_index){const i=data.search_index;$('independent-search-stats').textContent=`${i.pages} collected ${i.pages===1?'page':'pages'} · ${i.links} observed ${i.links===1?'link':'links'} · ${i.sites} website ${i.sites===1?'crawl':'crawls'} saved. Collection searches use no search API.`}
    $('radar-run').disabled=['running','needs_checks'].includes(data.state);
    $('radar-summary-status').textContent=data.state==='complete'?`Scan complete · ${data.summary.total.toLocaleString()} businesses assessed`:data.state==='running'?`Scan in progress · ${data.progress.done} of ${data.progress.total}`:(states[data.state]||data.state);
    $('radar-search-label').textContent=!data.settings.search?'Discovery disabled':data.search_status?.active_provider==='tavily'?'Tavily search':'Collection search';
    $('radar-stop').hidden=data.state!=='running';
    $('radar-resume').hidden=data.state==='running'||!data.scan?.resumable;
    $('radar-stop').disabled=data.state!=='running'||data.progress?.stop_requested;
    $('radar-stop').textContent=data.progress?.stop_requested?'Stopping…':'Stop scan';
    $('radar-resume').disabled=data.state==='running'||!data.scan?.resumable;
    if(data.partial)$('radar-state').textContent+=` Partial results: ${data.processed_leads} of ${data.source_rows} leads. Pending emails are not campaign-ready.`;
    if(data.last_verified_email)$('radar-state').textContent+=` Last checked email: ${data.last_verified_email}.`;
    $('radar-settings').querySelectorAll('input,button').forEach(el=>el.disabled=data.state==='running');
    const s=data.summary;
    $('radar-stats').innerHTML=[[s.total,'Leads assessed',data.partial?'Partial saved results':'Complete current snapshot'],[s.campaign_ready,'Campaign-ready contacts','Email, phone, website and ZIP'],[s.golden,'Golden opportunities','Qualified contacts + score + coverage'],[s.mean_coverage+'%','Average assessment coverage','Unknown checks stay unscored']].map(([v,l,n])=>`<div class="radar-stat"><span>${l}</span><strong>${v}</strong><small>${n}</small></div>`).join('');
    const focusedCategory=$('radar-distribution').contains(document.activeElement)?document.activeElement?.dataset.radarCategory:null;
    $('radar-distribution').innerHTML=s.dimensions.map(d=>`<button type="button" class="radar-axis" data-radar-category="${escape(d.key)}" aria-pressed="${$('radar-pain').value===d.key}" aria-controls="radar-leads"><span class="radar-axis-top"><span class="radar-category-icon">${categoryIcon(d.key)}</span><span class="radar-axis-title">${escape(d.label)}</span><strong class="${d.percent===null?'unassessed':''}">${d.percent===null?'Unassessed':d.percent+'%'}</strong></span><meter min="0" max="100" value="${d.percent||0}" aria-hidden="true">${d.percent||0}%</meter><small>${d.issues} issues / ${d.assessed} assessed · ${d.unknown} unknown or unconfirmed</small><span class="radar-category-link">View ${d.issues} matching businesses</span></button>`).join('');
    if(focusedCategory)$('radar-distribution').querySelector(`[data-radar-category="${focusedCategory}"]`)?.focus({preventScroll:true});
    renderRadarChart(s);
    total=data.total;
    const opened=new Set([...$('radar-leads').querySelectorAll('details.radar-lead[open]')].map(el=>el.dataset.row));
    // Avoid destroying an in-progress evidence review during background polling.
    const nextRowsSignature=JSON.stringify([data.state,data.rows]);
    if(!$('radar-leads').contains(document.activeElement)&&visibleRowsSignature!==nextRowsSignature){
      $('radar-leads').innerHTML=data.rows.length?data.rows.map(lead).join(''):`<div class="empty">${data.state==='complete'?'No leads match these filters. Adjust the score, qualification or email filters.':'A completed current radar scan will appear here.'}</div>`;
      $('radar-leads').querySelectorAll('details.radar-lead').forEach(el=>el.open=opened.has(el.dataset.row));
      visibleRowsSignature=nextRowsSignature;
      window.dispatchEvent(new Event('workspace:results'));
    }
    $('radar-matches').textContent=`${total} matching leads · ${data.filtered.campaign_ready} campaign ready · ${data.filtered.golden} golden`;
    $('radar-export').disabled=(data.state!=='complete'&&!data.partial)||!total;
    $('radar-export').textContent=`Export ${data.partial?'partial matching':'matching'} CSV (${total})`;
    const pages=Math.max(1,Math.ceil(total/20));$('radar-page').textContent=`Page ${page} of ${pages}`;
    $('radar-prev').disabled=page<=1;$('radar-next').disabled=page>=pages;
  }
  async function refresh(){
    if(loading){pending=true;return}loading=true;const mine=++sequence;clearTimeout(poll);
    try{const p=query();p.set('page',page);p.set('size',20);const data=await request('/api/radar?'+p);if(mine===sequence)render(data);poll=setTimeout(refresh,data.state==='running'?1800:8000)}
    catch(error){$('radar-leads').setAttribute('aria-busy','false');showScanError(error);$('radar-export').disabled=true;poll=setTimeout(refresh,8000)}finally{loading=false;if(pending){pending=false;refresh()}}
  }
  function showScanError(error){
    $('radar-state').textContent=error.message;
    $('radar-summary-status').textContent=error.message;
    if($('radar-stats').getAttribute('aria-busy')==='true'){
      $('radar-stats').setAttribute('aria-busy','false');
      $('radar-stats').innerHTML='<p class="muted">Scan statistics are unavailable. Retrying shortly.</p>';
    }
  }
  function showCategorySelection(){
    const selected=$('radar-pain').value;
    $('radar-category-selection').hidden=!selected;
    $('radar-category-notice').textContent=selected?`Showing businesses with ${dimensions[selected].toLowerCase()} findings.`:'';
    section.querySelectorAll('[data-radar-category]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.radarCategory===selected)));
    $('radar-chart').querySelectorAll('[data-chart-axis]').forEach(axis=>axis.setAttribute('data-selected',String(axis.dataset.chartAxis===selected)));
  }
  const refilter=()=>{page=1;sequence++;$('radar-export').disabled=true;$('radar-leads').setAttribute('aria-busy','true');showCategorySelection();clearTimeout(debounce);debounce=setTimeout(refresh,250)};
  const selectCategory=event=>{
    const button=event.target.closest('[data-radar-category]');if(!button)return;
    // Tiles summarize the entire scan, so start with every matching business.
    Object.keys(fields).forEach(id=>$(id).value=id==='radar-min'||id==='radar-coverage'?'0':id==='radar-max'?'100':'');
    $('radar-pain').value=button.dataset.radarCategory;
    Object.keys(checks).forEach(id=>$(id).checked=false);
    refilter();$('radar-results-heading').focus();$('radar-results-heading').scrollIntoView({block:'start'});
  };
  $('radar-distribution').onclick=selectCategory;
  $('radar-chart').onclick=selectCategory;
  $('radar-clear-category').onclick=()=>{$('radar-pain').value='';refilter()};
  Object.keys(fields).forEach(id=>$(id).addEventListener('input',refilter));
  Object.keys(checks).forEach(id=>$(id).addEventListener('change',refilter));
  $('radar-run').onclick=async()=>{try{await request('/api/radar/run',{});await refresh();if(typeof summary==='function')await summary()}catch(error){showScanError(error)}};
  $('independent-search-form').onsubmit=async event=>{
    event.preventDefault();const form=event.currentTarget,button=form.querySelector('button'),notice=$('independent-search-notice'),results=$('independent-search-results');
    button.disabled=true;form.setAttribute('aria-busy','true');notice.textContent='Searching collected pages…';results.replaceChildren();
    try{const data=await request('/api/radar/search?'+new URLSearchParams({q:$('independent-search-query').value}));
      notice.textContent=data.results.length?`${data.results.length} result(s) from your collection.`:'No match in collected pages and links. The wider web was not searched.';
      results.innerHTML=data.results.map(r=>`<div class="radar-candidate">${link(r.url,r.title)} ${badge(r.target_fetched?'Collected page':'Observed link')}<p>${escape(r.description)}</p><small>Collected ${escape(new Date(r.collected_at).toLocaleString())} · ${link(r.source_url,'Source page')}</small></div>`).join('');
    }catch(error){notice.textContent=error.message}finally{button.disabled=false;form.removeAttribute('aria-busy')}
  };
  for(const [id,action] of [['radar-stop','stop'],['radar-resume','resume']])$(id).onclick=async()=>{try{await request('/api/scan/'+action,{});await refresh();if(typeof summary==='function')await summary()}catch(error){showScanError(error)}};
  $('radar-export').onclick=()=>{location.href='/api/radar/export?'+query()};
  $('radar-golden-preset').onclick=()=>{$('radar-ready').checked=true;$('radar-golden').checked=true;$('radar-min').value=settings?.golden_score??60;$('radar-coverage').value=settings?.minimum_coverage??60;refilter()};
  $('radar-all').onclick=()=>{Object.keys(fields).forEach(id=>$(id).value=id==='radar-min'||id==='radar-coverage'?'0':id==='radar-max'?'100':'');$('radar-ready').checked=false;$('radar-golden').checked=false;refilter()};
  $('radar-prev').onclick=()=>{if(page>1){page--;refresh()}};$('radar-next').onclick=()=>{if(page*20<total){page++;refresh()}};
  $('radar-settings').oninput=()=>{settingsDirty=true};
  $('radar-settings').onsubmit=async event=>{event.preventDefault();const f=event.target;const payload={weights:{}};Object.keys(dimensions).forEach(k=>payload.weights[k]=Number(f.elements['weight_'+k].value));['golden_score','minimum_coverage','fresh_days'].forEach(k=>payload[k]=Number(f.elements[k].value));['browser','search','email','allow_role_accounts'].forEach(k=>payload[k]=f.elements[k].checked);try{const data=await request('/api/radar/settings',payload);settingsDirty=false;$('radar-settings-notice').textContent=data.message;await refresh()}catch(e){$('radar-settings-notice').textContent=e.message}};
  $('radar-leads').onchange=event=>{const f=event.target.closest('form.radar-review');if(!f||!['dimension','state'].includes(event.target.name))return;const rules=manualRules[f.elements.dimension.value];const active=Boolean(rules)&&['issue','clear'].includes(f.elements.state.value);f.querySelector('.radar-review-fields').hidden=!active;for(const name of ['review_rule','viewport','impact','repeat_checked'])f.elements[name].required=active;f.elements.review_rule.innerHTML=Object.entries(rules||{}).map(([k,v])=>`<option value="${escape(k)}">${escape(v)}</option>`).join('')};
  $('radar-leads').onsubmit=async event=>{const f=event.target.closest('form.radar-review');if(!f)return;event.preventDefault();const payload=Object.fromEntries(new FormData(f));payload.row_id=Number(f.dataset.row);payload.viewport=Number(f.elements.viewport.value);payload.repeat_checked=f.elements.repeat_checked.checked;try{await request('/api/radar/review',payload);f.querySelector('.notice').textContent='Saved. Score and qualification refreshed.';document.activeElement?.blur();await refresh()}catch(e){f.querySelector('.notice').textContent=e.message}};
  $('radar-leads').onclick=async event=>{const button=event.target.closest('[data-reset-review]');if(!button)return;const f=button.closest('form');try{await request('/api/radar/review',{row_id:Number(f.dataset.row),dimension:f.elements.dimension.value,remove:true});document.activeElement?.blur();await refresh()}catch(e){f.querySelector('.notice').textContent=e.message}};
  window.addEventListener('radar-refresh',refresh);
  for(const [id,action] of [['mailbox-pair','pair'],['mailbox-start','start'],['mailbox-pause','pause'],['mailbox-disconnect','disconnect']])$(id).onclick=async()=>{
    const button=$(id);button.disabled=true;$('mailbox-notice').textContent='';
    try{const result=await request('/api/radar/mailbox/'+action,{});
      if(result.code){$('mailbox-code').value=result.code;$('mailbox-code-panel').hidden=false;$('mailbox-notice').textContent='Enter this code in your local helper within five minutes.';}
      else $('mailbox-notice').textContent=action==='start'?'Your helper will pick up these emails shortly.':action==='pause'?'Computer checks paused. Saved results remain available.':'Your computer is disconnected.';
      renderHelper(await request('/api/radar/mailbox/status'));await refresh();
    }catch(error){$('mailbox-notice').textContent=error.message}finally{if(action==='pair')button.disabled=false;}
  };
  request('/api/radar/mailbox/status').then(renderHelper).catch(error=>{$('mailbox-status').textContent=error.message}).finally(refresh);
})();
