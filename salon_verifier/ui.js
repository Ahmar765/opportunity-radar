/* Small, local interactions. Content is usable even when motion is disabled. */
(() => {
  'use strict';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const timing = {duration:360,easing:'cubic-bezier(.2,.75,.25,1)',fill:'backwards'};
  function enter(nodes, stagger=35) {
    if(reduced.matches) return;
    [...nodes].slice(0,12).forEach((element,index) => {
      if(!element?.animate) return;
      element.animate([{opacity:.25,transform:'translateY(8px)'},{opacity:1,transform:'translateY(0)'}],{...timing,delay:Math.min(index*stagger,200)});
    });
  }
  enter(document.querySelectorAll('.workspace-header,main > .panel,.radar-overview,.radar-results-panel'));
  const navigation=document.querySelector('.app-nav');
  const current=navigation?.querySelector('[aria-current="page"]');
  if(navigation&&current&&matchMedia('(max-width:760px)').matches){
    navigation.scrollLeft=current.getBoundingClientRect().left-navigation.getBoundingClientRect().left-(navigation.clientWidth-current.offsetWidth)/2;
  }
  document.addEventListener('toggle', event => {
    const details = event.target;
    if(!(details instanceof HTMLDetailsElement) || !details.open) return;
    const content = details.querySelector(':scope > .details') || [...details.children].find(child => child.tagName !== 'SUMMARY');
    if(content) enter([content],0);
  },true);
  const previousCounts = new Map();
  function highlightCounts() {
    document.querySelectorAll('.radar-stat,.card,.quality-score').forEach(element => {
      const label = element.querySelector('span')?.textContent;
      const count = element.querySelector('strong');
      if(!label || !count) return;
      const value = count.textContent;
      if(previousCounts.get(label) !== value) {
        enter([count],0);
        previousCounts.set(label,value);
      }
    });
  }
  let scheduled = false;
  const observer = new MutationObserver(() => {
    if(scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => {scheduled=false;highlightCounts();});
  });
  ['radar-stats','quality-scores','total','reviewed','matches','issues'].forEach(id => {
    const element = document.getElementById(id);
    if(element) observer.observe(element,{subtree:true,childList:true,characterData:true});
  });
  highlightCounts();
  addEventListener('workspace:results',() => enter(document.querySelectorAll('#radar-leads > .row'),28));
  // Reveal supporting panels when reached, without hiding them while waiting.
  if('IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if(entry.isIntersecting){enter([entry.target],0);observer.unobserve(entry.target);}
      });
    },{threshold:.08});
    document.querySelectorAll('.radar-tools,.settings-panel,.quality-impact').forEach(element=>observer.observe(element));
  }
})();
