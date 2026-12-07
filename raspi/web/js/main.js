import { applyStaticTranslations, navigate, setLanguage } from './router.js';
import { initSidebar } from './sidebar.js';
import { startPolling } from './server-status.js';
import { startGestureControl } from './gesture-control.js';

document.addEventListener('DOMContentLoaded', () => {
  // Sidebar nav
  document.querySelectorAll('.nav-item[data-view]').forEach(el => {
    el.addEventListener('click', () => navigate(el.dataset.view));
  });

  // Language switcher
  document.querySelectorAll('.lang-btn').forEach(btn => {
    btn.addEventListener('click', () => setLanguage(btn.dataset.lang));
  });

  initSidebar();

  applyStaticTranslations();
  navigate('dashboard');
  startPolling();
  startGestureControl();
});
