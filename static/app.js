(() => {
  const menuButton = document.getElementById('mobileMenu');
  const sidebar = document.getElementById('sidebar');
  const sidebarBackdrop = document.getElementById('sidebarBackdrop');
  const loader = document.getElementById('pageLoader');
  const authForm = document.querySelector('.auth-form');
  const otherToggle = document.querySelector('[data-other-toggle]');
  const otherWrap = document.getElementById('otherInterestWrap');
  const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const sidebarScrollKey = 'frieden_proxy_sidebar_scroll_top';

  // Full-page navigation rebuilds the sidebar DOM. Persist its scroll position
  // before following a menu link, then restore it on the destination page.
  if (sidebar) {
    try {
      const savedSidebarTop = sessionStorage.getItem(sidebarScrollKey);
      if (savedSidebarTop !== null) {
        sessionStorage.removeItem(sidebarScrollKey);
        window.requestAnimationFrame(() => {
          sidebar.scrollTop = Math.max(0, Number(savedSidebarTop) || 0);
          const activeLink = sidebar.querySelector('.nav-link-custom.active');
          if (activeLink) {
            const sidebarRect = sidebar.getBoundingClientRect();
            const linkRect = activeLink.getBoundingClientRect();
            if (linkRect.top < sidebarRect.top) {
              sidebar.scrollTop -= sidebarRect.top - linkRect.top;
            } else if (linkRect.bottom > sidebarRect.bottom) {
              sidebar.scrollTop += linkRect.bottom - sidebarRect.bottom;
            }
          }
        });
      }
    } catch (_) { /* Sidebar navigation remains usable if storage is unavailable. */ }
  }

  const closeSidebar = () => {
    if (!sidebar) return;
    sidebar.classList.remove('sidebar-open');
    if (sidebarBackdrop) sidebarBackdrop.classList.remove('sidebar-backdrop-active');
    if (menuButton) menuButton.setAttribute('aria-expanded', 'false');
    document.body.classList.remove('sidebar-menu-open');
  };
  const openSidebar = () => {
    if (!sidebar) return;
    sidebar.classList.add('sidebar-open');
    if (sidebarBackdrop) sidebarBackdrop.classList.add('sidebar-backdrop-active');
    if (menuButton) menuButton.setAttribute('aria-expanded', 'true');
    document.body.classList.add('sidebar-menu-open');
  };

  if (menuButton && sidebar) {
    menuButton.addEventListener('click', () => {
      sidebar.classList.contains('sidebar-open') ? closeSidebar() : openSidebar();
    });
    if (sidebarBackdrop) sidebarBackdrop.addEventListener('click', closeSidebar);
    sidebar.querySelectorAll('a.nav-link-custom').forEach((link) => {
      link.addEventListener('click', () => {
        try { sessionStorage.setItem(sidebarScrollKey, String(sidebar.scrollTop)); }
        catch (_) { /* Continue navigation even when storage is unavailable. */ }
        closeSidebar();
      });
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') closeSidebar();
    });
    window.addEventListener('resize', () => {
      if (window.innerWidth > 980) closeSidebar();
    });
  }

  if (otherToggle && otherWrap) {
    const syncOtherInterest = () => { otherWrap.hidden = !otherToggle.checked; };
    otherToggle.addEventListener('change', syncOtherInterest);
    syncOtherInterest();
  }

  document.querySelectorAll('form[data-confirm]').forEach((form) => {
    form.addEventListener('submit', (event) => {
      const message = form.getAttribute('data-confirm') || 'Are you sure?';
      if (!window.confirm(message)) event.preventDefault();
    });
  });

  const showLoader = () => {
    if (!loader) return;
    loader.classList.remove('loader-hidden');
    loader.classList.add('loader-visible');
    loader.setAttribute('aria-hidden', 'false');
  };
  const hideLoader = () => {
    if (!loader) return;
    loader.classList.remove('loader-visible');
    loader.classList.add('loader-hidden');
    loader.setAttribute('aria-hidden', 'true');
  };

  // The branded splash is only rendered on the sign-in screen. Never replay it
  // during ordinary CRM navigation or form submissions.
  if (loader) {
    if (document.readyState === 'complete') {
      window.setTimeout(hideLoader, prefersReducedMotion ? 0 : 450);
    } else {
      window.addEventListener('load', () => window.setTimeout(hideLoader, prefersReducedMotion ? 0 : 450), { once: true });
    }
  }
  if (authForm) {
    authForm.addEventListener('submit', (event) => {
      if (!event.defaultPrevented && authForm.checkValidity()) showLoader();
    });
  }

  // Clear the per-tab marker before an explicit sign-out is submitted.
  document.querySelectorAll('form[action$="/logout"]').forEach((form) => {
    form.addEventListener('submit', () => {
      try { sessionStorage.removeItem('frieden_proxy_active_tab'); } catch (_) { /* ignored */ }
    });
  });

  // If a browser restores a page from its back/forward cache, revalidate it
  // against the server instead of briefly showing stale authenticated content.
  window.addEventListener('pageshow', (event) => {
    if (event.persisted && document.querySelector('.app-shell')) window.location.reload();
  });
})();
