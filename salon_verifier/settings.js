(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  let saved = false, busy = false, loadingUsage = false;
  const format = value => typeof value === 'number' ? value.toLocaleString() : 'Not reported';
  async function request(path, body) {
    const headers = {'X-Verifier-UI':'1'};
    const options = {cache:'no-store',headers};
    if(body) {
      Object.assign(headers,{'Content-Type':'application/json','X-Settings-UI':'1'});
      const password = $('settings-owner-password').value;
      if(password) headers.Authorization = 'Basic ' + btoa(String.fromCharCode(...new TextEncoder().encode('owner:' + password)));
      Object.assign(options,{method:'POST',body:JSON.stringify(body)});
    }
    const response = await fetch(path,options);
    const data = await response.json();
    if(!response.ok) throw Error(data.error || 'Could not load search settings. Try again.');
    return data;
  }
  function renderStatus(data) {
    saved = data.saved_in_settings;
    $('search-key-status').textContent = data.configured ? (saved ? 'Shared key saved. Everyone can use Tavily search.' : 'A server-configured API key is available to everyone.') : 'No Tavily API key configured. Search currently uses the independent collection.';
    $('settings-owner-field').hidden = !data.management_password_required;
    $('settings-owner-password').required = data.management_password_required;
    $('reset-tavily-key').disabled = !saved || busy;
  }
  async function loadUsage() {
    if(loadingUsage) return;
    loadingUsage = true; $('refresh-tavily-usage').disabled = true;
    try {
      const data = await request('/api/settings/search/usage');
      $('tavily-usage-details').hidden = !data.available;
      $('tavily-usage-state').textContent = data.available ? `Plan: ${data.plan_name}` : data.reason;
      if(data.available) {
        $('tavily-remaining').textContent = format(data.included_remaining);
        const progress=$('tavily-credit-progress');
        progress.hidden=typeof data.plan.limit!=='number'||data.plan.limit<=0||typeof data.plan.used!=='number';
        if(!progress.hidden){progress.max=data.plan.limit;progress.value=Math.min(data.plan.used,data.plan.limit);}
        $('tavily-basic-searches').textContent = data.included_remaining === null ? 'Tavily did not report a finite included allowance.' : `Approximately ${format(Math.floor(data.included_remaining))} basic searches left within your plan and key limits. Pay-as-you-go usage is shown separately.`;
        for(const name of ['key','plan','paygo']) $('tavily-' + name + '-budget').textContent = `${format(data[name].used)} / ${data[name].unlimited ? 'Unlimited' : format(data[name].limit)}`;
        $('tavily-usage-updated').textContent = 'Checked ' + new Date(data.checked_at * 1000).toLocaleString() + '. Includes usage outside this app.';
      }
    } catch(error) {
      $('tavily-usage-details').hidden = true;
      $('tavily-usage-state').textContent = error.message;
    } finally {loadingUsage = false; $('refresh-tavily-usage').disabled = false;}
  }
  async function save(action) {
    if(busy) return;
    busy = true;
    $('save-tavily-key').disabled = true; $('reset-tavily-key').disabled = true;
    $('settings-message').textContent = action === 'save' ? 'Checking key with Tavily...' : 'Restoring server defaults...';
    try {
      const data = await request('/api/settings/search',{action,api_key:action === 'save' ? $('tavily-key').value : ''});
      renderStatus(data);
      $('tavily-key').value = ''; $('tavily-key').type = 'password';
      $('settings-owner-password').value = '';
      $('toggle-tavily-key').textContent = 'Show key'; $('toggle-tavily-key').setAttribute('aria-pressed','false');
      $('settings-message').textContent = data.message;
      await loadUsage();
    } catch(error) {$('settings-message').textContent = error.message;}
    finally {busy = false; $('save-tavily-key').disabled = false; $('reset-tavily-key').disabled = !saved;}
  }
  $('search-key-form').addEventListener('submit',event => {event.preventDefault();save('save');});
  $('reset-tavily-key').addEventListener('click',() => {
    if(!$('settings-owner-field').hidden && !$('settings-owner-password').reportValidity()) return;
    save('reset');
  });
  $('toggle-tavily-key').addEventListener('click',() => {
    const show = $('tavily-key').type === 'password';
    $('tavily-key').type = show ? 'text' : 'password';
    $('toggle-tavily-key').textContent = show ? 'Hide key' : 'Show key';
    $('toggle-tavily-key').setAttribute('aria-pressed',String(show));
  });
  $('refresh-tavily-usage').addEventListener('click',loadUsage);
  request('/api/settings/search').then(renderStatus).catch(error => {$('search-key-status').textContent = error.message;});
  loadUsage();
  setInterval(() => {if(!document.hidden) loadUsage();},60000);
})();
