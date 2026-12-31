(() => {
  const navigation = document.querySelector('.desktop-primary-nav');
  if (!navigation) return;

  const menus = [...navigation.querySelectorAll(':scope > [data-desktop-nav-menu]')];
  const primaryMenus = [...navigation.querySelectorAll(':scope > [data-desktop-nav-item]')];
  const moreMenu = navigation.querySelector(':scope > [data-desktop-nav-more]');
  const overflowMenus = [...navigation.querySelectorAll('[data-desktop-nav-overflow-item]')];
  const desktopViewport = window.matchMedia('(min-width: 1025px)');

  const syncOverflowMenu = () => {
    primaryMenus.forEach((menu) => {
      menu.hidden = false;
      menu.open = false;
    });
    overflowMenus.forEach((menu) => {
      menu.hidden = true;
      menu.open = false;
    });
    if (!moreMenu) return;

    moreMenu.hidden = true;
    moreMenu.open = false;
    if (!desktopViewport.matches || !primaryMenus.length) return;

    // Keep a hard visual buffer before the company/user actions. A menu that
    // reaches this buffer belongs in More, never underneath the right zone.
    const availableWidth = Math.max(0, Math.floor(navigation.getBoundingClientRect().width) - 20);
    const moreWidth = moreMenu.querySelector(':scope > summary')?.getBoundingClientRect().width || 72;
    const totalWidth = primaryMenus.reduce((total, menu) => total + menu.getBoundingClientRect().width, 0);
    if (totalWidth <= availableWidth) return;

    let usedWidth = 0;
    let hasOverflow = false;
    primaryMenus.forEach((menu, index) => {
      const menuWidth = menu.getBoundingClientRect().width;
      if (usedWidth + menuWidth + moreWidth > availableWidth) {
        menu.hidden = true;
        if (overflowMenus[index]) overflowMenus[index].hidden = false;
        hasOverflow = true;
      } else {
        usedWidth += menuWidth;
      }
    });
    moreMenu.hidden = !hasOverflow;
  };

  const closeOthers = (current) => {
    menus.forEach((menu) => {
      if (menu !== current) menu.open = false;
    });
  };

  menus.forEach((menu) => {
    const summary = menu.querySelector(':scope > summary');
    if (!summary) return;

    summary.addEventListener('click', () => {
      window.requestAnimationFrame(() => {
        if (menu.open) closeOthers(menu);
      });
    });

    menu.addEventListener('mouseenter', () => {
      if (!desktopViewport.matches) return;
      closeOthers(menu);
      menu.open = true;
    });

    menu.addEventListener('mouseleave', () => {
      if (!desktopViewport.matches || menu.matches(':focus-within')) return;
      menu.open = false;
    });
  });

  document.addEventListener('click', (event) => {
    if (!desktopViewport.matches || navigation.contains(event.target)) return;
    menus.forEach((menu) => { menu.open = false; });
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const openMenu = menus.find((menu) => menu.open);
    if (!openMenu) return;
    openMenu.open = false;
    openMenu.querySelector(':scope > summary')?.focus();
  });

  desktopViewport.addEventListener?.('change', () => {
    menus.forEach((menu) => { menu.open = false; });
    syncOverflowMenu();
  });

  let resizeTimer;
  window.addEventListener('resize', () => {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(syncOverflowMenu, 100);
  });

  syncOverflowMenu();
  window.requestAnimationFrame(syncOverflowMenu);
  document.fonts?.ready?.then(syncOverflowMenu);

  const resizeObserver = window.ResizeObserver ? new ResizeObserver(() => syncOverflowMenu()) : null;
  resizeObserver?.observe(navigation);

  const userMenus = [...document.querySelectorAll('[data-user-menu]')];
  document.addEventListener('click', (event) => {
    userMenus.forEach((menu) => {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const openMenu = userMenus.find((menu) => menu.open);
    if (!openMenu) return;
    openMenu.open = false;
    openMenu.querySelector(':scope > summary')?.focus();
  });
})();
