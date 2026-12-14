(() => {
  'use strict';

  const root = document.documentElement;
  const storageKey = 'soyuz-theme';
  const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');

  function restoreTheme() {
    try {
      const saved = window.localStorage.getItem(storageKey);
      if (saved === 'light' || saved === 'dark') {
        root.dataset.theme = saved;
      } else {
        delete root.dataset.theme;
      }
    } catch {
      // The toggle still works for the open page if storage is unavailable.
    }
  }

  restoreTheme();

  document.addEventListener('DOMContentLoaded', () => {
    const button = document.querySelector('#theme-toggle');
    if (!button) return;
    const themeColor = document.querySelector('#theme-color');
    const currentTheme = () => root.dataset.theme || (systemTheme.matches ? 'dark' : 'light');

    function renderTheme() {
      const dark = currentTheme() === 'dark';
      const label = dark ? 'Включить светлую тему' : 'Включить тёмную тему';
      button.dataset.theme = dark ? 'dark' : 'light';
      button.setAttribute('aria-pressed', String(dark));
      button.setAttribute('aria-label', label);
      button.title = label;
      if (themeColor) themeColor.content = dark ? '#11100e' : '#f6f3ed';
    }

    function syncTheme() {
      restoreTheme();
      renderTheme();
    }

    button.addEventListener('click', () => {
      const next = currentTheme() === 'dark' ? 'light' : 'dark';
      root.dataset.theme = next;
      try {
        window.localStorage.setItem(storageKey, next);
      } catch {
        // Keep the new theme for the open page.
      }
      renderTheme();
    });
    systemTheme.addEventListener('change', renderTheme);
    window.addEventListener('pageshow', syncTheme);
    window.addEventListener('storage', event => {
      if (event.key === storageKey || event.key === null) syncTheme();
    });
    renderTheme();
  }, { once: true });
})();
