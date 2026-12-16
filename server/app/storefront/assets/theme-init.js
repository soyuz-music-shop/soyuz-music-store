'use strict';
window.storeChoice = () => {
  try {
    const choice=JSON.parse(localStorage.getItem('soyuz-cookie-v1'));
    if(choice?.until>Date.now() && ['all','essential'].includes(choice.mode)) return choice.mode;
  } catch (_) {}
  return null;
};
(() => {
  let saved;
  try { saved = (window.storeChoice()==='all' && localStorage.getItem('soyuz-theme')); } catch (_) {}
  const theme = saved === 'light' || saved === 'dark' ? saved : (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = theme;
})();
